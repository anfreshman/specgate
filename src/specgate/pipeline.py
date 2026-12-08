"""End-to-end Verified Build Pipeline: Stage 0 Z3 -> CodeGen -> Adversarial/Concurrent BE -> Real Chrome FE."""

from __future__ import annotations

import importlib.util
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from specgate.browser_adapter import SpecMockServer, verify_frontend_with_playwright
from specgate.codegen import (
    GeneratedBundle,
    _default_route,
    generate_fullstack_bundle,
    materialize_api_path,
)
from specgate.conformance import (
    ConformanceReport,
    FrontendReport,
    ReferenceOracle,
    StepCall,
    run_backend_conformance,
)
from specgate.ir import ActionSpec, SpecIR
from specgate.scenarios import generate_scenarios
from specgate.verifier import RaceCondition, VerificationReport, verify_spec


@dataclass
class AdversarialSuiteReport:
    z3_branch_checks: int
    z3_branch_failures: list[str] = field(default_factory=list)
    concurrent_races_tested: int = 0
    concurrent_failures: list[str] = field(default_factory=list)
    idempotency_checks: int = 0
    idempotency_failures: list[str] = field(default_factory=list)
    stateful_report: ConformanceReport | None = None

    @property
    def passed(self) -> bool:
        return (
            not self.z3_branch_failures
            and not self.concurrent_failures
            and not self.idempotency_failures
            and (self.stateful_report is None or self.stateful_report.passed)
        )


def _call_spec_api(
    client: TestClient,
    action: ActionSpec,
    actor: str,
    inputs: dict[str, Any],
    idempotency_key: str | None = None,
) -> tuple[bool, str | None, dict[str, Any]]:
    method, path = _default_route(action)
    concrete_path = materialize_api_path(path)
    headers: dict[str, str] = {"X-Actor": actor}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    kwargs: dict[str, Any] = {"headers": headers}
    if action.inputs:
        kwargs["json"] = inputs
    resp = client.request(method, concrete_path, **kwargs)
    body = resp.json()
    ok = resp.status_code == 200
    err = None if ok else body.get("error")
    state = body.get("state")
    if state is None:
        state = client.get("/_spec/state").json()
    return ok, err, state


