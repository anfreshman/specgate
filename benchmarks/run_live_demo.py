"""One-command showcase: prints live Playwright Chrome findings & Personal Twin shrunk reproducer."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.demo_app import render_salespilot_spa_html
from specgate.browser_adapter import SpecMockServer, verify_frontend_with_playwright
from specgate.conformance import StepCall, run_backend_conformance
from specgate.ir import SpecIR

ROOT = Path(__file__).resolve().parent.parent
SPECS_DIR = ROOT / "benchmarks" / "specs"


def demo_playwright() -> None:
    print("=== [1] Real Chrome Playwright Verification (SalesPilot SPA) ===")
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
    ]
    with SpecMockServer(spec, frontend_html=render_salespilot_spa_html(inject_frontend_bug=False)) as srv:
        clean = verify_frontend_with_playwright(spec, "WhatsAppGreetingMenu", srv, states=probe_states)
    print(f"  Clean SPA: passed={clean.passed} (checked {clean.states_checked} actor x state combinations)")

    with SpecMockServer(spec, frontend_html=render_salespilot_spa_html(inject_frontend_bug=True)) as srv:
        buggy = verify_frontend_with_playwright(spec, "WhatsAppGreetingMenu", srv, states=probe_states)
    print(f"  Buggy SPA: passed={buggy.passed} ({len(buggy.findings)} real Chrome findings):")
    for idx, f in enumerate(buggy.findings, 1):
        print(f"    {idx}. [{f.kind}] actor={f.actor} pm={f.state['payment_method']}: {f.message}")


def demo_external_approval_backend() -> None:
    twin_root_env = os.getenv("SPECGATE_TWIN_ROOT")
    if not twin_root_env:
        print("\n=== [2] External Approval Backend Demo skipped (set SPECGATE_TWIN_ROOT to run) ===")
        return
    print("\n=== [2] Live Conformance on External Approval Backend (Isolated Temp SQLite) ===")
    spec = SpecIR.from_yaml(SPECS_DIR / "04_personal_twin_approval.yaml")
    twin_root = Path(twin_root_env)
    twin_src = twin_root / "src"
    twin_site = twin_root / ".venv" / "Lib" / "site-packages"
    if str(twin_src) not in sys.path:
        sys.path.insert(0, str(twin_src))
    if twin_site.is_dir() and str(twin_site) not in sys.path:
        sys.path.append(str(twin_site))

    from twin.api import create_app
    from twin.settings import Settings

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        settings = Settings(
            data_dir=tmp_path / "data",
            static_dir=tmp_path / "no_static",
            api_token="specgate-demo-token",
            scheduler_enabled=False,
        )
        app = create_app(settings=settings, enable_scheduler=False)
        headers = {"X-Twin-Token": "specgate-demo-token"}
        with TestClient(app) as client:
            ctx: dict[str, str | None] = {"task_id": None, "approval_id": None}

            def read_state() -> dict[str, str]:
                task = client.get(f"/api/tasks/{ctx['task_id']}", headers=headers).json()
                appr_st = "NONE"
                if ctx["approval_id"]:
                    apprs = client.get("/api/approvals", headers=headers).json()
                    m = next((a for a in apprs if a["id"] == ctx["approval_id"]), None)
                    if m:
                        appr_st = str(m["status"]).upper()
                return {"task_status": str(task["status"]).upper(), "approval_status": appr_st}

            def reset_fn() -> dict[str, str]:
                r = client.post(
                    "/api/tasks",
                    headers=headers,
                    json={
                        "title": "Demo Task",
                        "kind": "local_note",
                        "description": "demo",
                        "payload": {"content": "verified artifact"},
                    },
                )
                ctx["task_id"] = r.json()["id"]
                ctx["approval_id"] = None
                return read_state()

            def exec_fn(call: StepCall) -> tuple[bool, str | None, dict[str, str]]:
                tid, aid = ctx["task_id"], ctx["approval_id"]
                if call.action == "CreateApproval":
                    r = client.post(
                        "/api/approvals",
                        headers=headers,
                        json={
                            "task_id": tid,
                            "action_type": "external_email",
                            "title": "Send email",
                            "preview": "preview",
                            "payload": {"to": "a@b.com"},
                        },
                    )
                    if r.status_code in (200, 201):
                        ctx["approval_id"] = r.json()["id"]
                        return True, None, read_state()
                    return False, "INVALID_TASK_STATE", read_state()
                if call.action == "Approve":
                    if not aid:
                        return False, "NOT_PENDING", read_state()
                    r = client.post(f"/api/approvals/{aid}/approve", headers=headers)
                    return r.status_code == 200, None if r.status_code == 200 else "NOT_PENDING", read_state()
                if call.action == "Reject":
                    if not aid:
                        return False, "NOT_PENDING", read_state()
                    r = client.post(f"/api/approvals/{aid}/reject", headers=headers)
                    return r.status_code == 200, None if r.status_code == 200 else "NOT_PENDING", read_state()
                if call.action == "CancelTask":
                    r = client.post(f"/api/tasks/{tid}/cancel", headers=headers)
                    return r.status_code == 200, None if r.status_code == 200 else "CANNOT_CANCEL", read_state()
                if call.action == "ExecuteTask":
                    r = client.post(f"/api/tasks/{tid}/run", headers=headers)
                    return r.status_code == 200, None if r.status_code == 200 else "NOT_READY", read_state()
                raise ValueError(call.action)

            rep = run_backend_conformance(spec, reset_fn, exec_fn, num_traces=25, max_steps=6)
            print(f"  passed={rep.passed} (caught on trace #{rep.traces_run})")
            if rep.failure:
                print(f"  Minimal Repro ({len(rep.minimal_repro)} steps): {[s.action for s in rep.minimal_repro]}")
                print(f"  Reason  : {rep.failure.reason}")
                print(f"  Expected: {rep.failure.expected}")
                print(f"  Actual  : {rep.failure.actual}")


if __name__ == "__main__":
    demo_playwright()
    demo_external_approval_backend()
