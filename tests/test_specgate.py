"""End-to-end tests for SpecGate across 3 real public GitHub PRDs + FE/BE conformance."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.demo_app import (
    SalesPilotFrontendController,
    create_salespilot_app,
    render_salespilot_spa_html,
)
from specgate.browser_adapter import SpecMockServer, verify_frontend_with_playwright
from specgate.codegen import generate_backend_code
from specgate.compiler import compile_prd_file
from specgate.conformance import StepCall, run_backend_conformance, verify_frontend_adapter
from specgate.ir import SpecIR
from specgate.pipeline import build_and_verify_spec
from specgate.repair import repair_backend_code
from specgate.scenarios import generate_scenarios
from specgate.verifier import detect_race_conditions, diff_specs, verify_spec

PRDS_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "prds"
SPECS_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "specs"


def test_real_prd1_salespilot_stage0_and_dual_diff() -> None:
    """PRD #1 (salespilot): Z3 catches real PRD missing invariants, FE-BE guard bug, and RejectProof ambiguity."""
    spec_a = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_A.yaml")
    spec_b = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")

    rep_a = verify_spec(spec_a)
    assert not rep_a.passed
    cats_a = {f.category for f in rep_a.findings}
    assert "INVARIANT_VIOLATION" in cats_a      # UpdatePaymentSettings allows both COD & transfer disabled / empty bank details
    assert "FE_BE_GUARD_MISMATCH" in cats_a     # submit_proof_btn visible for pending COD order!
    assert "FE_UNHANDLED_ERROR" in cats_a       # Approve/Reject modal doesn't handle 409/403

    rep_b = verify_spec(spec_b)
    assert rep_b.passed, rep_b.summary_lines()

    diff = diff_specs(spec_a, spec_b)
    assert not diff.equivalent
    diff_targets = {(d.category, d.target) for d in diff.diffs}
    assert ("ACTION_EFFECT", "RejectProof") in diff_targets
    assert ("ACTION_GUARD", "UpdatePaymentSettings") in diff_targets
    assert ("VIEW_VISIBILITY", "WhatsAppGreetingMenu.submit_proof_btn") in diff_targets


def test_real_prd2_quantum_deal_stage0_and_dual_diff() -> None:
    """PRD #2 (quantum-deal): Z3 catches PAID->FAILED money leak, unbounded partial refund, and 24h expiry ambiguity."""
    spec_a = SpecIR.from_yaml(SPECS_DIR / "02_quantum_deal_A.yaml")
    spec_b = SpecIR.from_yaml(SPECS_DIR / "02_quantum_deal_B.yaml")

    rep_a = verify_spec(spec_a)
    assert not rep_a.passed
    inv_targets = {f.target for f in rep_a.findings if f.category == "INVARIANT_VIOLATION"}
    assert "FailExtension" in inv_targets       # Paid customer stuck in terminal FAILED with 0 refund & no extension!
    assert "AdminRefund" in inv_targets         # Partial refund has no upper bound <= charged_stars!

    rep_b = verify_spec(spec_b)
    assert rep_b.passed, rep_b.summary_lines()

    diff = diff_specs(spec_a, spec_b)
    assert not diff.equivalent
    pre_diffs = [d for d in diff.diffs if d.target == "PreCheckoutAndPay"]
    assert len(pre_diffs) == 1
    assert pre_diffs[0].counterexample["invoice_age_hours"] > 24


def test_real_prd3_flexprice_multicurrency_refund_contradiction() -> None:
    """PRD #3 (flexprice): Z3 proves refund-at-current-rate violates refunded_inr <= paid_inr (arbitrage bug)."""
    spec_a = SpecIR.from_yaml(SPECS_DIR / "03_flexprice_refund_A.yaml")
    spec_b = SpecIR.from_yaml(SPECS_DIR / "03_flexprice_refund_B.yaml")

    rep_a = verify_spec(spec_a)
    assert not rep_a.passed
    inv_f = [f for f in rep_a.findings if f.category == "INVARIANT_VIOLATION"]
    assert len(inv_f) == 1
    assert inv_f[0].target == "RefundPaidInvoice"
    ce = inv_f[0].counterexample
    assert ce is not None
    assert ce["before"]["current_rate"] > ce["before"]["frozen_rate"]
    assert ce["after_effects"]["refunded_inr"] > ce["before"]["paid_inr"]

    rep_b = verify_spec(spec_b)
    assert rep_b.passed, rep_b.summary_lines()

    diff = diff_specs(spec_a, spec_b)
    assert not diff.equivalent
    assert any(d.category == "ACTION_EFFECT" and d.target == "RefundPaidInvoice" for d in diff.diffs)