def run_adversarial_backend_suite(
    spec: SpecIR,
    app: FastAPI,
    races: list[RaceCondition],
    num_traces: int = 40,
    max_steps: int = 10,
) -> AdversarialSuiteReport:
    """Run 4-layer backend conformance against any FastAPI app implementing SpecIR:
    1. Z3-seeded 100% happy-path & error-branch witness verification
    2. Stateful randomized fuzzing + minimal counterexample shrinking
    3. Real multi-threaded concurrency race firing on all Z3-discovered race pairs
    4. Real Idempotency-Key replay verification
    """
    report = AdversarialSuiteReport(z3_branch_checks=0)

    with TestClient(app) as client:
        # 1. Z3-seeded branch coverage
        scenarios = generate_scenarios(spec)
        for sc in scenarios:
            if sc.kind not in ("HAPPY_PATH", "ERROR_CASE"):
                continue
            report.z3_branch_checks += 1
            act_name = sc.target.split(".")[0]
            action = spec.get_action(act_name)
            actor = sc.state_and_input["actor"]
            state_only = {k: v for k, v in sc.state_and_input.items() if k in spec.state}
            inputs = {
                k[6:]: v for k, v in sc.state_and_input.items() if k.startswith("input.")
            }

            client.post("/_spec/reset")
            client.post("/_spec/state", json=state_only)
            ok, err, actual_state = _call_spec_api(client, action, actor, inputs)

            oracle = ReferenceOracle(spec, initial_state=state_only)
            exp = oracle.step(act_name, actor, inputs)

            if ok != exp.allowed:
                report.z3_branch_failures.append(
                    f"[{sc.kind}] {sc.target}: expected allowed={exp.allowed}, got {ok} (err={err})"
                )
            elif ok:
                for fname in action.effects:
                    if actual_state.get(fname) != exp.next_state[fname]:
                        report.z3_branch_failures.append(
                            f"[{sc.kind}] {sc.target}: field `{fname}` got {actual_state.get(fname)!r}, "
                            f"expected {exp.next_state[fname]!r}"
                        )
            elif exp.error_codes and err not in exp.error_codes:
                report.z3_branch_failures.append(
                    f"[{sc.kind}] {sc.target}: expected error in {exp.error_codes}, got {err!r}"
                )

        # 2. Stateful randomized fuzzing + counterexample shrinking
        def reset_fn() -> dict[str, Any]:
            return client.post("/_spec/reset").json()

        def exec_fn(call: StepCall) -> tuple[bool, str | None, dict[str, Any]]:
            return _call_spec_api(client, spec.get_action(call.action), call.actor, call.inputs)

        report.stateful_report = run_backend_conformance(
            spec, reset_fn, exec_fn, num_traces=num_traces, max_steps=max_steps
        )

        # 3. Real multi-threaded concurrency race firing on every Z3-discovered RaceCondition
        for race in races:
            report.concurrent_races_tested += 1
            client.post("/_spec/reset")
            client.post("/_spec/state", json=race.conflict_state)
            act_a = spec.get_action(race.action_a)
            act_b = spec.get_action(race.action_b)

            def fire(act: ActionSpec, actor: str, inp: dict[str, Any]) -> tuple[bool, str | None, dict[str, Any]]:
                return _call_spec_api(client, act, actor, inp)

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_a = pool.submit(fire, act_a, race.actor_a, race.inputs_a)
                fut_b = pool.submit(fire, act_b, race.actor_b, race.inputs_b)
                ok_a, _, _ = fut_a.result()
                ok_b, _, _ = fut_b.result()

            final_state = client.get("/_spec/state").json()
            oracle_check = ReferenceOracle(spec, initial_state=final_state)
            if not oracle_check.check_invariants(final_state):
                report.concurrent_failures.append(
                    f"[RACE:{race.kind}] {race.action_a}<->{race.action_b} broke invariant! state={final_state}"
                )
            elif race.kind == "TOCTOU_INVALIDATION" and (ok_a and ok_b):
                report.concurrent_failures.append(
                    f"[RACE:TOCTOU] Both {race.action_a} and {race.action_b} succeeded concurrently "
                    f"at {race.conflict_state} (lost atomicity!)"
                )
            elif race.kind == "NON_COMMUTATIVE":
                # Check linearizability: final_state must equal either A->B or B->A
                o_ab = ReferenceOracle(spec, initial_state=race.conflict_state)
                o_ab.step(race.action_a, race.actor_a, race.inputs_a)
                o_ab.step(race.action_b, race.actor_b, race.inputs_b)
                o_ba = ReferenceOracle(spec, initial_state=race.conflict_state)
                o_ba.step(race.action_b, race.actor_b, race.inputs_b)
                o_ba.step(race.action_a, race.actor_a, race.inputs_a)
                if final_state != o_ab.state and final_state != o_ba.state:
                    report.concurrent_failures.append(
                        f"[RACE:NON_LINEARIZABLE] {race.action_a}<->{race.action_b} produced torn state {final_state}"
                    )

        # 4. Real Idempotency-Key replay test
        for sc in scenarios:
            if sc.kind != "HAPPY_PATH":
                continue
            action = spec.get_action(sc.target)
            if not (action.api and action.api.idempotency_key):
                continue
            report.idempotency_checks += 1
            actor = sc.state_and_input["actor"]
            state_only = {k: v for k, v in sc.state_and_input.items() if k in spec.state}
            inputs = {k[6:]: v for k, v in sc.state_and_input.items() if k.startswith("input.")}
            client.post("/_spec/reset")
            client.post("/_spec/state", json=state_only)
            idem_key = f"specgate-idem-{action.name}-1"
            ok1, err1, st1 = _call_spec_api(client, action, actor, inputs, idempotency_key=idem_key)
            ok2, err2, st2 = _call_spec_api(client, action, actor, inputs, idempotency_key=idem_key)
            if not (ok1 and ok2 and st1 == st2):
                report.idempotency_failures.append(
                    f"[IDEMPOTENCY] {action.name} replay failed: first=({ok1},{err1}), second=({ok2},{err2})"
                )

    return report


