"""Counterexample-Guided Synthesis & Auto-Repair Loop (`SpecGate` Oracle -> LLM Patch -> Re-Verify)."""

from __future__ import annotations

import importlib.util
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from specgate.compiler import LLMBackend
from specgate.ir import SpecIR
from specgate.pipeline import AdversarialSuiteReport, run_adversarial_backend_suite
from specgate.verifier import verify_spec

_REPAIR_SYSTEM_PROMPT = """\
You are a Principal Backend Engineer fixing a FastAPI backend so that it strictly satisfies a
frozen SpecGate SpecIR. The SpecIR and adversarial verification suite are READ-ONLY and cannot
be modified. Return ONLY the complete fixed Python module (inside a ```python code block).
Ensure atomic locking for concurrency races, Idempotency-Key handling where required, and exact
state transitions/error codes matching the SpecIR.
"""


def extract_python_block(text: str) -> str:
    match = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text.strip()


def _format_feedback(report: AdversarialSuiteReport | None, runtime_error: str | None) -> str:
    if runtime_error:
        return f"Runtime/Syntax Error loading backend:\n{runtime_error}"
    assert report is not None
    lines: list[str] = ["Adversarial Conformance Verification FAILED with these exact counterexamples:"]
    for msg in report.z3_branch_failures[:5]:
        lines.append(f"- [Z3_BRANCH] {msg}")
    if report.stateful_report and not report.stateful_report.passed and report.stateful_report.failure:
        f = report.stateful_report.failure
        steps = [
            f"{s.action}(actor={s.actor}, inputs={s.inputs})"
            for s in report.stateful_report.minimal_repro
        ]
        lines.append(
            f"- [STATEFUL_MINIMAL_REPRO ({len(steps)} steps)] {' -> '.join(steps)}\n"
            f"  Reason  : {f.reason}\n"
            f"  Expected: {f.expected}\n"
            f"  Actual  : {f.actual}"
        )
    for msg in report.concurrent_failures[:5]:
        lines.append(f"- [CONCURRENCY_RACE] {msg}")
    for msg in report.idempotency_failures[:5]:
        lines.append(f"- [IDEMPOTENCY] {msg}")
    return "\n".join(lines)


def _evaluate_candidate(
    spec: SpecIR, code: str, races: list, num_traces: int
) -> tuple[AdversarialSuiteReport | None, str | None]:
    with tempfile.TemporaryDirectory() as tmp:
        mod_path = Path(tmp) / "candidate_backend.py"
        mod_path.write_text(code, encoding="utf-8")
        try:
            spec_mod = importlib.util.spec_from_file_location("specgate_repair_cand", mod_path)
            if spec_mod is None or spec_mod.loader is None:
                return None, "Failed to create module spec"
            mod = importlib.util.module_from_spec(spec_mod)
            spec_mod.loader.exec_module(mod)
            app = mod.create_app()
        except Exception as exc:  # noqa: BLE001
            return None, f"{type(exc).__name__}: {exc}"
        try:
            rep = run_adversarial_backend_suite(spec, app, races=races, num_traces=num_traces)
            return rep, None
        except Exception as exc:  # noqa: BLE001
            return None, f"Test execution error: {type(exc).__name__}: {exc}"


@dataclass
class RepairRound:
    round_index: int
    passed: bool
    feedback: str


@dataclass
class RepairResult:
    spec_name: str
    passed: bool
    rounds_used: int
    final_code: str
    final_report: AdversarialSuiteReport | None
    history: list[RepairRound] = field(default_factory=list)


def repair_backend_code(
    spec: SpecIR,
    initial_code: str,
    llm: LLMBackend,
    max_rounds: int = 3,
    num_traces: int = 35,
) -> RepairResult:
    """Iteratively verify custom backend code against SpecGate Oracle and feed shrunk counterexamples
    to an LLM repair agent until 100% CERTIFIED PASS."""
    stage0 = verify_spec(spec)
    if not stage0.passed:
        raise ValueError(f"Spec `{spec.name}` failed Stage 0 verification; fix SpecIR before repairing code.")

    spec_yaml = yaml.safe_dump(spec.model_dump(exclude_none=True), sort_keys=False)
    current_code = initial_code
    history: list[RepairRound] = []

    for r in range(max_rounds + 1):
        rep, err = _evaluate_candidate(spec, current_code, stage0.race_conditions, num_traces)
        if err is None and rep is not None and rep.passed:
            history.append(RepairRound(round_index=r, passed=True, feedback="CERTIFIED PASS"))
            return RepairResult(
                spec_name=spec.name,
                passed=True,
                rounds_used=r,
                final_code=current_code,
                final_report=rep,
                history=history,
            )

        feedback = _format_feedback(rep, err)
        history.append(RepairRound(round_index=r, passed=False, feedback=feedback))
        if r == max_rounds:
            return RepairResult(
                spec_name=spec.name,
                passed=False,
                rounds_used=r,
                final_code=current_code,
                final_report=rep,
                history=history,
            )

        user_prompt = (
            f"Frozen SpecIR:\n```yaml\n{spec_yaml}\n```\n\n"
            f"Current buggy backend code:\n```python\n{current_code}\n```\n\n"
            f"{feedback}\n\n"
            "Fix ALL issues and output the complete repaired Python module."
        )
        raw_reply = llm.complete(_REPAIR_SYSTEM_PROMPT, user_prompt)
        current_code = extract_python_block(raw_reply)

    raise AssertionError("Unreachable")