def test_concrete_scenarios_generation() -> None:
    """Ensure Z3 synthesizes concrete human-reviewable business stories."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")
    scenarios = generate_scenarios(spec)
    kinds = {s.kind for s in scenarios}
    assert {"HAPPY_PATH", "ERROR_CASE", "UI_VISIBLE", "UI_HIDDEN"} <= kinds
    assert len(scenarios) >= 15


def _make_client_runner(app):
    client = TestClient(app)

    def reset_fn():
        return client.post("/_test/reset").json()

    def execute_fn(call: StepCall):
        headers = {"X-Actor": call.actor}
        if call.action == "UpdatePaymentSettings":
            resp = client.post("/api/settings", json=call.inputs, headers=headers)
        elif call.action == "SubmitPaymentProof":
            resp = client.post("/api/orders/proof", json=call.inputs, headers=headers)
        elif call.action == "ApproveProof":
            resp = client.post("/api/orders/approve", headers=headers)
        elif call.action == "RejectProof":
            resp = client.post("/api/orders/reject", headers=headers)
        elif call.action == "CleanupExpiredOrders":
            resp = client.post("/api/cron/cleanup", headers=headers)
        else:
            raise ValueError(call.action)
        body = resp.json()
        ok = resp.status_code == 200
        err = None if ok else body.get("error")
        return ok, err, body["state"]

    return reset_fn, execute_fn


def test_stage1_backend_conformance_clean_and_buggy() -> None:
    """Stage 1: Passes clean FastAPI backend; catches & shrinks stock-leak bug on buggy backend."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")

    # Clean backend passes 50 stateful randomized traces
    clean_reset, clean_exec = _make_client_runner(create_salespilot_app(inject_backend_bug=False))
    rep_clean = run_backend_conformance(spec, clean_reset, clean_exec, num_traces=50, max_steps=10)
    assert rep_clean.passed, rep_clean.failure

    # Buggy backend forgets to release stock on RejectProof -> caught and shrunk to 2 steps!
    buggy_reset, buggy_exec = _make_client_runner(create_salespilot_app(inject_backend_bug=True))
    rep_buggy = run_backend_conformance(spec, buggy_reset, buggy_exec, num_traces=50, max_steps=10)
    assert not rep_buggy.passed
    assert rep_buggy.failure is not None
    assert len(rep_buggy.minimal_repro) == 2
    assert [s.action for s in rep_buggy.minimal_repro] == ["SubmitPaymentProof", "RejectProof"]


