"""LLM Dual-Formalization Compiler: Markdown PRD -> (Spec A, Spec B) -> Z3 Ambiguity Questions."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx
import yaml

from specgate.expr import parse_expr
from specgate.ir import SpecIR
from specgate.scenarios import ConcreteScenario, generate_scenarios
from specgate.verifier import DiffReport, VerificationReport, diff_specs, verify_spec

_SPEC_SCHEMA_GUIDE = """\
Output ONLY valid YAML matching this exact SpecIR schema (no prose outside YAML):

name: <snake_case_name>
actors: [ACTOR_1, ACTOR_2]
state:
  <field_name>:
    type: int | bool | enum
    values: [ENUM_A, ENUM_B]   # required only when type == enum
    min: 0                     # optional for int
    max: 10000                 # optional for int
    initial: <value>           # optional initial value
invariants:
  - "<boolean expression over state fields>"
actions:
  - name: <PascalCaseAction>
    actors: [ACTOR_1]
    inputs:
      <input_name>: { type: int | bool | enum, min: ..., max: ..., values: [...] }
    precondition:
      - "<boolean expression over state fields and input.<input_name>>"
    effects:
      <state_field>: "<expression computing next value>"
    errors:
      - { code: ERROR_CODE, when: "<boolean expression>", http: 400 }
    api:
      method: POST
      path: "/api/..."
      idempotency_key: false
views:
  - name: <PascalCaseView>
    route: "/..."
    bindings:
      <ui_anchor>: "<expression over state>"
    controls:
      - name: <snake_case_control>
        action: <ActionName>
        visible_when: "<boolean expression over actor and state>"
        disabled_when: "<optional boolean expression>"
        lock_on_submit: true
        on_error:
          ERROR_CODE: "<ui_behavior>"

