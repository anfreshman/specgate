"""Brownfield / Iterative Evolution Engine: DeltaSpec merger & Z3 cross-version upgrade verifier."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
import z3
from pydantic import BaseModel, Field

from specgate.ir import ActionSpec, ControlSpec, ErrorSpec, FieldSpec, SpecIR, ViewSpec
from specgate.verifier import (
    RaceCondition,
    VerificationReport,
    _Z3Context,
    diff_specs,
    verify_spec,
)


class ActionPatch(BaseModel):
    add_actors: list[str] = Field(default_factory=list)
    add_inputs: dict[str, FieldSpec] = Field(default_factory=dict)
    add_preconditions: list[str] = Field(default_factory=list)
    replace_preconditions: list[str] | None = None
    set_effects: dict[str, str] = Field(default_factory=dict)
    add_errors: list[ErrorSpec] = Field(default_factory=list)


class ControlPatch(BaseModel):
    visible_when: str | None = None
    disabled_when: str | None = None
    lock_on_submit: bool | None = None
    add_on_error: dict[str, str] = Field(default_factory=dict)


class ViewPatch(BaseModel):
    add_bindings: dict[str, str] = Field(default_factory=dict)
    add_controls: list[ControlSpec] = Field(default_factory=list)
    patch_controls: dict[str, ControlPatch] = Field(default_factory=dict)


class DeltaSpec(BaseModel):
    """Incremental PRD patch applied on top of an existing baseline `SpecIR`."""

    name: str
    base_spec: str | None = None
    source_prd: str | None = None
    add_actors: list[str] = Field(default_factory=list)
    extend_enums: dict[str, list[str]] = Field(default_factory=dict)
    add_state: dict[str, FieldSpec] = Field(default_factory=dict)
    add_invariants: list[str] = Field(default_factory=list)
    add_actions: list[ActionSpec] = Field(default_factory=list)
    patch_actions: dict[str, ActionPatch] = Field(default_factory=dict)
    add_views: list[ViewSpec] = Field(default_factory=list)
    patch_views: dict[str, ViewPatch] = Field(default_factory=dict)

    @classmethod
    def from_yaml(cls, path: str | Path) -> DeltaSpec:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(raw)


def merge_spec(base: SpecIR, delta: DeltaSpec) -> SpecIR:
    """Deterministically merge an incremental `DeltaSpec` onto a baseline `SpecIR`,
    preserving all legacy invariants, state fields, actions, and views unless explicitly patched."""
    merged_actors = list(base.actors)
    for a in delta.add_actors:
        if a not in merged_actors:
            merged_actors.append(a)

    merged_state: dict[str, FieldSpec] = {
        k: v.model_copy(deep=True) for k, v in base.state.items()
    }
    for fname, extra_vals in delta.extend_enums.items():
        if fname not in merged_state:
            raise KeyError(f"Cannot extend enum on unknown state field `{fname}`")
        fspec = merged_state[fname]
        if fspec.type != "enum" or fspec.values is None:
            raise ValueError(f"State field `{fname}` is not an enum")
        new_vals = list(fspec.values)
        for v in extra_vals:
            if v not in new_vals:
                new_vals.append(v)
        merged_state[fname] = fspec.model_copy(update={"values": new_vals})

    for fname, fspec in delta.add_state.items():
        if fname in merged_state:
            raise ValueError(f"State field `{fname}` already exists in base spec")
        merged_state[fname] = fspec.model_copy(deep=True)

    merged_invariants = list(base.invariants)
    for inv in delta.add_invariants:
        if inv not in merged_invariants:
            merged_invariants.append(inv)

    merged_actions: list[ActionSpec] = []
    for act in base.actions:
        cloned = act.model_copy(deep=True)
        if cloned.name in delta.patch_actions:
            p = delta.patch_actions[cloned.name]
            for a in p.add_actors:
                if a not in cloned.actors:
                    cloned.actors.append(a)
            for ik, iv in p.add_inputs.items():
                cloned.inputs[ik] = iv.model_copy(deep=True)
            if p.replace_preconditions is not None:
                cloned.precondition = list(p.replace_preconditions)
            else:
                cloned.precondition.extend(p.add_preconditions)
            cloned.effects.update(p.set_effects)
            existing_codes = {e.code for e in cloned.errors}
            for err in p.add_errors:
                if err.code not in existing_codes:
                    cloned.errors.append(err.model_copy(deep=True))
        merged_actions.append(cloned)

    existing_act_names = {a.name for a in merged_actions}
    for new_act in delta.add_actions:
        if new_act.name in existing_act_names:
            raise ValueError(f"Action `{new_act.name}` already exists; use `patch_actions` instead")
        merged_actions.append(new_act.model_copy(deep=True))

    merged_views: list[ViewSpec] = []
    for view in base.views:
        vcloned = view.model_copy(deep=True)
        if vcloned.name in delta.patch_views:
            vp = delta.patch_views[vcloned.name]
            vcloned.bindings.update(vp.add_bindings)
            for ctrl in vcloned.controls:
                if ctrl.name in vp.patch_controls:
                    cp = vp.patch_controls[ctrl.name]
                    if cp.visible_when is not None:
                        ctrl.visible_when = cp.visible_when
                    if cp.disabled_when is not None:
                        ctrl.disabled_when = cp.disabled_when
                    if cp.lock_on_submit is not None:
                        ctrl.lock_on_submit = cp.lock_on_submit
                    ctrl.on_error.update(cp.add_on_error)
            existing_ctrls = {c.name for c in vcloned.controls}
            for new_c in vp.add_controls:
                if new_c.name in existing_ctrls:
                    raise ValueError(f"Control `{new_c.name}` already exists in view `{vcloned.name}`")
                vcloned.controls.append(new_c.model_copy(deep=True))
        merged_views.append(vcloned)

    existing_view_names = {v.name for v in merged_views}
    for new_v in delta.add_views:
        if new_v.name in existing_view_names:
            raise ValueError(f"View `{new_v.name}` already exists; use `patch_views` instead")
        merged_views.append(new_v.model_copy(deep=True))

    return SpecIR(
        name=delta.name,
        source_prd=delta.source_prd or base.source_prd,
        actors=merged_actors,
        state=merged_state,
        invariants=merged_invariants,
        actions=merged_actions,
        views=merged_views,
    )


@dataclass
class UpgradeFinding:
    severity: str  # "ERROR" | "WARNING" | "INFO"
    category: str  # "LEGACY_INVARIANT_BROKEN" | "UNEXPECTED_BREAKING_CHANGE" | "INTENTIONAL_CHANGE" | "LEGACY_UI_NEW_ENUM_DRIFT" | "NEW_CONCURRENCY_RACE" | "STAGE0_ERROR"
    target: str
    message: str
    counterexample: dict[str, Any] | None = None


@dataclass
class UpgradeReport:
    base_name: str
    next_name: str
    safe: bool
    stage0_next: VerificationReport
    findings: list[UpgradeFinding] = field(default_factory=list)
    new_races: list[RaceCondition] = field(default_factory=list)

    def render_markdown(self) -> str:
        status = "UPGRADE SAFE" if self.safe else "UPGRADE BLOCKED"
        stage0_line = (
            f"- **Next Spec Stage 0**: `{'PASS' if self.stage0_next.passed else 'FAIL'}` "
            f"({self.stage0_next.checks_run} Z3 checks, {len(self.stage0_next.findings)} findings)"
        )
        err_cnt = sum(1 for f in self.findings if f.severity == "ERROR")
        warn_cnt = sum(1 for f in self.findings if f.severity == "WARNING")
        findings_line = f"- **Upgrade Findings**: {len(self.findings)} (Errors={err_cnt}, Warnings={warn_cnt})"
        lines = [
            f"# SpecGate Cross-Version Upgrade Report: `{self.base_name}` -> `{self.next_name}`",
            "",
            f"- **Verdict**: **{status}**",
            stage0_line,
            findings_line,
            f"- **Newly Introduced Concurrency Race Pairs**: {len(self.new_races)}",
            "",
        ]
        if self.findings:
            lines.append("## Findings")
            for idx, f in enumerate(self.findings, 1):
                lines.append(f"{idx}. **[{f.severity}] ({f.category}) `{f.target}`**: {f.message}")
                if f.counterexample:
                    lines.append(f"   - Z3 Counterexample: `{f.counterexample}`")
            lines.append("")
        if self.new_races:
            lines.append("## Newly Introduced Concurrency Races (Require Lock / CAS / Idempotency)")
            for idx, r in enumerate(self.new_races, 1):
                lines.append(
                    f"{idx}. `[{r.kind}]` `{r.action_a}` ({r.actor_a}) <-> `{r.action_b}` ({r.actor_b}) "
                    f"at `{r.conflict_state}`"
                )
        return "\n".join(lines)


def _check_legacy_ui_on_new_enums(base: SpecIR, next_spec: SpecIR) -> list[UpgradeFinding]:
    """Check whether any newly added enum values cause legacy UI controls to become clickable
    while the backend rejects every possible input."""
    findings: list[UpgradeFinding] = []
    added_enum_vals: dict[str, list[str]] = {}
    for fname, fspec in next_spec.state.items():
        if fname in base.state and fspec.type == "enum" and fspec.values:
            old_vals = set(base.state[fname].values or [])
            extra = [v for v in fspec.values if v not in old_vals]
            if extra:
                added_enum_vals[fname] = extra
    if not added_enum_vals:
        return findings

    ctx = _Z3Context(next_spec)
    base_env = {"actor": ctx.actor_var, **ctx.state_vars}
    invs = ctx.invariants_z3(base_env)
    new_enum_cond = z3.Or(
        *[
            ctx.state_vars[fname] == ctx.enum_map[val]
            for fname, vals in added_enum_vals.items()
            for val in vals
        ]
    )

    legacy_views = {v.name: {c.name for c in v.controls} for v in base.views}
    for view in next_spec.views:
        if view.name not in legacy_views:
            continue
        for ctrl in view.controls:
            if ctrl.name not in legacy_views[view.name]:
                continue
            action = next_spec.get_action(ctrl.action)
            env, in_vars, in_dom, _ = ctx.make_action_env(action)
            vis_z3 = ctx.compile(ctrl.visible_when, base_env)
            dis_z3 = (
                ctx.compile(ctrl.disabled_when, base_env)
                if ctrl.disabled_when
                else z3.BoolVal(False)
            )
            allowed_z3 = ctx.action_allowed_z3(action, env)
            no_input_works = (
                z3.ForAll(in_vars, z3.Implies(z3.And(*in_dom), z3.Not(allowed_z3)))
                if in_vars
                else z3.Not(allowed_z3)
            )
            s = z3.Solver()
            s.add(
                *ctx.state_domain,
                ctx.actor_domain,
                *invs,
                new_enum_cond,
                vis_z3,
                z3.Not(dis_z3),
                no_input_works,
            )
            if s.check() == z3.sat:
                findings.append(
                    UpgradeFinding(
                        severity="ERROR",
                        category="LEGACY_UI_NEW_ENUM_DRIFT",
                        target=f"{view.name}.{ctrl.name}",
                        message=(
                            "Legacy UI control stays visible & enabled on newly introduced enum "
                            "state where backend rejects all inputs."
                        ),
                        counterexample=ctx.decode_model(s.model(), base_env),
                    )
                )
    return findings


def check_upgrade(
    base: SpecIR,
    next_spec: SpecIR,
    delta: DeltaSpec | None = None,
) -> UpgradeReport:
    """Run formal Z3 cross-version regression & safety verification for a Brownfield upgrade."""
    stage0_base = verify_spec(base)
    stage0_next = verify_spec(next_spec)
    findings: list[UpgradeFinding] = []

    legacy_invs = set(base.invariants)
    intentional_actions = set(delta.patch_actions.keys()) if delta else set()
    intentional_views = set(delta.patch_views.keys()) if delta else set()

    # 1. Surface Stage 0 findings on next_spec, highlighting broken legacy invariants!
    for f in stage0_next.findings:
        if f.severity != "ERROR":
            continue
        is_legacy_inv = f.category == "INVARIANT_VIOLATION" and any(
            inv in f.message for inv in legacy_invs
        )
        cat = "LEGACY_INVARIANT_BROKEN" if is_legacy_inv else "STAGE0_ERROR"
        findings.append(
            UpgradeFinding(
                severity="ERROR",
                category=cat,
                target=f.target,
                message=f.message,
                counterexample=f.counterexample,
            )
        )

    # 2. Cross-version behavioral diff on legacy actions & views (detect unexpected breaking changes)
    diff_rep = diff_specs(base, next_spec)
    for d in diff_rep.diffs:
        if d.category in ("ACTION_GUARD", "ACTION_EFFECT"):
            is_intentional = d.target in intentional_actions
            findings.append(
                UpgradeFinding(
                    severity="INFO" if is_intentional else "ERROR",
                    category="INTENTIONAL_CHANGE" if is_intentional else "UNEXPECTED_BREAKING_CHANGE",
                    target=d.target,
                    message=(
                        f"Legacy action `{d.target}` changed behavior ({d.category}): "
                        f"base={d.spec_a_outcome} -> next={d.spec_b_outcome}"
                    ),
                    counterexample=d.counterexample,
                )
            )
        elif d.category == "VIEW_VISIBILITY":
            view_name = d.target.split(".")[0]
            is_intentional = view_name in intentional_views
            findings.append(
                UpgradeFinding(
                    severity="INFO" if is_intentional else "WARNING",
                    category="INTENTIONAL_CHANGE" if is_intentional else "UNEXPECTED_BREAKING_CHANGE",
                    target=d.target,
                    message=(
                        f"Legacy UI control `{d.target}` visibility changed: "
                        f"base={d.spec_a_outcome} -> next={d.spec_b_outcome}"
                    ),
                    counterexample=d.counterexample,
                )
            )

    # 3. Check legacy UI controls against newly introduced enum values
    findings.extend(_check_legacy_ui_on_new_enums(base, next_spec))

    # 4. Identify newly introduced concurrency race pairs (especially legacy <-> new actions!)
    base_race_keys = {(r.action_a, r.action_b, r.kind) for r in stage0_base.race_conditions}
    new_races = [
        r
        for r in stage0_next.race_conditions
        if (r.action_a, r.action_b, r.kind) not in base_race_keys
    ]

    has_errors = any(f.severity == "ERROR" for f in findings)
    return UpgradeReport(
        base_name=base.name,
        next_name=next_spec.name,
        safe=not has_errors,
        stage0_next=stage0_next,
        findings=findings,
        new_races=new_races,
    )