def test_stage2_frontend_conformance_clean_and_buggy() -> None:
    """Stage 2: Passes clean frontend controller; catches guard mismatch, double-submit, and unhandled error."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")
    probe_states = [
        {
            "allow_cod": True,
            "allow_transfer": True,
            "has_bank_details": True,
            "payment_method": pm,
            "payment_status": ps,
            "order_age_hours": 1,
            "stock_reserved": ps != "CANCELLED",
        }
        for pm in ("COD", "BANK_TRANSFER")
        for ps in ("PENDING", "AWAITING_VERIFICATION", "PAID", "CANCELLED")
    ]

    clean_fe = SalesPilotFrontendController(inject_frontend_bug=False)
    rep_clean = verify_frontend_adapter(
        spec,
        "WhatsAppGreetingMenu",
        probe_states,
        render_fn=clean_fe.render_greeting_menu,
        double_click_fn=clean_fe.simulate_double_click,
        error_probe_fn=clean_fe.simulate_error,
    )
    assert rep_clean.passed, rep_clean.findings

    buggy_fe = SalesPilotFrontendController(inject_frontend_bug=True)
    rep_buggy = verify_frontend_adapter(
        spec,
        "WhatsAppGreetingMenu",
        probe_states,
        render_fn=buggy_fe.render_greeting_menu,
        double_click_fn=buggy_fe.simulate_double_click,
        error_probe_fn=buggy_fe.simulate_error,
    )
    assert not rep_buggy.passed
    kinds = {f.kind for f in rep_buggy.findings}
    assert {"GUARD_MISMATCH", "DOUBLE_SUBMIT", "ERROR_MISHANDLED"} <= kinds


def test_llm_dual_compiler_with_auto_repair_and_pm_questions(tmp_path: Path) -> None:
    """Compiler tests: self-repairs malformed YAML on attempt 1, diffs A vs B via Z3, writes PM report."""
    spec_a_yaml = (SPECS_DIR / "01_salespilot_literal_A.yaml").read_text(encoding="utf-8")
    spec_b_yaml = (SPECS_DIR / "01_salespilot_literal_B.yaml").read_text(encoding="utf-8")

    class ScriptedLLM:
        def __init__(self, responses: list[str]):
            self.responses = list(responses)
            self.calls = 0

        def complete(self, system_prompt: str, user_prompt: str) -> str:
            out = self.responses[self.calls]
            self.calls += 1
            return out

    # First attempt intentionally returns an invalid field reference to test auto-repair feedback loop
    broken_yaml = "```yaml\nname: broken\nactors: [USER]\nstate:\n  x: {type: int}\nactions:\n  - name: Bad\n    actors: [USER]\n    effects:\n      nonexistent_field: '1'\n```"
    llm_a = ScriptedLLM([broken_yaml, f"```yaml\n{spec_a_yaml}\n```"])
    llm_b = ScriptedLLM([f"```yaml\n{spec_b_yaml}\n```"])

    res = compile_prd_file(
        PRDS_DIR / "03_payment_system_upgrade.md",
        llm_a=llm_a,
        llm_b=llm_b,
        out_dir=tmp_path,
    )
    assert res.attempt_a.attempts == 2
    assert len(res.attempt_a.repair_errors) == 1
    assert res.attempt_b.attempts == 1
    assert not res.diff_report.equivalent
    assert len(res.questions) >= 5
    assert (tmp_path / "03_payment_system_upgrade_report.md").is_file()
    md = res.render_markdown()
    assert "Z3_DUAL_DIFF" in md and "STAGE0_PRD_BUG" in md


def test_stage2_real_chrome_playwright_clean_and_buggy() -> None:
    """Stage 2 Real Browser: headless Chrome via Playwright verifies live DOM, double-click, and 409 resilience."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")
    probe_states = [
        {
            "allow_cod": True,
            "allow_transfer": True,
            "has_bank_details": True,
            "payment_method": "BANK_TRANSFER",
            "payment_status": "PENDING",
            "order_age_hours": 1,
            "stock_reserved": True,
        },
        {
            "allow_cod": True,
            "allow_transfer": True,
            "has_bank_details": True,
            "payment_method": "COD",
            "payment_status": "PENDING",
            "order_age_hours": 1,
            "stock_reserved": True,
        },
        {
            "allow_cod": True,
            "allow_transfer": True,
            "has_bank_details": True,
            "payment_method": "BANK_TRANSFER",
            "payment_status": "PAID",
            "order_age_hours": 1,
            "stock_reserved": True,
        },
    ]

    with SpecMockServer(spec, frontend_html=render_salespilot_spa_html(inject_frontend_bug=False)) as srv:
        rep_clean = verify_frontend_with_playwright(
            spec, view_name="WhatsAppGreetingMenu", mock_server=srv, states=probe_states
        )
    assert rep_clean.passed, rep_clean.findings

    with SpecMockServer(spec, frontend_html=render_salespilot_spa_html(inject_frontend_bug=True)) as srv:
        rep_buggy = verify_frontend_with_playwright(
            spec, view_name="WhatsAppGreetingMenu", mock_server=srv, states=probe_states
        )
    assert not rep_buggy.passed
    kinds = {f.kind for f in rep_buggy.findings}
    assert {"GUARD_MISMATCH", "DOUBLE_SUBMIT", "ERROR_MISHANDLED"} <= kinds