Expression syntax rules:
- Operators: => (implies), ||, &&, !, ==, !=, <, <=, >, >=, +, -, *, in [...], not in [...], if <c> then <a> else <b>
- Literals: true, false, integers, enum constant identifiers (unquoted, e.g. PAID)
- Inputs MUST be prefixed with `input.` (e.g. `input.amount`)
- Caller role variable is `actor`
- Use ONLY `int`, `bool`, and `enum` types (model string presence as bool e.g. `has_bank_details`).
"""

_LITERAL_SYSTEM_PROMPT = (
    "You are Persona A (Strict Literal PRD Formalizer). "
    "Translate the PRD into SpecIR YAML strictly as written. "
    "Do NOT invent extra guards, bounds, or UI checks that the PRD forgot to state.\n\n"
    + _SPEC_SCHEMA_GUIDE
)

_DEFENSIVE_SYSTEM_PROMPT = (
    "You are Persona B (Defensive Principal Architect Formalizer). "
    "Translate the EXACT SAME PRD into SpecIR YAML using identical state field names and action names "
    "where possible, but enforce defensive production invariants, bounds, expiry checks, "
    "and frontend-backend guard/error consistency whenever the PRD is ambiguous or silent.\n\n"
    + _SPEC_SCHEMA_GUIDE
)


class LLMBackend(Protocol):
    def complete(self, system_prompt: str, user_prompt: str) -> str: ...


class OpenAICompatibleClient:
    """Zero-SDK OpenAI-compatible chat completion client (OpenAI, DeepSeek, OpenRouter, Ollama, etc.)."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
    ):
        self.api_key = (
            api_key
            or os.getenv("SPECGATE_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("DEEPSEEK_API_KEY")
            or ""
        )
        self.base_url = (
            base_url
            or os.getenv("SPECGATE_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or (
                "https://api.deepseek.com/v1"
                if os.getenv("DEEPSEEK_API_KEY") and not os.getenv("OPENAI_API_KEY")
                else "https://api.openai.com/v1"
            )
        ).rstrip("/")
        self.model = (
            model
            or os.getenv("SPECGATE_MODEL")
            or ("deepseek-chat" if "deepseek" in self.base_url else "gpt-4o-mini")
        )
        self.timeout = timeout

    def is_configured(self) -> bool:
        return bool(self.api_key) or "localhost" in self.base_url or "127.0.0.1" in self.base_url

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        if not self.is_configured():
            raise RuntimeError(
                "No LLM API key configured. Set SPECGATE_API_KEY (or OPENAI_API_KEY / DEEPSEEK_API_KEY) "
                "or point SPECGATE_BASE_URL to a local OpenAI-compatible server."
            )
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return str(data["choices"][0]["message"]["content"])


def extract_yaml_block(text: str) -> str:
    """Extract YAML payload from optional markdown fenced code block."""
    match = re.search(r"```(?:ya?ml)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text.strip()


def _validate_spec_expressions(spec: SpecIR) -> None:
    """Ensure every expression in SpecIR parses cleanly and references valid actions/fields."""
    enums = spec.enum_constants()
    for inv in spec.invariants:
        parse_expr(inv, enums)
    for act in spec.actions:
        for pre in act.precondition:
            parse_expr(pre, enums)
        for fname, expr_str in act.effects.items():
            if fname not in spec.state:
                raise ValueError(f"Action `{act.name}` writes unknown state field `{fname}`")
            parse_expr(expr_str, enums)
        for err in act.errors:
            parse_expr(err.when, enums)
    for view in spec.views:
        for expr_str in view.bindings.values():
            parse_expr(expr_str, enums)
        for ctrl in view.controls:
            spec.get_action(ctrl.action)
            parse_expr(ctrl.visible_when, enums)
            if ctrl.disabled_when:
                parse_expr(ctrl.disabled_when, enums)


@dataclass
class CompileAttempt:
    spec: SpecIR
    raw_yaml: str
    attempts: int
    repair_errors: list[str] = field(default_factory=list)


def compile_single_spec(
    prd_text: str,
    llm: LLMBackend,
    persona: str = "literal",
    reference_spec_yaml: str | None = None,
    max_retries: int = 3,
) -> CompileAttempt:
    """Compile a Markdown PRD into a validated SpecIR with automatic syntax/schema repair."""
    system_prompt = _LITERAL_SYSTEM_PROMPT if persona == "literal" else _DEFENSIVE_SYSTEM_PROMPT
    user_prompt = f"Formalize this PRD into SpecIR YAML:\n\n{prd_text}"
    if reference_spec_yaml:
        user_prompt += (
            "\n\nReuse the same `actors`, `state` field names, and `actions` names as this "
            "skeleton so Z3 can formally diff them:\n```yaml\n"
            f"{reference_spec_yaml}\n```"
        )

    repair_errors: list[str] = []
    last_yaml = ""

    for attempt in range(1, max_retries + 1):
        prompt = user_prompt
        if repair_errors:
            prompt += (
                "\n\nYour previous YAML failed validation with this exact error:\n"
                f"{repair_errors[-1]}\n\nPrevious YAML:\n```yaml\n{last_yaml}\n```\n"
                "Fix the error and output ONLY valid YAML."
            )
        raw_out = llm.complete(system_prompt, prompt)
        last_yaml = extract_yaml_block(raw_out)
        try:
            parsed = yaml.safe_load(last_yaml)
            spec = SpecIR.model_validate(parsed)
            _validate_spec_expressions(spec)
            # Smoke-check Z3 compilation too (catches unknown variables in expressions)
            verify_spec(spec)
            return CompileAttempt(
                spec=spec,
                raw_yaml=last_yaml,
                attempts=attempt,
                repair_errors=repair_errors,
            )
        except Exception as exc:  # noqa: BLE001
            repair_errors.append(f"{type(exc).__name__}: {exc}")

    raise RuntimeError(
        f"Failed to compile valid SpecIR ({persona}) after {max_retries} attempts: {repair_errors[-1]}"
    )


@dataclass
class AmbiguityQuestion:
    qid: str
    source: str  # "Z3_DUAL_DIFF" | "STAGE0_PRD_BUG"
    target: str
    prompt: str
    scenario: dict[str, Any] | None
    option_a: str
    option_b: str


@dataclass
class CompilationResult:
    prd_source: str
    attempt_a: CompileAttempt
    attempt_b: CompileAttempt
    report_a: VerificationReport
    report_b: VerificationReport
    diff_report: DiffReport
    questions: list[AmbiguityQuestion]
    scenarios: list[ConcreteScenario]

    def render_markdown(self) -> str:
        spec_a_line = (
            f"- **Spec A (Literal)**: `{self.attempt_a.spec.name}` "
            f"(attempts={self.attempt_a.attempts}, Stage 0={'PASS' if self.report_a.passed else 'FAIL'}, "
            f"findings={len(self.report_a.findings)})"
        )
        spec_b_line = (
            f"- **Spec B (Defensive)**: `{self.attempt_b.spec.name}` "
            f"(attempts={self.attempt_b.attempts}, Stage 0={'PASS' if self.report_b.passed else 'FAIL'}, "
            f"findings={len(self.report_b.findings)})"
        )
        diff_status = (
            "EQUIVALENT (UNSAT)"
            if self.diff_report.equivalent
            else f"DIVERGENT ({len(self.diff_report.diffs)} counterexamples)"
        )
        lines = [
            f"# SpecGate Compilation & Ambiguity Report: `{self.prd_source}`",
            "",
            "## 1. Dual-Formalization Summary",
            spec_a_line,
            spec_b_line,
            f"- **Z3 Equivalence (`Spec A == Spec B`)**: {diff_status}",
            "",
            f"## 2. PM / Engineering Sign-Off Questions ({len(self.questions)})",
            "",
        ]
        if not self.questions:
            lines.append("No ambiguities or Stage 0 errors detected. Ready to freeze Spec IR.")
        for q in self.questions:
            lines.append(f"### {q.qid} [{q.source}] `{q.target}`")
            lines.append(f"- **Question**: {q.prompt}")
            if q.scenario:
                lines.append(f"- **Concrete Z3 Scenario**: `{q.scenario}`")
            lines.append(f"- **Option A**: {q.option_a}")
            lines.append(f"- **Option B**: {q.option_b}")
            lines.append("")

        lines.append(f"## 3. Auto-Generated Sign-Off Stories ({len(self.scenarios)} total, showing up to 8)")
        for sc in self.scenarios[:8]:
            lines.append(f"- **[{sc.kind}]** `{sc.target}`: {sc.description} → `{sc.expected_outcome}`")
        return "\n".join(lines)


def build_ambiguity_questions(
    report_a: VerificationReport, diff_report: DiffReport
) -> list[AmbiguityQuestion]:
    """Convert Z3 counterexamples and Stage 0 PRD bugs into concrete multiple-choice questions."""
    questions: list[AmbiguityQuestion] = []
    idx = 1

    for d in diff_report.diffs:
        if d.category == "ACTION_GUARD":
            prompt = (
                f"In scenario `{d.counterexample}`, should `{d.target}` be ALLOWED or REJECTED?"
            )
            opt_a = f"Literal PRD behavior: {d.spec_a_outcome}"
            opt_b = f"Defensive behavior: {d.spec_b_outcome}"
        elif d.category == "ACTION_EFFECT":
            prompt = (
                f"When `{d.target}` succeeds in scenario `{d.counterexample}`, "
                "which post-state transition is intended?"
            )
            opt_a = f"Transition to {d.spec_a_outcome}"
            opt_b = f"Transition to {d.spec_b_outcome}"
        else:
            prompt = (
                f"In UI state `{d.counterexample}`, should control `{d.target}` be visible?"
            )
            opt_a = f"Literal PRD UI: {d.spec_a_outcome}"
            opt_b = f"Guarded UI: {d.spec_b_outcome}"

        questions.append(
            AmbiguityQuestion(
                qid=f"Q{idx}",
                source="Z3_DUAL_DIFF",
                target=d.target,
                prompt=prompt,
                scenario=d.counterexample,
                option_a=opt_a,
                option_b=opt_b,
            )
        )
        idx += 1

    for f in report_a.findings:
        if f.severity != "ERROR":
            continue
        questions.append(
            AmbiguityQuestion(
                qid=f"Q{idx}",
                source="STAGE0_PRD_BUG",
                target=f.target,
                prompt=f"Literal PRD violates safety property ({f.category}): {f.message}",
                scenario=f.counterexample,
                option_a="Keep literal PRD (accept invariant violation / UI mismatch)",
                option_b="Add missing precondition / UI guard / invariant fix (Recommended)",
            )
        )
        idx += 1

    return questions


def compile_prd_file(
    prd_path: str | Path,
    llm_a: LLMBackend,
    llm_b: LLMBackend | None = None,
    max_retries: int = 3,
    out_dir: str | Path | None = None,
) -> CompilationResult:
    """Run full Dual-Formalization PRD compilation + Z3 verification + PM question synthesis."""
    path = Path(prd_path)
    prd_text = path.read_text(encoding="utf-8")
    backend_b = llm_b or llm_a

    attempt_a = compile_single_spec(prd_text, llm_a, persona="literal", max_retries=max_retries)
    attempt_b = compile_single_spec(
        prd_text,
        backend_b,
        persona="defensive",
        reference_spec_yaml=attempt_a.raw_yaml,
        max_retries=max_retries,
    )

    report_a = verify_spec(attempt_a.spec)
    report_b = verify_spec(attempt_b.spec)
    diff_report = diff_specs(attempt_a.spec, attempt_b.spec)
    questions = build_ambiguity_questions(report_a, diff_report)
    chosen_spec = attempt_b.spec if report_b.passed else attempt_a.spec
    scenarios = generate_scenarios(chosen_spec)

    result = CompilationResult(
        prd_source=str(path),
        attempt_a=attempt_a,
        attempt_b=attempt_b,
        report_a=report_a,
        report_b=report_b,
        diff_report=diff_report,
        questions=questions,
        scenarios=scenarios,
    )

    if out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        stem = path.stem
        (out / f"{stem}_spec_a.yaml").write_text(attempt_a.raw_yaml, encoding="utf-8")
        (out / f"{stem}_spec_b.yaml").write_text(attempt_b.raw_yaml, encoding="utf-8")
        (out / f"{stem}_report.md").write_text(result.render_markdown(), encoding="utf-8")

    return result
