"""Stage 0 Z3 Formal Verifier & Dual-Formalization Equivalence Differ."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import z3

from specgate.expr import parse_expr, to_z3
from specgate.ir import ActionSpec, FieldSpec, SpecIR


@dataclass
class Finding:
    severity: str  # "ERROR" | "WARNING"
    category: str
    target: str
    message: str
    counterexample: dict[str, Any] | None = None


@dataclass
class RaceCondition:
    action_a: str
    action_b: str
    kind: str  # "TOCTOU_INVALIDATION" | "NON_COMMUTATIVE"
    conflict_state: dict[str, Any]
    actor_a: str
    inputs_a: dict[str, Any]
    actor_b: str
    inputs_b: dict[str, Any]


@dataclass
class VerificationReport:
    spec_name: str
    passed: bool
    checks_run: int
    findings: list[Finding] = field(default_factory=list)
    race_conditions: list[RaceCondition] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        status = "PASS" if self.passed else "FAIL"
        header = (
            f"[SpecGate Stage 0] {self.spec_name}: {status} "
            f"({self.checks_run} Z3 checks, {len(self.findings)} findings, "
            f"{len(self.race_conditions)} concurrency race pairs)"
        )
        lines = [header]
        for idx, f in enumerate(self.findings, 1):
            lines.append(f"  {idx}. [{f.severity}] ({f.category}) {f.target}: {f.message}")
            if f.counterexample:
                lines.append(f"     Z3 Counterexample: {f.counterexample}")
        for idx, r in enumerate(self.race_conditions, 1):
            lines.append(
                f"  R{idx}. [RACE:{r.kind}] {r.action_a} ({r.actor_a}) <-> {r.action_b} ({r.actor_b}) "
                f"at state={r.conflict_state}"
            )
        return lines


@dataclass
class DiffItem:
    category: str  # "ACTION_GUARD" | "ACTION_EFFECT" | "VIEW_VISIBILITY"
    target: str
    message: str
    counterexample: dict[str, Any]
    spec_a_outcome: Any
    spec_b_outcome: Any


@dataclass
class DiffReport:
    spec_a_name: str
    spec_b_name: str
    equivalent: bool
    diffs: list[DiffItem] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        status = "EQUIVALENT (UNSAT)" if self.equivalent else f"DIVERGENT ({len(self.diffs)} counterexamples)"
        lines = [f"[SpecGate Dual-Spec Z3 Diff] {self.spec_a_name} vs {self.spec_b_name}: {status}"]
        for idx, d in enumerate(self.diffs, 1):
            lines.append(f"  {idx}. [{d.category}] {d.target}: {d.message}")
            lines.append(f"     Scenario: {d.counterexample}")
            lines.append(f"     Spec A -> {d.spec_a_outcome} | Spec B -> {d.spec_b_outcome}")
        return lines


class _Z3Context:
    """Symbolic Z3 variable environment and domain constraints for a SpecIR."""

    def __init__(self, spec: SpecIR, enum_map: dict[str, int] | None = None):
        self.spec = spec
        self.enum_consts = spec.enum_constants()
        if enum_map is not None:
            self.enum_map = enum_map
        else:
            self.enum_map = {name: idx for idx, name in enumerate(sorted(self.enum_consts))}
        self.inv_enum_map = {idx: name for name, idx in self.enum_map.items()}

        self.state_vars: dict[str, z3.ExprRef] = {}
        self.state_domain: list[z3.BoolRef] = []
        self.enum_fields: set[str] = {"actor"}

        self.actor_var = z3.Int("actor")
        self.actor_domain = z3.Or(*[self.actor_var == self.enum_map[a] for a in spec.actors])

        for fname, fspec in spec.state.items():
            var, dom = self._make_var(fname, fspec)
            self.state_vars[fname] = var
            self.state_domain.extend(dom)
            if fspec.type == "enum":
                self.enum_fields.add(fname)

    def _make_var(self, name: str, fspec: FieldSpec) -> tuple[z3.ExprRef, list[z3.BoolRef]]:
        dom: list[z3.BoolRef] = []
        if fspec.type == "bool":
            return z3.Bool(name), dom
        var = z3.Int(name)
        if fspec.type == "enum" and fspec.values:
            dom.append(z3.Or(*[var == self.enum_map[v] for v in fspec.values]))
        elif fspec.type == "int":
            if fspec.min is not None:
                dom.append(var >= fspec.min)
            if fspec.max is not None:
                dom.append(var <= fspec.max)
        return var, dom

    def make_action_env(
        self, action: ActionSpec
    ) -> tuple[dict[str, z3.ExprRef], list[z3.ExprRef], list[z3.BoolRef], set[str]]:
        env: dict[str, z3.ExprRef] = {"actor": self.actor_var, **self.state_vars}
        in_vars: list[z3.ExprRef] = []
        in_dom: list[z3.BoolRef] = []
        in_enums: set[str] = set()
        for iname, fspec in action.inputs.items():
            full = f"input.{iname}"
            var, dom = self._make_var(full, fspec)
            env[full] = var
            in_vars.append(var)
            in_dom.extend(dom)
            if fspec.type == "enum":
                in_enums.add(full)
        return env, in_vars, in_dom, in_enums

    def compile(self, expr_str: str, env: dict[str, z3.ExprRef]) -> Any:
        ast = parse_expr(expr_str, enum_constants=self.enum_consts)
        return to_z3(ast, env, self.enum_map)

    def invariants_z3(self, env: dict[str, z3.ExprRef]) -> list[z3.BoolRef]:
        return [self.compile(inv, env) for inv in self.spec.invariants]

    def action_allowed_z3(self, action: ActionSpec, env: dict[str, z3.ExprRef]) -> z3.BoolRef:
        actor_ok = z3.Or(*[env["actor"] == self.enum_map[a] for a in action.actors])
        preconds = [self.compile(p, env) for p in action.precondition]
        return z3.And(actor_ok, *preconds)

    def next_state_env(
        self, action: ActionSpec, env: dict[str, z3.ExprRef]
    ) -> dict[str, z3.ExprRef]:
        next_env = dict(env)
        for field_name, expr_str in action.effects.items():
            if field_name not in self.spec.state:
                raise KeyError(f"Action {action.name} writes unknown state field {field_name!r}")
            next_env[field_name] = self.compile(expr_str, env)
        return next_env

    def decode_model(
        self,
        model: z3.ModelRef,
        env: dict[str, z3.ExprRef],
        extra_enum_fields: set[str] | None = None,
    ) -> dict[str, Any]:
        enum_fields = self.enum_fields | (extra_enum_fields or set())
        out: dict[str, Any] = {}
        for name, var in env.items():
            val = model.evaluate(var, model_completion=True)
            if z3.is_bool(val):
                out[name] = z3.is_true(val)
            elif z3.is_int_value(val):
                ival = val.as_long()
                if name in enum_fields and ival in self.inv_enum_map:
                    out[name] = self.inv_enum_map[ival]
                else:
                    out[name] = ival
            else:
                out[name] = str(val)
        return out


def verify_spec(spec: SpecIR) -> VerificationReport:
    """Run all Stage 0 Z3 checks on a SpecIR."""
    ctx = _Z3Context(spec)
    findings: list[Finding] = []
    checks = 0

    base_env = {"actor": ctx.actor_var, **ctx.state_vars}
    invs = ctx.invariants_z3(base_env)

    # 1. Check invariants are satisfiable (non-contradictory)
    checks += 1
    s = z3.Solver()
    s.add(*ctx.state_domain, ctx.actor_domain, *invs)
    if s.check() != z3.sat:
        findings.append(
            Finding(
                severity="ERROR",
                category="CONTRADICTORY_INVARIANTS",
                target=spec.name,
                message="Global invariants are mutually contradictory (UNSAT); no valid state exists.",
            )
        )
        return VerificationReport(spec.name, passed=False, checks_run=checks, findings=findings)

    # 2. Check initial state satisfies all invariants (when all fields have initial values)
    if all(f.initial is not None for f in spec.state.values()):
        checks += 1
        init_env: dict[str, z3.ExprRef] = {"actor": ctx.actor_var}
        for fname, fspec in spec.state.items():
            if fspec.type == "bool":
                init_env[fname] = z3.BoolVal(bool(fspec.initial))
            elif fspec.type == "enum":
                init_env[fname] = z3.IntVal(ctx.enum_map[str(fspec.initial)])
            else:
                init_env[fname] = z3.IntVal(int(fspec.initial))  # type: ignore[arg-type]
        for inv_str in spec.invariants:
            s_init = z3.Solver()
            s_init.add(ctx.actor_domain, z3.Not(ctx.compile(inv_str, init_env)))
            if s_init.check() == z3.sat:
                findings.append(
                    Finding(
                        severity="ERROR",
                        category="INITIAL_INVARIANT_VIOLATION",
                        target=spec.name,
                        message=f"Initial state violates invariant: {inv_str}",
                        counterexample={k: f.initial for k, f in spec.state.items()},
                    )
                )

    # 3. Per-action verification: reachability, invariant preservation, error completeness
    reachable_errors_by_action: dict[str, set[str]] = {}
    for action in spec.actions:
        env, in_vars, in_dom, in_enums = ctx.make_action_env(action)
        allowed = ctx.action_allowed_z3(action, env)
        reachable_errors: set[str] = set()

        # 3a. Action reachability (vacuity check)
        checks += 1
        s_reach = z3.Solver()
        s_reach.add(*ctx.state_domain, ctx.actor_domain, *in_dom, *invs, allowed)
        if s_reach.check() != z3.sat:
            findings.append(
                Finding(
                    severity="ERROR",
                    category="DEAD_ACTION",
                    target=action.name,
                    message="Action preconditions are unsatisfiable in all valid states (dead action).",
                )
            )
            reachable_errors_by_action[action.name] = reachable_errors
            continue

        # 3b. Inductive invariant preservation proof
        next_env = ctx.next_state_env(action, env)
        # Also verify domain bounds (min/max) remain respected after effects
        post_checks: list[tuple[str, z3.BoolRef]] = [
            (inv_str, ctx.compile(inv_str, next_env)) for inv_str in spec.invariants
        ]
        for fname, fspec in spec.state.items():
            if fname in action.effects and fspec.type == "int":
                if fspec.min is not None:
                    post_checks.append((f"{fname} >= {fspec.min}", next_env[fname] >= fspec.min))
                if fspec.max is not None:
                    post_checks.append((f"{fname} <= {fspec.max}", next_env[fname] <= fspec.max))

        for prop_desc, prop_z3 in post_checks:
            checks += 1
            s_inv = z3.Solver()
            s_inv.add(*ctx.state_domain, ctx.actor_domain, *in_dom, *invs, allowed, z3.Not(prop_z3))
            if s_inv.check() == z3.sat:
                m = s_inv.model()
                before = ctx.decode_model(m, env, in_enums)
                after = {
                    k: ctx.decode_model(m, {k: next_env[k]}, in_enums)[k]
                    for k in action.effects
                }
                findings.append(
                    Finding(
                        severity="ERROR",
                        category="INVARIANT_VIOLATION",
                        target=action.name,
                        message=f"Action can violate invariant `{prop_desc}`.",
                        counterexample={"before": before, "after_effects": after},
                    )
                )

        # 3c. Error checks: overlap with success, dead error branches, unhandled failure gaps
        err_conds: list[z3.BoolRef] = []
        for err in action.errors:
            e_z3 = ctx.compile(err.when, env)
            err_conds.append(e_z3)

            checks += 1
            s_ov = z3.Solver()
            s_ov.add(*ctx.state_domain, ctx.actor_domain, *in_dom, *invs, allowed, e_z3)
            if s_ov.check() == z3.sat:
                findings.append(
                    Finding(
                        severity="ERROR",
                        category="ERROR_OVERLAPS_SUCCESS",
                        target=f"{action.name}.{err.code}",
                        message="Error condition can hold simultaneously with action success preconditions.",
                        counterexample=ctx.decode_model(s_ov.model(), env, in_enums),
                    )
                )

            checks += 1
            s_dead = z3.Solver()
            s_dead.add(*ctx.state_domain, ctx.actor_domain, *in_dom, *invs, e_z3)
            if s_dead.check() == z3.sat:
                reachable_errors.add(err.code)
            else:
                findings.append(
                    Finding(
                        severity="WARNING",
                        category="DEAD_ERROR_BRANCH",
                        target=f"{action.name}.{err.code}",
                        message="Error condition is unreachable in all valid states.",
                    )
                )

        checks += 1
        s_gap = z3.Solver()
        any_err = z3.Or(*err_conds) if err_conds else z3.BoolVal(False)
        s_gap.add(
            *ctx.state_domain,
            ctx.actor_domain,
            *in_dom,
            *invs,
            z3.Not(allowed),
            z3.Not(any_err),
        )
        if s_gap.check() == z3.sat:
            findings.append(
                Finding(
                    severity="WARNING",
                    category="UNSPECIFIED_ERROR_CASE",
                    target=action.name,
                    message="Action can be rejected by preconditions without matching any declared error branch.",
                    counterexample=ctx.decode_model(s_gap.model(), env, in_enums),
                )
            )

        reachable_errors_by_action[action.name] = reachable_errors

    # 4. Frontend-Backend Cross-Consistency Checks
    for view in spec.views:
        for ctrl in view.controls:
            action = spec.get_action(ctrl.action)
            env, in_vars, in_dom, _ = ctx.make_action_env(action)
            vis_z3 = ctx.compile(ctrl.visible_when, base_env)
            dis_z3 = (
                ctx.compile(ctrl.disabled_when, base_env)
                if ctrl.disabled_when
                else z3.BoolVal(False)
            )
            ui_clickable = z3.And(vis_z3, z3.Not(dis_z3))

            # 4a. Check if UI control is visible & enabled in a state/actor where NO valid input can succeed
            checks += 1
            allowed_z3 = ctx.action_allowed_z3(action, env)
            if in_vars:
                no_input_works = z3.ForAll(
                    in_vars, z3.Implies(z3.And(*in_dom), z3.Not(allowed_z3))
                )
            else:
                no_input_works = z3.Not(allowed_z3)

            s_fe = z3.Solver()
            s_fe.add(*ctx.state_domain, ctx.actor_domain, *invs, ui_clickable, no_input_works)
            if s_fe.check() == z3.sat:
                findings.append(
                    Finding(
                        severity="ERROR",
                        category="FE_BE_GUARD_MISMATCH",
                        target=f"{view.name}.{ctrl.name} -> {action.name}",
                        message=(
                            "Frontend control is visible & enabled in a state/actor where "
                            "the backend rejects EVERY possible input."
                        ),
                        counterexample=ctx.decode_model(s_fe.model(), base_env),
                    )
                )

            # 4b. Check all reachable backend error codes are handled by frontend `on_error`
            checks += 1
            expected_errs = reachable_errors_by_action.get(action.name, set())
            missing_errs = sorted(expected_errs - set(ctrl.on_error.keys()))
            if missing_errs:
                findings.append(
                    Finding(
                        severity="WARNING",
                        category="FE_UNHANDLED_ERROR",
                        target=f"{view.name}.{ctrl.name}",
                        message=f"Frontend control does not declare `on_error` handlers for reachable backend errors: {missing_errs}",
                    )
                )

    # 5. Bounded Model Checking (multi-step reachability from initial lifecycle state)
    bmc_findings, bmc_checks = check_bounded_reachability(spec, max_depth=4)
    findings.extend(bmc_findings)
    checks += bmc_checks

    # 6. Automated Z3 Concurrency / Race Condition Discovery (TOCTOU & Non-Commutativity)
    races, race_checks = detect_race_conditions(spec)
    checks += race_checks

    has_errors = any(f.severity == "ERROR" for f in findings)
    return VerificationReport(
        spec_name=spec.name,
        passed=not has_errors,
        checks_run=checks,
        findings=findings,
        race_conditions=races,
    )


def detect_race_conditions(spec: SpecIR) -> tuple[list[RaceCondition], int]:
    """Use Z3 to discover all action pairs (A, B) with TOCTOU invalidation or non-commutativity."""
    ctx = _Z3Context(spec)
    base_env = {"actor": ctx.actor_var, **ctx.state_vars}
    invs = ctx.invariants_z3(base_env)
    races: list[RaceCondition] = []
    checks = 0

    def make_tagged_env(
        action: ActionSpec, tag: str, state_env: dict[str, z3.ExprRef]
    ) -> tuple[dict[str, z3.ExprRef], list[z3.BoolRef], set[str], z3.ExprRef]:
        actor_v = z3.Int(f"actor_{tag}")
        dom: list[z3.BoolRef] = [z3.Or(*[actor_v == ctx.enum_map[a] for a in spec.actors])]
        env: dict[str, z3.ExprRef] = {"actor": actor_v, **state_env}
        enum_names: set[str] = {f"actor_{tag}"}
        for iname, fspec in action.inputs.items():
            var, vdom = ctx._make_var(f"input_{tag}.{iname}", fspec)
            env[f"input.{iname}"] = var
            dom.extend(vdom)
            if fspec.type == "enum":
                enum_names.add(f"input.{iname}")
        return env, dom, enum_names, actor_v

    for i, act_a in enumerate(spec.actions):
        for act_b in spec.actions[i:]:
            env_a, dom_a, enums_a, actor_a = make_tagged_env(act_a, "a", ctx.state_vars)
            env_b, dom_b, enums_b, actor_b = make_tagged_env(act_b, "b", ctx.state_vars)

            allowed_a = ctx.action_allowed_z3(act_a, env_a)
            allowed_b = ctx.action_allowed_z3(act_b, env_b)

            # Next state after A, then check B on next(A)
            next_a_full = ctx.next_state_env(act_a, env_a)
            next_a_state = {k: next_a_full[k] for k in spec.state}
            env_b_after_a = {**env_b, **next_a_state}
            allowed_b_after_a = ctx.action_allowed_z3(act_b, env_b_after_a)

            # Check 1: TOCTOU Invalidation (both enabled in S, but executing A disables B!)
            checks += 1
            s_toctou = z3.Solver()
            s_toctou.add(
                *ctx.state_domain,
                *invs,
                *dom_a,
                *dom_b,
                allowed_a,
                allowed_b,
                z3.Not(allowed_b_after_a),
            )
            if s_toctou.check() == z3.sat:
                m = s_toctou.model()
                st_dec = ctx.decode_model(m, ctx.state_vars)
                act_a_val = ctx.decode_model(m, {"actor": actor_a})["actor"]
                act_b_val = ctx.decode_model(m, {"actor": actor_b})["actor"]
                in_a = {
                    k: ctx.decode_model(m, {f"input.{k}": env_a[f"input.{k}"]}, enums_a)[f"input.{k}"]
                    for k in act_a.inputs
                }
                in_b = {
                    k: ctx.decode_model(m, {f"input.{k}": env_b[f"input.{k}"]}, enums_b)[f"input.{k}"]
                    for k in act_b.inputs
                }
                races.append(
                    RaceCondition(
                        action_a=act_a.name,
                        action_b=act_b.name,
                        kind="TOCTOU_INVALIDATION",
                        conflict_state=st_dec,
                        actor_a=act_a_val,
                        inputs_a=in_a,
                        actor_b=act_b_val,
                        inputs_b=in_b,
                    )
                )
                continue

            # Check 2: Non-Commutative race (both orderings succeed, but end in DIFFERENT states!)
            next_b_full = ctx.next_state_env(act_b, env_b)
            next_b_state = {k: next_b_full[k] for k in spec.state}
            env_a_after_b = {**env_a, **next_b_state}
            allowed_a_after_b = ctx.action_allowed_z3(act_a, env_a_after_b)

            after_ab = ctx.next_state_env(act_b, env_b_after_a)
            after_ba = ctx.next_state_env(act_a, env_a_after_b)
            state_diff = [after_ab[k] != after_ba[k] for k in spec.state]
            if not state_diff:
                continue

            checks += 1
            s_comm = z3.Solver()
            s_comm.add(
                *ctx.state_domain,
                *invs,
                *dom_a,
                *dom_b,
                allowed_a,
                allowed_b,
                allowed_b_after_a,
                allowed_a_after_b,
                z3.Or(*state_diff),
            )
            if s_comm.check() == z3.sat:
                m = s_comm.model()
                st_dec = ctx.decode_model(m, ctx.state_vars)
                act_a_val = ctx.decode_model(m, {"actor": actor_a})["actor"]
                act_b_val = ctx.decode_model(m, {"actor": actor_b})["actor"]
                in_a = {
                    k: ctx.decode_model(m, {f"input.{k}": env_a[f"input.{k}"]}, enums_a)[f"input.{k}"]
                    for k in act_a.inputs
                }
                in_b = {
                    k: ctx.decode_model(m, {f"input.{k}": env_b[f"input.{k}"]}, enums_b)[f"input.{k}"]
                    for k in act_b.inputs
                }
                races.append(
                    RaceCondition(
                        action_a=act_a.name,
                        action_b=act_b.name,
                        kind="NON_COMMUTATIVE",
                        conflict_state=st_dec,
                        actor_a=act_a_val,
                        inputs_a=in_a,
                        actor_b=act_b_val,
                        inputs_b=in_b,
                    )
                )

    return races, checks


def check_bounded_reachability(spec: SpecIR, max_depth: int = 4) -> tuple[list[Finding], int]:
    """Bounded Model Checking (BMC): check if every action is reachable from initial lifecycle state."""
    if not all(f.initial is not None for f in spec.state.values()):
        return [], 0

    ctx = _Z3Context(spec)
    mutated_fields: set[str] = set()
    for act in spec.actions:
        mutated_fields.update(act.effects.keys())

    # Build symbolic states S_0 .. S_{max_depth}
    step_states: list[dict[str, z3.ExprRef]] = []
    step_domains: list[z3.BoolRef] = []
    for t in range(max_depth + 1):
        st_t: dict[str, z3.ExprRef] = {}
        for fname, fspec in spec.state.items():
            var, dom = ctx._make_var(f"{fname}__t{t}", fspec)
            st_t[fname] = var
            step_domains.extend(dom)
        step_states.append(st_t)

    # Initial constraints on S_0: mutable fields pinned to `initial`; environmental fields satisfy invariants
    init_constraints: list[z3.BoolRef] = list(ctx.invariants_z3({"actor": ctx.actor_var, **step_states[0]}))
    for fname, fspec in spec.state.items():
        if fname in mutated_fields:
            if fspec.type == "bool":
                init_constraints.append(step_states[0][fname] == z3.BoolVal(bool(fspec.initial)))
            elif fspec.type == "enum":
                init_constraints.append(step_states[0][fname] == z3.IntVal(ctx.enum_map[str(fspec.initial)]))
            else:
                init_constraints.append(step_states[0][fname] == z3.IntVal(int(fspec.initial)))  # type: ignore[arg-type]

    # Transition relation T(S_t, S_{t+1}): either stutter or execute one enabled action
    trans_constraints: list[z3.BoolRef] = []
    for t in range(max_depth):
        st_cur = step_states[t]
        st_nxt = step_states[t + 1]
        actor_t = z3.Int(f"actor__t{t}")
        step_domains.append(z3.Or(*[actor_t == ctx.enum_map[a] for a in spec.actors]))

        stutter = z3.And(*[st_nxt[k] == st_cur[k] for k in spec.state])
        choices: list[z3.BoolRef] = [stutter]
        for idx, act in enumerate(spec.actions):
            env_t: dict[str, z3.ExprRef] = {"actor": actor_t, **st_cur}
            in_dom_t: list[z3.BoolRef] = []
            for iname, fspec in act.inputs.items():
                iv, idom = ctx._make_var(f"in__t{t}_a{idx}_{iname}", fspec)
                env_t[f"input.{iname}"] = iv
                in_dom_t.extend(idom)
            allowed_t = ctx.action_allowed_z3(act, env_t)
            nxt_env = ctx.next_state_env(act, env_t)
            eqs = [st_nxt[k] == nxt_env[k] for k in spec.state]
            choices.append(z3.And(*in_dom_t, allowed_t, *eqs))
        trans_constraints.append(z3.Or(*choices))

    findings: list[Finding] = []
    checks = 0
    for act in spec.actions:
        checks += 1
        s = z3.Solver()
        s.add(*step_domains, *init_constraints, *trans_constraints)
        # Check if `act` can fire at step `max_depth` (because stutter is allowed, covers depth 0..max_depth!)
        final_actor = z3.Int(f"actor__final_{act.name}")
        s.add(z3.Or(*[final_actor == ctx.enum_map[a] for a in spec.actors]))
        env_f: dict[str, z3.ExprRef] = {"actor": final_actor, **step_states[max_depth]}
        for iname, fspec in act.inputs.items():
            iv, idom = ctx._make_var(f"in__final_{act.name}_{iname}", fspec)
            env_f[f"input.{iname}"] = iv
            s.add(*idom)
        s.add(ctx.action_allowed_z3(act, env_f))
        if s.check() != z3.sat:
            findings.append(
                Finding(
                    severity="WARNING",
                    category="UNREACHABLE_FROM_INITIAL",
                    target=act.name,
                    message=f"Action `{act.name}` is unreachable within {max_depth} transitions from initial state.",
                )
            )

    return findings, checks


def diff_specs(spec_a: SpecIR, spec_b: SpecIR) -> DiffReport:
    """Dual-Formalization Z3 Equivalence Check: find concrete scenarios where Spec A != Spec B."""
    shared_enums = sorted(spec_a.enum_constants() | spec_b.enum_constants())
    enum_map = {name: idx for idx, name in enumerate(shared_enums)}

    ctx_a = _Z3Context(spec_a, enum_map=enum_map)
    ctx_b = _Z3Context(spec_b, enum_map=enum_map)

    # Share Z3 symbol names for common state fields and actor
    shared_state = sorted(set(spec_a.state.keys()) & set(spec_b.state.keys()))
    common_dom = [*ctx_a.state_domain, *ctx_b.state_domain, ctx_a.actor_domain, ctx_b.actor_domain]
    base_env_a = {"actor": ctx_a.actor_var, **ctx_a.state_vars}
    base_env_b = {"actor": ctx_b.actor_var, **ctx_b.state_vars}
    common_invs = ctx_a.invariants_z3(base_env_a) + ctx_b.invariants_z3(base_env_b)

    diffs: list[DiffItem] = []

    actions_b = {a.name: a for a in spec_b.actions}
    for act_a in spec_a.actions:
        if act_a.name not in actions_b:
            continue
        act_b = actions_b[act_a.name]

        env_a, _, in_dom_a, in_enums_a = ctx_a.make_action_env(act_a)
        env_b, _, in_dom_b, in_enums_b = ctx_b.make_action_env(act_b)
        merged_env = {**env_a, **env_b}
        merged_enums = in_enums_a | in_enums_b

        allowed_a = ctx_a.action_allowed_z3(act_a, env_a)
        allowed_b = ctx_b.action_allowed_z3(act_b, env_b)

        # 1. Precondition / authorization divergence
        s_guard = z3.Solver()
        s_guard.add(*common_dom, *in_dom_a, *in_dom_b, *common_invs, allowed_a != allowed_b)
        if s_guard.check() == z3.sat:
            m = s_guard.model()
            a_ok = z3.is_true(m.evaluate(allowed_a, model_completion=True))
            b_ok = z3.is_true(m.evaluate(allowed_b, model_completion=True))
            diffs.append(
                DiffItem(
                    category="ACTION_GUARD",
                    target=act_a.name,
                    message="Spec A and Spec B disagree on whether this action is allowed.",
                    counterexample=ctx_a.decode_model(m, merged_env, merged_enums),
                    spec_a_outcome="ALLOW" if a_ok else "REJECT",
                    spec_b_outcome="ALLOW" if b_ok else "REJECT",
                )
            )

        # 2. Next-state effect divergence when both specs allow the action
        next_a = ctx_a.next_state_env(act_a, env_a)
        next_b = ctx_b.next_state_env(act_b, env_b)
        diff_fields = [
            next_a[f] != next_b[f]
            for f in shared_state
            if f in act_a.effects or f in act_b.effects
        ]
        if diff_fields:
            s_eff = z3.Solver()
            s_eff.add(
                *common_dom,
                *in_dom_a,
                *in_dom_b,
                *common_invs,
                allowed_a,
                allowed_b,
                z3.Or(*diff_fields),
            )
            if s_eff.check() == z3.sat:
                m = s_eff.model()
                changed = [f for f in shared_state if f in act_a.effects or f in act_b.effects]
                out_a = {f: ctx_a.decode_model(m, {f: next_a[f]}, merged_enums)[f] for f in changed}
                out_b = {f: ctx_b.decode_model(m, {f: next_b[f]}, merged_enums)[f] for f in changed}
                diffs.append(
                    DiffItem(
                        category="ACTION_EFFECT",
                        target=act_a.name,
                        message="Both specs allow this action, but produce DIFFERENT post-states.",
                        counterexample=ctx_a.decode_model(m, merged_env, merged_enums),
                        spec_a_outcome=out_a,
                        spec_b_outcome=out_b,
                    )
                )

    # 3. Frontend view visibility divergence
    views_b = {v.name: v for v in spec_b.views}
    for view_a in spec_a.views:
        if view_a.name not in views_b:
            continue
        ctrls_b = {c.name: c for c in views_b[view_a.name].controls}
        for ctrl_a in view_a.controls:
            if ctrl_a.name not in ctrls_b:
                continue
            ctrl_b = ctrls_b[ctrl_a.name]
            vis_a = ctx_a.compile(ctrl_a.visible_when, base_env_a)
            vis_b = ctx_b.compile(ctrl_b.visible_when, base_env_b)
            s_vis = z3.Solver()
            s_vis.add(*common_dom, *common_invs, vis_a != vis_b)
            if s_vis.check() == z3.sat:
                m = s_vis.model()
                a_vis = z3.is_true(m.evaluate(vis_a, model_completion=True))
                b_vis = z3.is_true(m.evaluate(vis_b, model_completion=True))
                diffs.append(
                    DiffItem(
                        category="VIEW_VISIBILITY",
                        target=f"{view_a.name}.{ctrl_a.name}",
                        message="Spec A and Spec B disagree on whether this UI control is visible.",
                        counterexample=ctx_a.decode_model(m, base_env_a),
                        spec_a_outcome="VISIBLE" if a_vis else "HIDDEN",
                        spec_b_outcome="VISIBLE" if b_vis else "HIDDEN",
                    )
                )

    return DiffReport(
        spec_a_name=spec_a.name,
        spec_b_name=spec_b.name,
        equivalent=len(diffs) == 0,
        diffs=diffs,
    )