def test_task_approval_workflow_stage0_and_optional_live_backend(tmp_path: Path) -> None:
    """Verify task/approval workflow Stage 0 Z3 proofs (and optional live backend via SPECGATE_TWIN_ROOT)."""
    spec = SpecIR.from_yaml(SPECS_DIR / "04_personal_twin_approval.yaml")
    stage0 = verify_spec(spec)
    assert stage0.passed, stage0.summary_lines()
    assert len(stage0.race_conditions) >= 5

    twin_root_env = os.getenv("SPECGATE_TWIN_ROOT")
    if not twin_root_env:
        return
    twin_root = Path(twin_root_env)
    twin_src = twin_root / "src"
    twin_site = twin_root / ".venv" / "Lib" / "site-packages"
    if not twin_src.is_dir():
        return
    if str(twin_src) not in sys.path:
        sys.path.insert(0, str(twin_src))
    if twin_site.is_dir() and str(twin_site) not in sys.path:
        sys.path.append(str(twin_site))

    from twin.api import create_app
    from twin.settings import Settings

    settings = Settings(
        data_dir=tmp_path / "data",
        static_dir=tmp_path / "no_static",
        api_token="specgate-test-token",
        scheduler_enabled=False,
    )
    app = create_app(settings=settings, enable_scheduler=False)
    headers = {"X-Twin-Token": "specgate-test-token"}

    with TestClient(app) as client:
        ctx_ids: dict[str, str | None] = {"task_id": None, "approval_id": None}

        def read_norm_state() -> dict[str, str]:
            tid = ctx_ids["task_id"]
            aid = ctx_ids["approval_id"]
            task = client.get(f"/api/tasks/{tid}", headers=headers).json()
            appr_status = "NONE"
            if aid:
                apprs = client.get("/api/approvals", headers=headers).json()
                match = next((a for a in apprs if a["id"] == aid), None)
                if match:
                    appr_status = str(match["status"]).upper()
            return {
                "task_status": str(task["status"]).upper(),
                "approval_status": appr_status,
            }

        def reset_fn() -> dict[str, str]:
            resp = client.post(
                "/api/tasks",
                headers=headers,
                json={
                    "title": "SpecGate Test Task",
                    "kind": "local_note",
                    "description": "test",
                    "payload": {"content": "specgate-verified"},
                },
            )
            assert resp.status_code == 201
            ctx_ids["task_id"] = resp.json()["id"]
            ctx_ids["approval_id"] = None
            return read_norm_state()

        def execute_fn(call: StepCall) -> tuple[bool, str | None, dict[str, str]]:
            tid = ctx_ids["task_id"]
            aid = ctx_ids["approval_id"]
            if call.action == "CreateApproval":
                resp = client.post(
                    "/api/approvals",
                    headers=headers,
                    json={
                        "task_id": tid,
                        "action_type": "external_email",
                        "title": "Send email",
                        "preview": "preview",
                        "payload": {"to": "test@example.com"},
                    },
                )
                if resp.status_code in (200, 201):
                    ctx_ids["approval_id"] = resp.json()["id"]
                    return True, None, read_norm_state()
                return False, "INVALID_TASK_STATE", read_norm_state()
            if call.action == "Approve":
                if not aid:
                    return False, "NOT_PENDING", read_norm_state()
                resp = client.post(f"/api/approvals/{aid}/approve", headers=headers)
                return (
                    resp.status_code == 200,
                    None if resp.status_code == 200 else "NOT_PENDING",
                    read_norm_state(),
                )
            if call.action == "Reject":
                if not aid:
                    return False, "NOT_PENDING", read_norm_state()
                resp = client.post(f"/api/approvals/{aid}/reject", headers=headers)
                return (
                    resp.status_code == 200,
                    None if resp.status_code == 200 else "NOT_PENDING",
                    read_norm_state(),
                )
            if call.action == "CancelTask":
                resp = client.post(f"/api/tasks/{tid}/cancel", headers=headers)
                return (
                    resp.status_code == 200,
                    None if resp.status_code == 200 else "CANNOT_CANCEL",
                    read_norm_state(),
                )
            if call.action == "ExecuteTask":
                resp = client.post(f"/api/tasks/{tid}/run", headers=headers)
                return (
                    resp.status_code == 200,
                    None if resp.status_code == 200 else "NOT_READY",
                    read_norm_state(),
                )
            raise ValueError(call.action)

        report = run_backend_conformance(spec, reset_fn, execute_fn, num_traces=25, max_steps=6)
        assert report.passed, f"Personal Twin conformance failed: {report.failure} repro={report.minimal_repro}"