def _load_generated_app(backend_path: Path) -> FastAPI:
    module_name = f"specgate_gen_{backend_path.parent.name}"
    spec_mod = importlib.util.spec_from_file_location(module_name, backend_path)
    if spec_mod is None or spec_mod.loader is None:
        raise RuntimeError(f"Cannot load generated backend module: {backend_path}")
    mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(mod)
    return mod.create_app()


@dataclass
class BuildCertificate:
    spec_name: str
    stage0: VerificationReport
    bundle: GeneratedBundle | None
    backend_report: AdversarialSuiteReport | None
    frontend_reports: dict[str, FrontendReport] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return (
            self.stage0.passed
            and self.backend_report is not None
            and self.backend_report.passed
            and all(r.passed for r in self.frontend_reports.values())
        )

    def summary_lines(self) -> list[str]:
        lines = [
            f"=== SpecGate Build Certificate: `{self.spec_name}` -> {'CERTIFIED PASS' if self.passed else 'FAILED'} ===",
            *self.stage0.summary_lines(),
        ]
        if self.bundle:
            lines.append(f"[CodeGen] Generated backend ({self.bundle.storage}): {self.bundle.backend_path}")
            lines.append(f"[CodeGen] Generated TypeScript SDK: {self.bundle.ts_sdk_path}")
            for vname, vpath in self.bundle.frontend_paths.items():
                lines.append(f"[CodeGen] Generated frontend ({vname}): {vpath}")
        if self.backend_report:
            b = self.backend_report
            st_steps = b.stateful_report.total_steps if b.stateful_report else 0
            lines.append(
                f"[Stage 1+ Adversarial BE] passed={b.passed} | "
                f"Z3 branches={b.z3_branch_checks} (fails={len(b.z3_branch_failures)}) | "
                f"stateful steps={st_steps} | "
                f"concurrent races={b.concurrent_races_tested} (fails={len(b.concurrent_failures)}) | "
                f"idempotency={b.idempotency_checks} (fails={len(b.idempotency_failures)})"
            )
        for vname, frep in self.frontend_reports.items():
            lines.append(
                f"[Stage 2 Real Chrome FE:{vname}] passed={frep.passed} "
                f"(checked={frep.states_checked}, findings={len(frep.findings)})"
            )
        return lines


def build_and_verify_spec(
    spec: SpecIR,
    out_dir: str | Path,
    run_browser_checks: bool = True,
    num_traces: int = 40,
    storage: str = "memory",
) -> BuildCertificate:
    """Run full verified synthesis pipeline: Stage 0 Z3 -> CodeGen -> Stage 1+ BE -> Stage 2 Chrome FE."""
    stage0 = verify_spec(spec)
    if not stage0.passed:
        return BuildCertificate(
            spec_name=spec.name, stage0=stage0, bundle=None, backend_report=None
        )

    bundle = generate_fullstack_bundle(spec, out_dir, storage=storage)
    app = _load_generated_app(bundle.backend_path)
    be_report = run_adversarial_backend_suite(
        spec, app, races=stage0.race_conditions, num_traces=num_traces
    )

    fe_reports: dict[str, FrontendReport] = {}
    if run_browser_checks:
        for view in spec.views:
            html_code = bundle.frontend_paths[view.name].read_text(encoding="utf-8")
            with SpecMockServer(spec, frontend_html=html_code) as srv:
                fe_reports[view.name] = verify_frontend_with_playwright(
                    spec, view_name=view.name, mock_server=srv
                )

    return BuildCertificate(
        spec_name=spec.name,
        stage0=stage0,
        bundle=bundle,
        backend_report=be_report,
        frontend_reports=fe_reports,
    )
