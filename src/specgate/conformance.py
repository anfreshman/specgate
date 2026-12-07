"""Stage 1 (Backend Stateful Oracle + Fuzzing + Shrinking) & Stage 2 (Frontend Guard/Binding Verifier)."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from specgate.expr import eval_py, parse_expr
from specgate.ir import ActionSpec, FieldSpec, SpecIR


@dataclass
class OracleResult:
    allowed: bool
    error_codes: list[str]
    next_state: dict[str, Any]
    invariants_ok: bool


class ReferenceOracle:
    """In-memory deterministic state machine compiled directly from SpecIR."""

    def __init__(self, spec: SpecIR, initial_state: dict[str, Any] | None = None):
        self.spec = spec
        self.enum_consts = spec.enum_constants()
        if initial_state is not None:
            self.state = dict(initial_state)
        else:
            self.state = {k: f.initial for k, f in spec.state.items()}

    def check_invariants(self, state: dict[str, Any] | None = None) -> bool:
        st = state if state is not None else self.state
        env = {"actor": self.spec.actors[0], **st}
        return all(
            bool(eval_py(parse_expr(inv, self.enum_consts), env))
            for inv in self.spec.invariants
        )

    def step(
        self, action_name: str, actor: str, inputs: dict[str, Any] | None = None
    ) -> OracleResult:
        action = self.spec.get_action(action_name)
        env: dict[str, Any] = {"actor": actor, **self.state}
        for k, v in (inputs or {}).items():
            env[f"input.{k}"] = v

        actor_ok = actor in action.actors
        pre_ok = all(
            bool(eval_py(parse_expr(p, self.enum_consts), env))
            for p in action.precondition
        )
        if actor_ok and pre_ok:
            next_state = dict(self.state)
            for fname, expr_str in action.effects.items():
                next_state[fname] = eval_py(parse_expr(expr_str, self.enum_consts), env)
            self.state = next_state
            return OracleResult(
                allowed=True,
                error_codes=[],
                next_state=dict(self.state),
                invariants_ok=self.check_invariants(self.state),
            )

        matched_errors = [
            err.code
            for err in action.errors
            if bool(eval_py(parse_expr(err.when, self.enum_consts), env))
        ]
        return OracleResult(
            allowed=False,
            error_codes=matched_errors,
            next_state=dict(self.state),
            invariants_ok=self.check_invariants(self.state),
        )

    def evaluate_view(self, view_name: str, actor: str, state: dict[str, Any]) -> dict[str, Any]:
        """Compute expected frontend semantic bindings and control guards from SpecIR."""
        view = next(v for v in self.spec.views if v.name == view_name)
        env = {"actor": actor, **state}
        bindings = {
            k: eval_py(parse_expr(expr, self.enum_consts), env)
            for k, expr in view.bindings.items()
        }
        controls: dict[str, dict[str, Any]] = {}
        for ctrl in view.controls:
            vis = bool(eval_py(parse_expr(ctrl.visible_when, self.enum_consts), env))
            dis = (
                bool(eval_py(parse_expr(ctrl.disabled_when, self.enum_consts), env))
                if ctrl.disabled_when
                else False
            )
            controls[ctrl.name] = {
                "visible": vis,
                "disabled": dis,
                "lock_on_submit": ctrl.lock_on_submit,
                "on_error": dict(ctrl.on_error),
            }
        return {"bindings": bindings, "controls": controls}


# ---------------------------------------------------------------------------
# Stage 1: Backend Stateful Conformance Runner + Counterexample Shrinker
# ---------------------------------------------------------------------------


@dataclass
class StepCall:
    action: str
    actor: str
    inputs: dict[str, Any]


@dataclass
class BackendMismatch:
    step_index: int
    call: StepCall
    reason: str
    expected: dict[str, Any]
    actual: dict[str, Any]


@dataclass
class ConformanceReport:
    spec_name: str
    passed: bool
    traces_run: int
    total_steps: int
    failure: BackendMismatch | None = None
    minimal_repro: list[StepCall] = field(default_factory=list)


def _sample_field(fspec: FieldSpec, rng: random.Random) -> Any:
    if fspec.type == "bool":
        return rng.choice([True, False])
    if fspec.type == "enum" and fspec.values:
        return rng.choice(fspec.values)
    lo = fspec.min if fspec.min is not None else -5
    hi = fspec.max if fspec.max is not None else 200
    boundaries = [lo, lo + 1, 0, 1, hi - 1, hi]
    valid_b = [b for b in boundaries if lo <= b <= hi]
    if valid_b and rng.random() < 0.5:
        return rng.choice(valid_b)
    return rng.randint(lo, hi)


def _sample_action_call(spec: SpecIR, action: ActionSpec, rng: random.Random) -> StepCall:
    actor = rng.choice(action.actors) if rng.random() < 0.8 else rng.choice(spec.actors)
    inputs = {k: _sample_field(v, rng) for k, v in action.inputs.items()}
    return StepCall(action=action.name, actor=actor, inputs=inputs)


def _run_trace(
    spec: SpecIR,
    trace: list[StepCall],
    reset_fn: Callable[[], dict[str, Any]],
    execute_fn: Callable[[StepCall], tuple[bool, str | None, dict[str, Any]]],
) -> BackendMismatch | None:
    init_state = reset_fn()
    oracle = ReferenceOracle(spec, initial_state=init_state)

    for idx, call in enumerate(trace):
        expected = oracle.step(call.action, call.actor, call.inputs)
        actual_ok, actual_err, actual_state = execute_fn(call)

        if actual_ok != expected.allowed:
            return BackendMismatch(
                step_index=idx,
                call=call,
                reason="Accept/reject decision disagrees with Spec Oracle",
                expected={"allowed": expected.allowed, "error_codes": expected.error_codes},
                actual={"allowed": actual_ok, "error_code": actual_err},
            )
        if not actual_ok and expected.error_codes and actual_err not in expected.error_codes:
            return BackendMismatch(
                step_index=idx,
                call=call,
                reason="Rejected with unexpected error code",
                expected={"error_codes": expected.error_codes},
                actual={"error_code": actual_err},
            )
        # Compare all fields tracked in SpecIR
        diff_state = {
            k: (expected.next_state[k], actual_state.get(k))
            for k in spec.state
            if actual_state.get(k) != expected.next_state[k]
        }
        if diff_state:
            return BackendMismatch(
                step_index=idx,
                call=call,
                reason="Persisted backend state diverged from Spec Oracle",
                expected={k: v[0] for k, v in diff_state.items()},
                actual={k: v[1] for k, v in diff_state.items()},
            )
        if not oracle.check_invariants(actual_state):
            return BackendMismatch(
                step_index=idx,
                call=call,
                reason="Backend state violated global Spec invariant",
                expected={"invariants_ok": True},
                actual={"state": actual_state},
            )
    return None


def _shrink_trace(
    spec: SpecIR,
    failing_trace: list[StepCall],
    reset_fn: Callable[[], dict[str, Any]],
    execute_fn: Callable[[StepCall], tuple[bool, str | None, dict[str, Any]]],
) -> list[StepCall]:
    """Delta-debugging shrinker: reduce failing trace to minimal reproducer."""
    current = list(failing_trace)
    improved = True
    while improved and len(current) > 1:
        improved = False
        for i in range(len(current)):
            candidate = current[:i] + current[i + 1 :]
            if _run_trace(spec, candidate, reset_fn, execute_fn) is not None:
                current = candidate
                improved = True
                break
    return current


def run_backend_conformance(
    spec: SpecIR,
    reset_fn: Callable[[], dict[str, Any]],
    execute_fn: Callable[[StepCall], tuple[bool, str | None, dict[str, Any]]],
    num_traces: int = 40,
    max_steps: int = 12,
    seed: int = 42,
) -> ConformanceReport:
    """Run stateful lock-step conformance testing against a live backend."""
    rng = random.Random(seed)
    total_steps = 0

    for t in range(num_traces):
        trace = [
            _sample_action_call(spec, rng.choice(spec.actions), rng)
            for _ in range(max_steps)
        ]
        total_steps += len(trace)
        mismatch = _run_trace(spec, trace, reset_fn, execute_fn)
        if mismatch is not None:
            prefix = trace[: mismatch.step_index + 1]
            minimal = _shrink_trace(spec, prefix, reset_fn, execute_fn)
            final_mismatch = _run_trace(spec, minimal, reset_fn, execute_fn) or mismatch
            return ConformanceReport(
                spec_name=spec.name,
                passed=False,
                traces_run=t + 1,
                total_steps=total_steps,
                failure=final_mismatch,
                minimal_repro=minimal,
            )

    return ConformanceReport(
        spec_name=spec.name,
        passed=True,
        traces_run=num_traces,
        total_steps=total_steps,
    )


# ---------------------------------------------------------------------------
# Stage 2: Spec-Derived Frontend Semantic View & Guard Verifier
# ---------------------------------------------------------------------------


@dataclass
class FrontendFinding:
    view: str
    kind: str  # "BINDING_MISMATCH" | "GUARD_MISMATCH" | "DOUBLE_SUBMIT" | "ERROR_MISHANDLED"
    actor: str
    state: dict[str, Any]
    message: str


@dataclass
class FrontendReport:
    spec_name: str
    passed: bool
    states_checked: int
    findings: list[FrontendFinding] = field(default_factory=list)


def verify_frontend_adapter(
    spec: SpecIR,
    view_name: str,
    states: list[dict[str, Any]],
    render_fn: Callable[[str, dict[str, Any]], dict[str, Any]],
    double_click_fn: Callable[[str, str, dict[str, Any]], int] | None = None,
    error_probe_fn: Callable[[str, str, str, dict[str, Any]], dict[str, Any]] | None = None,
) -> FrontendReport:
    """Verify a frontend implementation against SpecIR bindings, guards, lock-on-submit, and errors."""
    oracle = ReferenceOracle(spec)
    view = next(v for v in spec.views if v.name == view_name)
    findings: list[FrontendFinding] = []
    checked = 0

    for state in states:
        for actor in spec.actors:
            checked += 1
            expected = oracle.evaluate_view(view_name, actor, state)
            actual = render_fn(actor, state)

            # 1. Check semantic data bindings
            for bname, exp_val in expected["bindings"].items():
                act_val = actual.get("bindings", {}).get(bname)
                if act_val != exp_val:
                    findings.append(
                        FrontendFinding(
                            view=view_name,
                            kind="BINDING_MISMATCH",
                            actor=actor,
                            state=state,
                            message=f"Binding `{bname}` rendered {act_val!r}, expected {exp_val!r}",
                        )
                    )

            # 2. Check control visibility & disabled guards
            for ctrl in view.controls:
                exp_c = expected["controls"][ctrl.name]
                act_c = actual.get("controls", {}).get(ctrl.name, {})
                if act_c.get("visible") != exp_c["visible"]:
                    findings.append(
                        FrontendFinding(
                            view=view_name,
                            kind="GUARD_MISMATCH",
                            actor=actor,
                            state=state,
                            message=(
                                f"Control `{ctrl.name}` visible={act_c.get('visible')}, "
                                f"expected {exp_c['visible']}"
                            ),
                        )
                    )
                if exp_c["visible"] and act_c.get("disabled") != exp_c["disabled"]:
                    findings.append(
                        FrontendFinding(
                            view=view_name,
                            kind="GUARD_MISMATCH",
                            actor=actor,
                            state=state,
                            message=(
                                f"Control `{ctrl.name}` disabled={act_c.get('disabled')}, "
                                f"expected {exp_c['disabled']}"
                            ),
                        )
                    )

                # 3. Double-click inflight lock check
                if double_click_fn and exp_c["visible"] and not exp_c["disabled"] and ctrl.lock_on_submit:
                    requests_sent = double_click_fn(ctrl.name, actor, state)
                    if requests_sent != 1:
                        findings.append(
                            FrontendFinding(
                                view=view_name,
                                kind="DOUBLE_SUBMIT",
                                actor=actor,
                                state=state,
                                message=(
                                    f"Rapid double-click on `{ctrl.name}` sent {requests_sent} "
                                    "requests (expected 1 with lock_on_submit)."
                                ),
                            )
                        )

                # 4. Injected backend error handling check
                if error_probe_fn and exp_c["visible"] and not exp_c["disabled"]:
                    for err_code, expected_behavior in ctrl.on_error.items():
                        res = error_probe_fn(ctrl.name, err_code, actor, state)
                        if res.get("crashed") or not res.get("shown_error"):
                            findings.append(
                                FrontendFinding(
                                    view=view_name,
                                    kind="ERROR_MISHANDLED",
                                    actor=actor,
                                    state=state,
                                    message=(
                                        f"Control `{ctrl.name}` failed to handle `{err_code}` "
                                        f"(expected `{expected_behavior}`): got {res}"
                                    ),
                                )
                            )

    return FrontendReport(
        spec_name=spec.name,
        passed=len(findings) == 0,
        states_checked=checked,
        findings=findings,
    )
