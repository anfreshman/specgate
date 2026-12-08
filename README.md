# SpecGate

Executable PRD Specification IR, Z3 formal verifier, LLM dual-formalization ambiguity compiler, correct-by-construction full-stack code generator, and real-browser Playwright conformance engine.

## Why SpecGate

Writing full-stack apps directly from natural-language PRDs fails in three predictable places:
1. **PRD ambiguities & hidden contradictions** silently leak into divergent frontend and backend guesses.
2. **Frontend/backend drift** produces clickable buttons that backends reject, missing `409` error handlers, and unprotected double-submits.
3. **Concurrency races & stateful bugs** pass naive happy-path unit tests and fail in production.

SpecGate compiles a single-source `SpecIR` through a 4-stage pipeline:

```text
Markdown PRD
   │  specgate compile (LLM Persona A vs Persona B + Z3 diff -> PM sign-off questions)
   ▼
Frozen SpecIR (state, invariants, actions, API contracts, semantic UI views)
   │
   ├── Stage 0 (Z3 SMT): Vacuity, inductive invariants, BMC reachability,
   │                     FE-BE guard equivalence (ForAll), concurrency race discovery
   ├── CodeGen        : Correct-by-construction FastAPI (atomic lock, idempotency,
   │                     invariant rollback) + zero-drift semantic frontend SPA
   ├── Stage 1+ (BE)  : Z3-seeded 100% branch witnesses + stateful fuzzing & shrinking
   │                     + multi-threaded concurrency race firing + idempotency replay
   └── Stage 2  (FE)  : Spec-derived Mock Server + real Chrome Playwright DOM/guard,
                         rapid double-click lock, and injected backend fault checks
```

## Real-World PRD Benchmark Results

Evaluated against 3 verbatim public GitHub PRDs (`benchmarks/prds/`) plus a task/approval workflow spec via `python benchmarks/benchmark_100x.py`:

| Metric | Direct PRD Coding | SpecGate Factory |
|---|---:|---:|
| Pre-code PRD safety/invariant bugs caught | 0 | **8** |
| Pre-code PRD ambiguities surfaced (Z3 dual-diff) | 0 | **6** |
| Pre-code concurrency race pairs discovered (Z3) | 0 | **12** |
| SalesPilot full-stack escaped defects (BE + Chrome FE) | 10 | **0** |
| Certified verification volume (4 specs) | — | **229 Z3 proofs, 1,600 stateful steps, 21 concurrent races, 39 real Chrome UI checks → 0 defects** |

Notable real PRD flaws found by Z3 before writing application code:
- **SalesPilot (`Payment_System_Upgrade_PRD.md`)**: Settings can disable both COD and Bank Transfer; greeting menu shows "Submit Payment Proof" on pending COD orders (`FE_BE_GUARD_MISMATCH`); `RejectProof` post-state (`pending` vs `cancelled`) is unspecified.
- **Quantum-Deal (`subscription-renewal-prd.md`)**: `PAID -> FAILED` terminates without refund or extension; partial `refund_amount` has no upper bound; 24h invoice expiry vs `PENDING` pre-checkout ambiguity.
- **Flexprice (`adaptive-multi-currency-prd.md`)**: Internal PRD contradiction between refunding at `current_rate` vs `frozen_rate` — Z3 proves `current_rate` breaks `refunded_inr <= paid_inr` when FX rate increases.

## Quick Start

```bash
uv sync --extra dev
```

### Stage 0: Verify & Dual-Diff Specs

```bash
uv run specgate verify benchmarks/specs/01_salespilot_literal_A.yaml
uv run specgate diff benchmarks/specs/01_salespilot_literal_A.yaml benchmarks/specs/01_salespilot_literal_B.yaml
uv run specgate scenarios benchmarks/specs/01_salespilot_literal_B.yaml
```

### Zero-Config Agent-Native Mode (Recommended inside Coding Agents)

When running inside Antigravity, Claude Code, Codex, or Cursor, **no external LLM API key is needed** — the host agent itself runs isolated Persona A / Persona B formalization using [`SKILL.md`](SKILL.md), and invokes SpecGate as the deterministic Z3 + Playwright oracle:

```bash
# 1. Print exact Persona A (literal) / Persona B (defensive) prompts for the host agent
uv run specgate prompt benchmarks/prds/02_ecommerce_order_processing.md --persona literal
uv run specgate prompt benchmarks/prds/02_ecommerce_order_processing.md --persona defensive --skeleton spec_a.yaml

# 2. Run zero-config Z3 Stage 0 + Dual-Diff + PM Sign-Off Question synthesis
uv run specgate check-pair benchmarks/specs/05_ecommerce_blind_A.yaml benchmarks/specs/05_ecommerce_blind_B.yaml --out report.md
```

### Standalone CLI Mode (Optional External OpenAI-Compatible API)

Works with any OpenAI-compatible endpoint (OpenAI, DeepSeek, OpenRouter, local Ollama/vLLM):

```bash
export SPECGATE_API_KEY=...
export SPECGATE_BASE_URL=https://api.openai.com/v1
export SPECGATE_MODEL=gpt-4o-mini
uv run specgate compile benchmarks/prds/03_payment_system_upgrade.md --out-dir out/
```

### Build & Certify Full-Stack Code from SpecIR (SQLite + TypeScript SDK + Real Chrome)

```bash
uv run specgate build benchmarks/specs/01_salespilot_literal_B.yaml \
  --out-dir dist/salespilot \
  --storage sqlite
```

### Brownfield / Existing System Iterative Upgrades (`merge` & `check-upgrade`)

When a PRD only describes incremental changes to an existing system, keep legacy invariants locked and verify cross-version safety before touching code:

```bash
# Merge incremental DeltaSpec onto baseline SpecIR (preserving all legacy invariants)
uv run specgate merge benchmarks/specs/01_salespilot_literal_B.yaml \
  benchmarks/specs/06_salespilot_v2_delta_clean.yaml \
  --out dist/salespilot_v2.yaml

# Prove zero broken legacy invariants, zero unexpected breaking changes, and surface new races
uv run specgate check-upgrade benchmarks/specs/01_salespilot_literal_B.yaml \
  dist/salespilot_v2.yaml \
  --delta benchmarks/specs/06_salespilot_v2_delta_clean.yaml
```

### Counterexample-Guided Auto-Repair on Custom Backends

```bash
uv run specgate repair benchmarks/specs/01_salespilot_literal_B.yaml path/to/backend.py
```

### Verify an External Live Frontend URL in Real Chrome

```bash
uv run specgate verify-ui benchmarks/specs/01_salespilot_literal_B.yaml \
  --view WhatsAppGreetingMenu \
  --url http://127.0.0.1:5173
```

## Development & Tests

```bash
PYTHONPATH=. uv run pytest -v
uv run ruff check src tests benchmarks
PYTHONPATH=. uv run python benchmarks/benchmark_100x.py
```

## License

MIT
