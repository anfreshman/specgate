"""CLI entry point for SpecGate."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from specgate.browser_adapter import SpecMockServer, verify_frontend_with_playwright
from specgate.compiler import OpenAICompatibleClient, compile_prd_file
from specgate.ir import SpecIR
from specgate.pipeline import build_and_verify_spec
from specgate.repair import repair_backend_code
from specgate.scenarios import generate_scenarios
from specgate.verifier import diff_specs, verify_spec


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="specgate", description="Executable PRD Verifier")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ver = sub.add_parser("verify", help="Run Stage 0 Z3 verification on a Spec IR YAML file")
    p_ver.add_argument("spec", help="Path to Spec IR YAML")

    p_diff = sub.add_parser("diff", help="Run Dual-Formalization Z3 Equivalence Check on two Spec IRs")
    p_diff.add_argument("spec_a", help="Path to Spec A YAML")
    p_diff.add_argument("spec_b", help="Path to Spec B YAML")

    p_scen = sub.add_parser("scenarios", help="Generate concrete human-reviewable scenarios from Spec IR")
    p_scen.add_argument("spec", help="Path to Spec IR YAML")

    p_comp = sub.add_parser(
        "compile",
        help="Compile a Markdown PRD via LLM Dual-Formalization + Z3 ambiguity question synthesis",
    )
    p_comp.add_argument("prd", help="Path to Markdown PRD file")
    p_comp.add_argument("--out-dir", default=None, help="Directory to write Spec A, Spec B, and Markdown report")
    p_comp.add_argument("--model", default=None, help="LLM model name override")
    p_comp.add_argument("--base-url", default=None, help="OpenAI-compatible base URL override")
    p_comp.add_argument("--retries", type=int, default=3, help="Max auto-repair attempts per spec")

    p_ui = sub.add_parser(
        "verify-ui",
        help="Run Stage 2 real-browser Playwright semantic UI verification against a live frontend URL",
    )
    p_ui.add_argument("spec", help="Path to Spec IR YAML")
    p_ui.add_argument("--view", required=True, help="View name declared in Spec IR")
    p_ui.add_argument("--url", required=True, help="Running frontend URL (e.g. http://127.0.0.1:5173)")

    p_build = sub.add_parser(
        "build",
        help="Run full verified factory: Stage 0 Z3 -> FE/BE/TS CodeGen -> Concurrent BE -> Real Chrome FE",
    )
    p_build.add_argument("spec", help="Path to Spec IR YAML")
    p_build.add_argument("--out-dir", required=True, help="Directory to output generated FE/BE/TS code")
    p_build.add_argument("--storage", choices=["memory", "sqlite"], default="sqlite", help="Backend persistence engine")
    p_build.add_argument("--no-browser", action="store_true", help="Skip Stage 2 Chrome Playwright checks")

    p_rep = sub.add_parser(
        "repair",
        help="Run counterexample-guided LLM auto-repair loop on a custom backend until CERTIFIED PASS",
    )
    p_rep.add_argument("spec", help="Path to frozen Spec IR YAML")
    p_rep.add_argument("backend", help="Path to custom FastAPI backend Python file")
    p_rep.add_argument("--out", default=None, help="Output path for repaired Python file (defaults to overwriting input)")
    p_rep.add_argument("--rounds", type=int, default=3, help="Max repair rounds")
    p_rep.add_argument("--model", default=None, help="LLM model name override")
    p_rep.add_argument("--base-url", default=None, help="OpenAI-compatible base URL override")

    args = parser.parse_args(argv)

    if args.cmd == "verify":
        spec = SpecIR.from_yaml(args.spec)
        report = verify_spec(spec)
        print("\n".join(report.summary_lines()))
        return 0 if report.passed else 1

    if args.cmd == "diff":
        spec_a = SpecIR.from_yaml(args.spec_a)
        spec_b = SpecIR.from_yaml(args.spec_b)
        report = diff_specs(spec_a, spec_b)
        print("\n".join(report.summary_lines()))
        return 0 if report.equivalent else 1

    if args.cmd == "scenarios":
        spec = SpecIR.from_yaml(args.spec)
        scenarios = generate_scenarios(spec)
        print(f"[SpecGate Concrete Scenarios] {spec.name}: {len(scenarios)} reviewable stories")
        for idx, sc in enumerate(scenarios, 1):
            print(f"  {idx}. [{sc.kind}] {sc.target}: {sc.description}")
            print(f"     Context: {sc.state_and_input}")
            print(f"     Expect : {sc.expected_outcome}")
        return 0

    if args.cmd == "compile":
        client = OpenAICompatibleClient(base_url=args.base_url, model=args.model)
        result = compile_prd_file(args.prd, llm_a=client, max_retries=args.retries, out_dir=args.out_dir)
        print(result.render_markdown())
        return 0 if (result.report_b.passed and result.diff_report.equivalent) else 1

    if args.cmd == "verify-ui":
        spec = SpecIR.from_yaml(args.spec)
        with SpecMockServer(spec) as mock_srv:
            report = verify_frontend_with_playwright(
                spec, view_name=args.view, mock_server=mock_srv, page_base_url=args.url
            )
        status = "PASS" if report.passed else "FAIL"
        print(f"[SpecGate Stage 2 Playwright] {report.spec_name}: {status} ({report.states_checked} checks, {len(report.findings)} findings)")
        for idx, f in enumerate(report.findings, 1):
            print(f"  {idx}. [{f.kind}] actor={f.actor} state={f.state}: {f.message}")
        return 0 if report.passed else 1

    if args.cmd == "build":
        spec = SpecIR.from_yaml(args.spec)
        cert = build_and_verify_spec(
            spec,
            out_dir=args.out_dir,
            run_browser_checks=not args.no_browser,
            storage=args.storage,
        )
        print("\n".join(cert.summary_lines()))
        return 0 if cert.passed else 1

    if args.cmd == "repair":
        spec = SpecIR.from_yaml(args.spec)
        src_path = Path(args.backend)
        client = OpenAICompatibleClient(base_url=args.base_url, model=args.model)
        res = repair_backend_code(
            spec,
            initial_code=src_path.read_text(encoding="utf-8"),
            llm=client,
            max_rounds=args.rounds,
        )
        status = "CERTIFIED PASS" if res.passed else "FAILED"
        print(f"[SpecGate Auto-Repair] {spec.name}: {status} (rounds={res.rounds_used})")
        for rd in res.history:
            print(f"  Round {rd.round_index}: passed={rd.passed}")
            if not rd.passed:
                print("    " + rd.feedback.replace("\n", "\n    "))
        if res.passed:
            out_path = Path(args.out) if args.out else src_path
            out_path.write_text(res.final_code, encoding="utf-8")
            print(f"  Wrote certified backend to: {out_path}")
        return 0 if res.passed else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
