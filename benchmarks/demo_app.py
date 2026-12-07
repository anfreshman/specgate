"""Demo FastAPI backend + Frontend View Controller for SalesPilot PRD (Stage 1 & Stage 2 verification)."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class SettingsPayload(BaseModel):
    allow_cod: bool
    allow_transfer: bool
    has_bank_details: bool


class ProofPayload(BaseModel):
    has_receipt_image: bool


def create_salespilot_app(inject_backend_bug: bool = False) -> FastAPI:
    """Create a real FastAPI app implementing SalesPilot Payment System Upgrade PRD."""
    app = FastAPI(title="SalesPilot Payment Demo")

    def default_state() -> dict[str, Any]:
        return {
            "allow_cod": True,
            "allow_transfer": True,
            "has_bank_details": True,
            "payment_method": "BANK_TRANSFER",
            "payment_status": "PENDING",
            "order_age_hours": 1,
            "stock_reserved": True,
        }

    store: dict[str, Any] = default_state()

    @app.post("/_test/reset")
    def reset() -> dict[str, Any]:
        store.clear()
        store.update(default_state())
        return dict(store)

    @app.get("/_test/state")
    def read_state() -> dict[str, Any]:
        return dict(store)

    @app.post("/api/settings")
    def update_settings(
        body: SettingsPayload, x_actor: str = Header(default="CUSTOMER")
    ) -> JSONResponse:
        if x_actor != "MERCHANT":
            return JSONResponse({"error": "FORBIDDEN", "state": store}, status_code=403)
        if not body.allow_cod and not body.allow_transfer:
            return JSONResponse({"error": "NO_PAYMENT_METHOD", "state": store}, status_code=400)
        if body.allow_transfer and not body.has_bank_details:
            return JSONResponse({"error": "MISSING_BANK_DETAILS", "state": store}, status_code=400)
        store["allow_cod"] = body.allow_cod
        store["allow_transfer"] = body.allow_transfer
        store["has_bank_details"] = body.has_bank_details
        return JSONResponse({"ok": True, "state": store}, status_code=200)

    @app.post("/api/orders/proof")
    def submit_proof(
        body: ProofPayload, x_actor: str = Header(default="CUSTOMER")
    ) -> JSONResponse:
        if x_actor != "CUSTOMER":
            return JSONResponse({"error": "FORBIDDEN", "state": store}, status_code=403)
        if store["payment_method"] != "BANK_TRANSFER":
            return JSONResponse({"error": "NOT_BANK_TRANSFER", "state": store}, status_code=400)
        if store["payment_status"] != "PENDING":
            return JSONResponse({"error": "INVALID_STATUS", "state": store}, status_code=409)
        if not body.has_receipt_image:
            return JSONResponse({"error": "MISSING_RECEIPT", "state": store}, status_code=400)
        store["payment_status"] = "AWAITING_VERIFICATION"
        return JSONResponse({"ok": True, "state": store}, status_code=200)

    @app.post("/api/orders/approve")
    def approve_proof(x_actor: str = Header(default="CUSTOMER")) -> JSONResponse:
        if x_actor != "MERCHANT":
            return JSONResponse({"error": "FORBIDDEN", "state": store}, status_code=403)
        if store["payment_status"] != "AWAITING_VERIFICATION":
            return JSONResponse({"error": "INVALID_STATUS", "state": store}, status_code=409)
        store["payment_status"] = "PAID"
        return JSONResponse({"ok": True, "state": store}, status_code=200)

    @app.post("/api/orders/reject")
    def reject_proof(x_actor: str = Header(default="CUSTOMER")) -> JSONResponse:
        if x_actor != "MERCHANT":
            return JSONResponse({"error": "FORBIDDEN", "state": store}, status_code=403)
        if store["payment_status"] != "AWAITING_VERIFICATION":
            return JSONResponse({"error": "INVALID_STATUS", "state": store}, status_code=409)
        store["payment_status"] = "CANCELLED"
        if not inject_backend_bug:
            # Classic stateful bug when omitted: forgets to release stock on rejection!
            store["stock_reserved"] = False
        return JSONResponse({"ok": True, "state": store}, status_code=200)

    @app.post("/api/cron/cleanup")
    def cleanup_expired(x_actor: str = Header(default="CUSTOMER")) -> JSONResponse:
        if x_actor != "CRON":
            return JSONResponse({"error": "FORBIDDEN", "state": store}, status_code=403)
        if (
            store["payment_method"] != "BANK_TRANSFER"
            or store["payment_status"] != "PENDING"
            or store["order_age_hours"] < 72
        ):
            return JSONResponse({"error": "NOT_ELIGIBLE", "state": store}, status_code=400)
        store["payment_status"] = "CANCELLED"
        store["stock_reserved"] = False
        return JSONResponse({"ok": True, "state": store}, status_code=200)

    return app


class SalesPilotFrontendController:
    """Simulated Frontend View Controller implementing semantic bindings & guards."""

    def __init__(self, inject_frontend_bug: bool = False):
        self.inject_frontend_bug = inject_frontend_bug

    def render_greeting_menu(self, actor: str, state: dict[str, Any]) -> dict[str, Any]:
        if self.inject_frontend_bug:
            # Reproduces literal PRD bug: forgets `payment_method == BANK_TRANSFER`
            show_btn = (
                actor == "CUSTOMER"
                and state["payment_status"] == "PENDING"
                and state["allow_transfer"]
            )
        else:
            show_btn = (
                actor == "CUSTOMER"
                and state["payment_method"] == "BANK_TRANSFER"
                and state["payment_status"] == "PENDING"
                and state["allow_transfer"]
            )
        return {
            "bindings": {"order_status": state["payment_status"]},
            "controls": {"submit_proof_btn": {"visible": show_btn, "disabled": False}},
        }

    def simulate_double_click(self, control: str, actor: str, state: dict[str, Any]) -> int:
        # Buggy UI fails to lock button while inflight -> sends 2 duplicate POSTs
        return 2 if self.inject_frontend_bug else 1

    def simulate_error(
        self, control: str, error_code: str, actor: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        if self.inject_frontend_bug and error_code == "INVALID_STATUS":
            return {"crashed": False, "shown_error": False}
        return {"crashed": False, "shown_error": True, "kept_form": True}


def render_salespilot_spa_html(inject_frontend_bug: bool = False) -> str:
    """Real HTML+JS SPA with `data-spec-*` semantic anchors for Stage 2 Playwright verification."""
    bug_flag = "true" if inject_frontend_bug else "false"
    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>SalesPilot Greeting UI</title></head>
<body>
  <h1>Order Status: <span data-spec-bind="order_status">LOADING</span></h1>
  <input id="receipt-note" data-spec-input type="text" placeholder="Receipt reference" />
  <button id="submit-proof" data-spec-control="submit_proof_btn" style="display:none">
    Submit Payment Proof
  </button>
  <div id="err-box" data-spec-error style="display:none;color:red"></div>

  <script>
    const BUG_MODE = {bug_flag};
    const params = new URLSearchParams(window.location.search);
    const actor = params.get("actor") || "CUSTOMER";
    const apiBase = params.get("api") || "";
    const statusEl = document.querySelector('[data-spec-bind="order_status"]');
    const btnEl = document.querySelector('[data-spec-control="submit_proof_btn"]');
    const inputEl = document.querySelector('[data-spec-input]');
    const errEl = document.querySelector('[data-spec-error]');
    let inflight = false;

    async function loadState() {{
      const resp = await fetch(`${{apiBase}}/_spec/state`);
      const st = await resp.json();
      statusEl.textContent = st.payment_status;
      const visible = BUG_MODE
        ? (actor === "CUSTOMER" && st.payment_status === "PENDING" && st.allow_transfer)
        : (actor === "CUSTOMER" && st.payment_method === "BANK_TRANSFER" && st.payment_status === "PENDING" && st.allow_transfer);
      btnEl.style.display = visible ? "inline-block" : "none";
      btnEl.disabled = false;
    }}

    btnEl.addEventListener("click", async () => {{
      if (!BUG_MODE) {{
        if (inflight) return;
        inflight = true;
        btnEl.disabled = true;
      }}
      errEl.style.display = "none";
      errEl.textContent = "";
      try {{
        const resp = await fetch(`${{apiBase}}/api/orders/proof`, {{
          method: "POST",
          headers: {{ "Content-Type": "application/json", "X-Actor": actor }},
          body: JSON.stringify({{ has_receipt_image: true }})
        }});
        const data = await resp.json();
        if (!resp.ok) {{
          if (BUG_MODE && data.error === "INVALID_STATUS") {{
            // Buggy frontend swallows 409 error AND wipes the user's form!
            inputEl.value = "";
            return;
          }}
          errEl.textContent = `Error: ${{data.error || resp.status}}`;
          errEl.style.display = "block";
        }} else if (data.state) {{
          statusEl.textContent = data.state.payment_status;
        }}
      }} finally {{
        if (!BUG_MODE) {{
          inflight = false;
          btnEl.disabled = false;
        }}
      }}
    }});

    loadState();
  </script>
</body>
</html>
"""

