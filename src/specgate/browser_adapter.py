"""Stage 2 Real-Browser Verifier: Spec-Derived Mock Server + Playwright Semantic DOM Inspector."""

from __future__ import annotations

import asyncio
import os
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

import uvicorn
import z3
from fastapi import FastAPI, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from playwright.sync_api import sync_playwright

from specgate.conformance import FrontendFinding, FrontendReport, ReferenceOracle
from specgate.ir import ActionSpec, SpecIR
from specgate.verifier import _Z3Context


def _goto_and_wait_state(page: Any, url: str) -> None:
    """Navigate and wait for initial `/_spec/state` hydration without 500ms networkidle penalty."""
    try:
        with page.expect_response(lambda r: "/_spec/state" in r.url, timeout=4000):
            page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(20)
    except Exception:  # noqa: BLE001
        page.goto(url, wait_until="networkidle")


def find_system_browser() -> str | None:
    """Locate an already-installed Chrome or Edge executable to avoid downloading browser binaries."""
    env_path = os.getenv("SPECGATE_BROWSER_PATH")
    if env_path and Path(env_path).is_file():
        return env_path
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class SpecMockServer:
    """Local HTTP Mock Server derived directly from SpecIR, with fault & latency injection."""

    def __init__(
        self,
        spec: SpecIR,
        frontend_html: str | None = None,
    ):
        self.spec = spec
        self.frontend_html = frontend_html
        self.port = _pick_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.oracle = ReferenceOracle(spec)
        self.fault: dict[str, Any] = {"delay_ms": 0, "force_error": None, "force_http": 409}
        self.request_counts: dict[str, int] = {}
        self.app = self._build_app()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    def _build_app(self) -> FastAPI:
        app = FastAPI(title=f"SpecGate Mock ({self.spec.name})")
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )

        if self.frontend_html is not None:
            html_body = self.frontend_html

            @app.get("/", response_class=HTMLResponse)
            def serve_index() -> str:
                return html_body

        @app.get("/_spec/state")
        def get_state() -> dict[str, Any]:
            return dict(self.oracle.state)

        @app.post("/_spec/state")
        async def set_state(request: Request) -> dict[str, Any]:
            data = await request.json()
            self.oracle.state.update(data)
            return dict(self.oracle.state)

        @app.post("/_spec/fault")
        async def set_fault(request: Request) -> dict[str, Any]:
            data = await request.json()
            self.fault.update(data)
            return dict(self.fault)

        @app.get("/_spec/stats")
        def get_stats() -> dict[str, int]:
            return dict(self.request_counts)

        @app.post("/_spec/stats/reset")
        def reset_stats() -> dict[str, str]:
            self.request_counts.clear()
            return {"status": "reset"}

        for action in self.spec.actions:
            if action.api is None:
                continue
            self._mount_action(app, action)

        return app

    def _mount_action(self, app: FastAPI, action: ActionSpec) -> None:
        api = action.api
        assert api is not None

        async def handler(request: Request, x_actor: str = Header(default="")) -> JSONResponse:
            self.request_counts[action.name] = self.request_counts.get(action.name, 0) + 1
            delay_ms = int(self.fault.get("delay_ms") or 0)
            if delay_ms > 0:
                await asyncio.sleep(delay_ms / 1000.0)

            force_err = self.fault.get("force_error")
            if force_err:
                code = int(self.fault.get("force_http") or 409)
                return JSONResponse(
                    {"error": force_err, "state": self.oracle.state}, status_code=code
                )

            try:
                body = await request.json()
                if not isinstance(body, dict):
                    body = {}
            except Exception:  # noqa: BLE001
                body = {}

            actor = x_actor or self.spec.actors[0]
            res = self.oracle.step(action.name, actor, body)
            if res.allowed:
                return JSONResponse({"ok": True, "state": res.next_state}, status_code=200)
            err_code = res.error_codes[0] if res.error_codes else "REJECTED"
            http_status = 400
            for err in action.errors:
                if err.code == err_code:
                    http_status = err.http
                    break
            return JSONResponse({"error": err_code, "state": res.next_state}, status_code=http_status)

        app.add_api_route(api.path, handler, methods=[api.method])

    def set_state(self, state: dict[str, Any]) -> None:
        self.oracle.state = dict(state)

    def set_fault(
        self, delay_ms: int = 0, force_error: str | None = None, force_http: int = 409
    ) -> None:
        self.fault = {"delay_ms": delay_ms, "force_error": force_error, "force_http": force_http}

    def reset_stats(self) -> None:
        self.request_counts.clear()

    def start(self) -> SpecMockServer:
        config = uvicorn.Config(
            self.app, host="127.0.0.1", port=self.port, log_level="error", lifespan="off"
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self._server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError(f"SpecMockServer failed to start on {self.base_url}")

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()


def synthesize_probe_states(spec: SpecIR, view_name: str, limit: int = 12) -> list[dict[str, Any]]:
    """Use Z3 to synthesize diverse valid states covering visible/hidden UI boundaries."""
    ctx = _Z3Context(spec)
    base_env = {"actor": ctx.actor_var, **ctx.state_vars}
    invs = ctx.invariants_z3(base_env)
    view = next(v for v in spec.views if v.name == view_name)

    seen: set[tuple[tuple[str, Any], ...]] = set()
    states: list[dict[str, Any]] = []

    def add_witness(extra_cond: z3.BoolRef) -> None:
        if len(states) >= limit:
            return
        s = z3.Solver()
        s.add(*ctx.state_domain, ctx.actor_domain, *invs, extra_cond)
        if s.check() == z3.sat:
            decoded = ctx.decode_model(s.model(), base_env)
            decoded.pop("actor", None)
            key = tuple(sorted(decoded.items()))
            if key not in seen:
                seen.add(key)
                states.append(decoded)

    for ctrl in view.controls:
        vis = ctx.compile(ctrl.visible_when, base_env)
        add_witness(vis)
        add_witness(z3.Not(vis))

    # Also diversify across enum state fields
    for fname, fspec in spec.state.items():
        if fspec.type == "enum" and fspec.values:
            for val in fspec.values:
                add_witness(ctx.state_vars[fname] == ctx.enum_map[val])

    return states


@dataclass
class BrowserCheckOptions:
    check_double_click: bool = True
    check_error_injection: bool = True
    double_click_delay_ms: int = 220
    input_selector: str = "[data-spec-input]"
    error_selector: str = "[data-spec-error]"
    url_builder: Callable[[str, str], str] | None = None
    pre_submit_fill: dict[str, str] = field(default_factory=dict)


def verify_frontend_with_playwright(
    spec: SpecIR,
    view_name: str,
    mock_server: SpecMockServer,
    states: list[dict[str, Any]] | None = None,
    page_base_url: str | None = None,
    options: BrowserCheckOptions | None = None,
) -> FrontendReport:
    """Drive a real Chrome/Edge browser via Playwright to verify semantic UI bindings, guards,
    rapid double-click locking, and backend error-code resilience."""
    opts = options or BrowserCheckOptions()
    oracle = ReferenceOracle(spec)
    view = next(v for v in spec.views if v.name == view_name)
    probe_states = states if states is not None else synthesize_probe_states(spec, view_name)
    target_base = page_base_url or mock_server.base_url
    browser_exe = find_system_browser()

    findings: list[FrontendFinding] = []
    states_checked = 0
    tested_double_click: set[str] = set()
    tested_errors: set[tuple[str, str]] = set()

    with sync_playwright() as pw:
        launch_kwargs: dict[str, Any] = {"headless": True}
        if browser_exe:
            launch_kwargs["executable_path"] = browser_exe
        browser = pw.chromium.launch(**launch_kwargs)
        try:
            page = browser.new_page()
            page_errors: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            for state in probe_states:
                for actor in spec.actors:
                    states_checked += 1
                    page_errors.clear()
                    mock_server.set_fault(delay_ms=0, force_error=None)
                    mock_server.set_state(state)

                    if opts.url_builder:
                        url = opts.url_builder(target_base, actor)
                    else:
                        url = f"{target_base}/?actor={actor}&api={mock_server.base_url}"

                    _goto_and_wait_state(page, url)
                    expected = oracle.evaluate_view(view_name, actor, state)

                    if page_errors:
                        findings.append(
                            FrontendFinding(
                                view=view_name,
                                kind="ERROR_MISHANDLED",
                                actor=actor,
                                state=state,
                                message=f"Uncaught page error on render: {page_errors}",
                            )
                        )

                    # 1. Verify semantic data bindings (`[data-spec-bind="..."]`)
                    for bname, exp_val in expected["bindings"].items():
                        loc = page.locator(f'[data-spec-bind="{bname}"]')
                        if loc.count() == 0:
                            findings.append(
                                FrontendFinding(
                                    view=view_name,
                                    kind="BINDING_MISMATCH",
                                    actor=actor,
                                    state=state,
                                    message=f"Missing semantic binding anchor `[data-spec-bind=\"{bname}\"]`",
                                )
                            )
                            continue
                        actual_text = (loc.first.text_content() or "").strip()
                        if actual_text != str(exp_val):
                            findings.append(
                                FrontendFinding(
                                    view=view_name,
                                    kind="BINDING_MISMATCH",
                                    actor=actor,
                                    state=state,
                                    message=f"DOM `[data-spec-bind=\"{bname}\"]` rendered {actual_text!r}, expected {str(exp_val)!r}",
                                )
                            )

                    # 2. Verify control visibility & disabled guards (`[data-spec-control="..."]`)
                    for ctrl in view.controls:
                        exp_c = expected["controls"][ctrl.name]
                        loc = page.locator(f'[data-spec-control="{ctrl.name}"]')
                        actual_vis = loc.count() > 0 and loc.first.is_visible()
                        if actual_vis != exp_c["visible"]:
                            findings.append(
                                FrontendFinding(
                                    view=view_name,
                                    kind="GUARD_MISMATCH",
                                    actor=actor,
                                    state=state,
                                    message=(
                                        f"DOM control `{ctrl.name}` visible={actual_vis}, "
                                        f"expected {exp_c['visible']}"
                                    ),
                                )
                            )
                            continue

                        if not actual_vis:
                            continue

                        actual_dis = loc.first.is_disabled()
                        if actual_dis != exp_c["disabled"]:
                            findings.append(
                                FrontendFinding(
                                    view=view_name,
                                    kind="GUARD_MISMATCH",
                                    actor=actor,
                                    state=state,
                                    message=(
                                        f"DOM control `{ctrl.name}` disabled={actual_dis}, "
                                        f"expected {exp_c['disabled']}"
                                    ),
                                )
                            )
                            continue

                        if actual_dis:
                            continue

                        # 3. Real browser rapid double-click check (once per clickable control)
                        if (
                            opts.check_double_click
                            and ctrl.lock_on_submit
                            and ctrl.name not in tested_double_click
                        ):
                            tested_double_click.add(ctrl.name)
                            mock_server.reset_stats()
                            mock_server.set_state(state)
                            mock_server.set_fault(delay_ms=opts.double_click_delay_ms, force_error=None)
                            _goto_and_wait_state(page, url)
                            for sel, val in opts.pre_submit_fill.items():
                                if page.locator(sel).count() > 0:
                                    page.locator(sel).first.fill(val)
                            # Fire two rapid real clicks via JS dispatch/Playwright without waiting
                            btn = page.locator(f'[data-spec-control="{ctrl.name}"]').first
                            btn.click()
                            if btn.is_visible() and not btn.is_disabled():
                                btn.click(force=True)
                            page.wait_for_timeout(opts.double_click_delay_ms + 180)
                            sent = mock_server.request_counts.get(ctrl.action, 0)
                            if sent != 1:
                                findings.append(
                                    FrontendFinding(
                                        view=view_name,
                                        kind="DOUBLE_SUBMIT",
                                        actor=actor,
                                        state=state,
                                        message=(
                                            f"Real browser rapid double-click on `{ctrl.name}` sent "
                                            f"{sent} HTTP requests to `{ctrl.action}` (expected 1)."
                                        ),
                                    )
                                )

                        # 4. Real browser fault injection check (once per control × error_code)
                        if opts.check_error_injection and ctrl.on_error:
                            action_spec = spec.get_action(ctrl.action)
                            err_http_map = {e.code: e.http for e in action_spec.errors}
                            for err_code in ctrl.on_error:
                                if err_code == "FORBIDDEN":
                                    continue
                                if (ctrl.name, err_code) in tested_errors:
                                    continue
                                tested_errors.add((ctrl.name, err_code))
                                page_errors.clear()
                                mock_server.set_state(state)
                                mock_server.set_fault(
                                    delay_ms=0,
                                    force_error=err_code,
                                    force_http=err_http_map.get(err_code, 409),
                                )
                                _goto_and_wait_state(page, url)
                                typed_val = "keep-me-123"
                                inp = page.locator(opts.input_selector)
                                had_input = inp.count() > 0 and inp.first.is_visible()
                                if had_input:
                                    inp.first.fill(typed_val)
                                page.locator(f'[data-spec-control="{ctrl.name}"]').first.click()
                                page.wait_for_timeout(150)

                                err_banner = page.locator(opts.error_selector)
                                err_shown = (
                                    err_banner.count() > 0
                                    and err_banner.first.is_visible()
                                    and bool((err_banner.first.text_content() or "").strip())
                                )
                                form_kept = (not had_input) or (inp.first.input_value() == typed_val)
                                if page_errors or not err_shown or not form_kept:
                                    findings.append(
                                        FrontendFinding(
                                            view=view_name,
                                            kind="ERROR_MISHANDLED",
                                            actor=actor,
                                            state=state,
                                            message=(
                                                f"Injected `{err_code}` on `{ctrl.name}`: "
                                                f"page_errors={page_errors}, err_shown={err_shown}, form_kept={form_kept}"
                                            ),
                                        )
                                    )
        finally:
            browser.close()

    return FrontendReport(
        spec_name=spec.name,
        passed=len(findings) == 0,
        states_checked=states_checked,
        findings=findings,
    )
