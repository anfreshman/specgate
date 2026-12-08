"""CLI entry point for SpecGate."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from specgate.browser_adapter import SpecMockServer, verify_frontend_with_playwright
from specgate.compiler import (
    _DEFENSIVE_SYSTEM_PROMPT,
    _LITERAL_SYSTEM_PROMPT,
    CompilationResult,
    CompileAttempt,
    OpenAICompatibleClient,
    build_ambiguity_questions,
    compile_prd_file,
)
from specgate.ir import SpecIR
from specgate.pipeline import build_and_verify_spec
from specgate.repair import repair_backend_code
from specgate.scenarios import generate_scenarios
from specgate.upgrade import DeltaSpec, check_upgrade, merge_spec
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

    p_prompt = sub.add_parser(
        "prompt",
        help="Zero-config Agent-Native mode: print Persona A/B formalization prompt for the host coding agent",
    )
    p_prompt.add_argument("prd", help="Path to Markdown PRD file")
    p_prompt.add_argument("--persona", choices=["literal", "defensive"], default="literal")
    p_prompt.add_argument("--skeleton", default=None, help="Optional Spec A YAML path so Persona B reuses symbol names")

    p_pair = sub.add_parser(
        "check-pair",
        help="Zero-config Agent-Native mode: run Stage 0 Z3 + Dual-Diff + PM sign-off report on Agent-generated Spec A & B",
    )
    p_pair.add_argument("spec_a", help="Path to Literal Spec A YAML")
    p_pair.add_argument("spec_b", help="Path to Defensive Spec B YAML")
    p_pair.add_argument("--out", default=None, help="Optional path to write Markdown decision report")

    p_merge = sub.add_parser(
        "merge",
        help="Brownfield mode: merge an incremental DeltaSpec YAML onto a baseline SpecIR YAML",
    )
    p_merge.add_argument("base", help="Path to baseline SpecIR YAML")
    p_merge.add_argument("delta", help="Path to incremental DeltaSpec YAML")
    p_merge.add_argument("--out", required=True, help="Output path for merged next SpecIR YAML")

    p_upg = sub.add_parser(
        "check-upgrade",
        help="Brownfield mode: Z3 cross-version regression, breaking-change, and new-race proof (base -> next)",
    )
    p_upg.add_argument("base", help="Path to baseline SpecIR YAML")
    p_upg.add_argument("next_spec", help="Path to upgraded next SpecIR YAML")
    p_upg.add_argument("--delta", default=None, help="Optional DeltaSpec YAML to distinguish intentional vs unexpected changes")
    p_upg.add_argument("--out", default=None, help="Optional path to write Markdown upgrade report")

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

    if args.cmd == "prompt":
        prd_text = Path(args.prd).read_text(encoding="utf-8")
        sys_p = _LITERAL_SYSTEM_PROMPT if args.persona == "literal" else _DEFENSIVE_SYSTEM_PROMPT
        out_parts = [f"=== SYSTEM ({args.persona.upper()}) ===", sys_p, "", "=== USER ===", f"Formalize this PRD into SpecIR YAML:\n\n{prd_text}"]
        if args.skeleton:
            skel = Path(args.skeleton).read_text(encoding="utf-8")
            out_parts.append(
                f"\nReuse the same `actors`, `state` field names, and `actions` names as:\n```yaml\n{skel}\n```"
            )
        print("\n".join(out_parts))
        return 0

    if args.cmd == "check-pair":
        pa, pb = Path(args.spec_a), Path(args.spec_b)
        spec_a, spec_b = SpecIR.from_yaml(pa), SpecIR.from_yaml(pb)
        rep_a, rep_b = verify_spec(spec_a), verify_spec(spec_b)
        diff_rep = diff_specs(spec_a, spec_b)
        questions = build_ambiguity_questions(rep_a, diff_rep)
        chosen = spec_b if rep_b.passed else spec_a
        result = CompilationResult(
            prd_source=spec_a.source_prd or str(pa),
            attempt_a=CompileAttempt(spec=spec_a, raw_yaml=pa.read_text(encoding="utf-8"), attempts=1),
            attempt_b=CompileAttempt(spec=spec_b, raw_yaml=pb.read_text(encoding="utf-8"), attempts=1),
            report_a=rep_a,
            report_b=rep_b,
            diff_report=diff_rep,
            questions=questions,
            scenarios=generate_scenarios(chosen),
        )
        md = result.render_markdown()
        if args.out:
            Path(args.out).write_text(md, encoding="utf-8")
        print(md)
        return 0 if (rep_b.passed and diff_rep.equivalent) else 1

    if args.cmd == "merge":
        import yaml

        base = SpecIR.from_yaml(args.base)
        delta = DeltaSpec.from_yaml(args.delta)
        merged = merge_spec(base, delta)
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            yaml.safe_dump(merged.model_dump(exclude_none=True), sort_keys=False),
            encoding="utf-8",
        )
        print(
            f"[SpecGate Merge] {base.name} + {delta.name} -> {out_path} "
            f"({len(merged.state)} state fields, {len(merged.invariants)} invariants, {len(merged.actions)} actions)"
        )
        return 0

    if args.cmd == "check-upgrade":
        base = SpecIR.from_yaml(args.base)
        next_sp = SpecIR.from_yaml(args.next_spec)
        delta_obj = DeltaSpec.from_yaml(args.delta) if args.delta else None
        rep = check_upgrade(base, next_sp, delta=delta_obj)
        md = rep.render_markdown()
        if args.out:
            Path(args.out).write_text(md, encoding="utf-8")
        print(md)
        return 0 if rep.safe else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
