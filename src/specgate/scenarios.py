"""Concrete Scenario & Decision Table generator for human PRD->Spec sign-off."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import z3

from specgate.ir import SpecIR
from specgate.verifier import _Z3Context


@dataclass
class ConcreteScenario:
    kind: str  # "HAPPY_PATH" | "ERROR_CASE" | "UI_VISIBLE" | "UI_HIDDEN"
    target: str
    description: str
    state_and_input: dict[str, Any]
    expected_outcome: dict[str, Any]


def generate_scenarios(spec: SpecIR) -> list[ConcreteScenario]:
    """Use Z3 to synthesize concrete human-reviewable business scenarios covering all branches."""
    ctx = _Z3Context(spec)
    base_env = {"actor": ctx.actor_var, **ctx.state_vars}
    invs = ctx.invariants_z3(base_env)
    scenarios: list[ConcreteScenario] = []

    for action in spec.actions:
        env, _, in_dom, in_enums = ctx.make_action_env(action)
        allowed = ctx.action_allowed_z3(action, env)
        next_env = ctx.next_state_env(action, env)

        # 1. Happy path witness
        s = z3.Solver()
        s.add(*ctx.state_domain, ctx.actor_domain, *in_dom, *invs, allowed)
        if s.check() == z3.sat:
            m = s.model()
            before = ctx.decode_model(m, env, in_enums)
            after = {
                k: ctx.decode_model(m, {k: next_env[k]}, in_enums)[k] for k in action.effects
            }
            scenarios.append(
                ConcreteScenario(
                    kind="HAPPY_PATH",
                    target=action.name,
                    description=f"{before['actor']} executes `{action.name}` successfully",
                    state_and_input=before,
                    expected_outcome={"status": "ALLOW", "effects": after},
                )
            )

        # 2. Each error branch witness
        for err in action.errors:
            e_z3 = ctx.compile(err.when, env)
            s_err = z3.Solver()
            s_err.add(*ctx.state_domain, ctx.actor_domain, *in_dom, *invs, z3.Not(allowed), e_z3)
            if s_err.check() == z3.sat:
                m = s_err.model()
                before = ctx.decode_model(m, env, in_enums)
                scenarios.append(
                    ConcreteScenario(
                        kind="ERROR_CASE",
                        target=f"{action.name}.{err.code}",
                        description=f"{before['actor']} triggers `{err.code}` (HTTP {err.http})",
                        state_and_input=before,
                        expected_outcome={"status": "REJECT", "code": err.code, "http": err.http},
                    )
                )

    # 3. Frontend visibility witnesses
    for view in spec.views:
        for ctrl in view.controls:
            vis = ctx.compile(ctrl.visible_when, base_env)
            for label, cond in (("UI_VISIBLE", vis), ("UI_HIDDEN", z3.Not(vis))):
                s_ui = z3.Solver()
                s_ui.add(*ctx.state_domain, ctx.actor_domain, *invs, cond)
                if s_ui.check() == z3.sat:
                    st = ctx.decode_model(s_ui.model(), base_env)
                    scenarios.append(
                        ConcreteScenario(
                            kind=label,
                            target=f"{view.name}.{ctrl.name}",
                            description=f"Control `{ctrl.name}` is {label.split('_')[1].lower()} for {st['actor']}",
                            state_and_input=st,
                            expected_outcome={"visible": label == "UI_VISIBLE"},
                        )
                    )

    return scenarios