def test_z3_bmc_and_race_condition_prover() -> None:
    """Z3 automatically discovers TOCTOU concurrency races before any code is written."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")
    races, checks = detect_race_conditions(spec)
    assert checks >= 10
    race_pairs = {(r.action_a, r.action_b) for r in races}
    # ApproveProof vs RejectProof on AWAITING_VERIFICATION is a classic TOCTOU race!
    assert ("ApproveProof", "RejectProof") in race_pairs
    # SubmitPaymentProof vs CleanupExpiredOrders on PENDING (age >= 72) is a real cron race!
    assert ("SubmitPaymentProof", "CleanupExpiredOrders") in race_pairs


def test_full_verified_factory_build_pipeline_with_real_chrome(tmp_path: Path) -> None:
    """End-to-end `build_and_verify_spec`: Z3 -> CodeGen -> Concurrent BE -> Real Chrome FE = 100% CERTIFIED PASS."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")
    cert = build_and_verify_spec(spec, out_dir=tmp_path / "salespilot_gen", run_browser_checks=True)
    assert cert.passed, cert.summary_lines()
    assert cert.bundle is not None
    assert cert.bundle.backend_path.is_file()
    assert cert.backend_report is not None
    assert cert.backend_report.z3_branch_checks >= 10
    assert cert.backend_report.concurrent_races_tested >= 4
    assert cert.backend_report.idempotency_checks >= 1
    assert "WhatsAppGreetingMenu" in cert.frontend_reports
    assert "MerchantOrderModal" in cert.frontend_reports
    assert all(r.passed for r in cert.frontend_reports.values())


