---
name: specgate
description: Zero-config Agent-Native formal PRD verification, Z3 dual-formalization disambiguation, correct-by-construction full-stack code generation (SQLite/FastAPI/TypeScript/SPA), and real-browser Playwright conformance testing. Use whenever turning a PRD into full-stack code or auditing a PRD for invariants, ambiguities, concurrency races, and frontend-backend drift.
---

# SpecGate Agent-Native Workflow (Zero API Keys Required)

Use the host coding agent's own intelligence for PRD reading and code patching, while keeping `specgate` as an **incorruptible, deterministic Z3 + Playwright verification oracle**.

## Step 1: Dual-Formalization of PRD (Two Isolated Perspectives)

1. Run `uv run specgate prompt <prd.md> --persona literal` (or spawn an isolated subagent as **Persona A: Strict Literal Reader**) and write `spec_a.yaml`.
2. Run `uv run specgate prompt <prd.md> --persona defensive --skeleton spec_a.yaml` (or spawn a second isolated subagent as **Persona B: Defensive Architect**) and write `spec_b.yaml`.
   - Never let Persona B weaken invariants; both must share identical `actors`, `state` field names, and `actions` names.

## Step 2: Z3 Disambiguation & PM Sign-Off

Run:

```bash
uv run specgate check-pair spec_a.yaml spec_b.yaml --out report.md
```

- Review every Z3-synthesized `STAGE0_PRD_BUG` and `Z3_DUAL_DIFF` concrete scenario in `report.md`.
- Present the multiple-choice questions to the user/PM so they decide between Option A and Option B on concrete scenarios (rather than reading abstract specs).
- Lock the agreed result as `spec.frozen.yaml` and confirm `uv run specgate verify spec.frozen.yaml` exits `0` (`0` errors).

## Step 3: Correct-by-Construction Full-Stack Build & Certification

```bash
uv run specgate build spec.frozen.yaml --storage sqlite --out-dir dist/app
```

This single command:
1. Re-proves Stage 0 Z3 invariants, BMC reachability, FE-BE guard alignment (`ForAll`), and concurrency races;
2. Generates a SQLite transactional (`BEGIN IMMEDIATE` + version CAS + persistent `idempotency_keys`) FastAPI backend, a zero-drift TypeScript Guard/Client SDK (`spec_client.ts`), and semantic HTML+JS SPAs;
3. Runs Stage 1+ Adversarial Backend Conformance (100% Z3-seeded branches + stateful fuzzing + multi-threaded concurrency race firing + idempotency replay);
4. Runs Stage 2 Real Chrome Playwright verification on every view (`[data-spec-bind]`, `[data-spec-control]`, rapid double-click lock, and injected backend fault handling).

## Step 4: Verifying Custom Frontends / Backends

- Keep `spec.frozen.yaml` **read-only** while modifying implementation code.
- For external frontends: `uv run specgate verify-ui spec.frozen.yaml --view <ViewName> --url <http://...>`
- Whenever conformance fails, use SpecGate's delta-shrunk minimal reproducer (`1-3` steps) to fix the implementation and re-run until `CERTIFIED PASS`.