def test_sqlite_persistent_backend_and_typescript_sdk(tmp_path: Path) -> None:
    """v0.4: SQLite BEGIN IMMEDIATE + version CAS backend passes full adversarial/concurrent suite; TS SDK generated."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")
    cert = build_and_verify_spec(
        spec, out_dir=tmp_path / "salespilot_sqlite", run_browser_checks=False, storage="sqlite"
    )
    assert cert.passed, cert.summary_lines()
    assert cert.bundle is not None
    assert cert.bundle.storage == "sqlite"
    be_src = cert.bundle.backend_path.read_text(encoding="utf-8")
    assert "BEGIN IMMEDIATE" in be_src
    assert "idempotency_keys" in be_src
    ts_src = cert.bundle.ts_sdk_path.read_text(encoding="utf-8")
    assert "export type Actor =" in ts_src
    assert "computeWhatsAppGreetingMenuControls" in ts_src
    assert "createSpecClient" in ts_src
    assert "Idempotency-Key" in ts_src


def test_counterexample_guided_auto_repair_loop() -> None:
    """v0.4: Auto-repair loop catches injected stock-leak bug, feeds shrunk counterexample to LLM, converges to PASS."""
    spec = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")
    clean_code = generate_backend_code(spec)
    # Deliberately break RejectProof so it forgets to release stock (`stock_reserved = False`)
    buggy_code = clean_code.replace("next_state['stock_reserved'] = False", "# BUG: forgot to release stock", 1)
    assert buggy_code != clean_code

    class RepairLLM:
        def __init__(self) -> None:
            self.received_prompts: list[str] = []

        def complete(self, system_prompt: str, user_prompt: str) -> str:
            self.received_prompts.append(user_prompt)
            return f"```python\n{clean_code}\n```"

    llm = RepairLLM()
    res = repair_backend_code(spec, initial_code=buggy_code, llm=llm, max_rounds=2, num_traces=25)
    assert res.passed, res.history
    assert res.rounds_used == 1
    assert len(llm.received_prompts) == 1
    # Verify SpecGate fed concrete counterexample evidence to the repair agent
    assert "INVARIANT_VIOLATION" in llm.received_prompts[0] or "RejectProof" in llm.received_prompts[0]


def test_blind_2002_line_prd_zero_config_check_pair_and_full_build(tmp_path: Path) -> None:
    """v0.5: Zero-config Agent-Native `check-pair` + full SQLite + Real Chrome build on blind 2002-line PRD."""
    from specgate.cli import main as cli_main

    report_out = tmp_path / "blind_ecom_report.md"
    rc = cli_main(
        [
            "check-pair",
            str(SPECS_DIR / "05_ecommerce_blind_A.yaml"),
            str(SPECS_DIR / "05_ecommerce_blind_B.yaml"),
            "--out",
            str(report_out),
        ]
    )
    assert rc == 1  # Divergent A vs B -> PM sign-off questions emitted
    md = report_out.read_text(encoding="utf-8")
    assert "Z3_DUAL_DIFF" in md and "STAGE0_PRD_BUG" in md

    spec_b = SpecIR.from_yaml(SPECS_DIR / "05_ecommerce_blind_B.yaml")
    cert = build_and_verify_spec(
        spec_b, out_dir=tmp_path / "blind_ecom_dist", run_browser_checks=True, storage="sqlite", num_traces=25
    )
    assert cert.passed, cert.summary_lines()
    assert cert.backend_report is not None
    assert cert.backend_report.z3_branch_checks >= 40
    assert cert.backend_report.concurrent_races_tested >= 8
    assert cert.backend_report.idempotency_checks >= 8
    assert {"OrderDetailView", "SagaAdminView"} <= set(cert.frontend_reports.keys())
    assert all(r.passed for r in cert.frontend_reports.values())


def test_brownfield_delta_merge_and_z3_upgrade_verification(tmp_path: Path) -> None:
    """v0.6 Brownfield: catches broken legacy invariant & over-refund on buggy delta; certifies clean v2 upgrade."""
    from specgate.upgrade import DeltaSpec, check_upgrade, merge_spec

    base = SpecIR.from_yaml(SPECS_DIR / "01_salespilot_literal_B.yaml")

    # 1. Buggy delta: breaks legacy RejectProof invariant, over-refunds, and leaks refund_btn onto PENDING!
    delta_buggy = DeltaSpec.from_yaml(SPECS_DIR / "06_salespilot_v2_delta_buggy.yaml")
    next_buggy = merge_spec(base, delta_buggy)
    rep_buggy = check_upgrade(base, next_buggy, delta=delta_buggy)
    assert not rep_buggy.safe
    cats = {f.category for f in rep_buggy.findings}
    assert "LEGACY_INVARIANT_BROKEN" in cats
    assert "STAGE0_ERROR" in cats
    assert "INTENTIONAL_CHANGE" in cats  # RejectProof was in patch_actions, still flagged for breaking legacy invariant!

    # 2. Clean delta: zero broken legacy invariants, zero breaking changes, surfaces new PartialRefund race!
    delta_clean = DeltaSpec.from_yaml(SPECS_DIR / "06_salespilot_v2_delta_clean.yaml")
    next_clean = merge_spec(base, delta_clean)
    rep_clean = check_upgrade(base, next_clean, delta=delta_clean)
    assert rep_clean.safe, rep_clean.render_markdown()
    new_race_pairs = {(r.action_a, r.action_b) for r in rep_clean.new_races}
    assert ("PartialRefund", "PartialRefund") in new_race_pairs

    # 3. Full SQLite + TS SDK + Real Chrome Playwright certification on upgraded v2 system!
    cert = build_and_verify_spec(
        next_clean, out_dir=tmp_path / "salespilot_v2", run_browser_checks=True, storage="sqlite", num_traces=25
    )
    assert cert.passed, cert.summary_lines()
    assert {"WhatsAppGreetingMenu", "MerchantOrderModal"} <= set(cert.frontend_reports.keys())
    assert all(r.passed for r in cert.frontend_reports.values())


