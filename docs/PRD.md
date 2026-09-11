# gmx-agent — Product Requirements (public)

| Item | Value |
|---|---|
| Status | Public summary aligned with shipped CLI rewrite |
| Delivery | CLI-first GROMACS trajectory analysis agent framework |
| Package | `gmx-agent` · import `gmx_agent` · command `gmxa` |

This document describes **what** the project does and **why** major design choices were made. Implementation detail lives in [ARCHITECTURE.md](../ARCHITECTURE.md). How to extend the codebase: [CONTRIBUTING.md](../CONTRIBUTING.md).

---

## 1. Problem statement

Molecular-dynamics workflows need repeatable trajectory analyses (RMSD, RMSF, hydrogen bonds, radius of gyration, PCA, free-energy landscapes) with:

- **Composable runs** — some analyses depend on others (`fel` needs PCA projections).
- **Reproducible outputs** — structured run directories, not ad-hoc stdout.
- **Local-first operation** — no cloud APIs, no mandatory GROMACS install for the default path.
- **Testable engineering** — typed contracts, CI, coverage gate, boundary guards.

The rewrite replaces a script-style codebase with explicit modules for skills, backends, DAG orchestration, artifacts, and optional LLM-assisted planning.

---

## 2. Goals and success criteria

| ID | Goal | Success signal |
|---|---|---|
| **G1** | Pure CLI tool | No web framework imports in `src/` or runtime dependencies |
| **G2** | Pluggable skill architecture | New analyses added as skill directories; dependency edges declared, not hard-coded in CLI |
| **G3** | Core MD analysis coverage | Seven skills (`rmsd`, `rmsf`, `hbond`, `gyrate`, `pca`, `fel`, `end2end`) with integration tests |
| **G4** | Local-first | Unit + integration tests pass offline; no cloud LLM SDK in default deps |
| **G5** | Clean install + demo | `uv sync && uv run gmxa run rmsd --demo` works without GROMACS or Ollama |
| **G6** | Open-source quality bar | CI green; coverage ≥80%; lint + typecheck clean; bilingual README + architecture docs |

Verification tiers for each skill (`verified-against-gmx`, `integration-tested`, `experimental`) are defined in [README.md](../README.md#capabilities-and-verification-status).

---

## 3. Scope

### 3.1 In scope (runtime)

| Domain | Summary |
|---|---|
| Core | Config layering, error taxonomy, structured logging, nm unit contract, PBC warnings |
| Skills | Base contract, registry, dual discovery (package scan + entry points), SKILL.md validation |
| Orchestration | DAG build, cycle detection, dependency auto-completion, process-pool parallelism |
| Artifacts | Run directory layout, content + step fingerprints, `--resume` |
| Backends | MDAnalysis default; GROMACS backend optional (when installed) |
| Analyses | Seven shipped skills (see README capability table) |
| Parallelism | Cross-task (L1) and frame-level (L2) where supported; benchmark command |
| LLM (optional) | Plan from natural language, chat, report interpretation — never required for compute |
| CLI | `run`, `plan`, `chat`, `skills`, `benchmark`, `config` |
| Reporting | Plots, CSV/JSON artifacts, Markdown report |

### 3.2 Documentation deliverables

| ID | Deliverable |
|---|---|
| FR-DOC-1 | README.md + README.zh.md |
| FR-DOC-2 | ARCHITECTURE.md |
| FR-DOC-4 | CONTRIBUTING.md |
| FR-DOC-6 | This file (`docs/PRD.md`) |
| FR-DOC-8 | LICENSE (MIT) |

### 3.3 Out of scope (non-goals)

- Web UI (Gradio/Streamlit/FastAPI).
- Vector RAG over GROMACS documentation at current skill count.
- Distributed tracing / OpenTelemetry on a single-user CLI.
- GPU acceleration or `-ntomp` until a GROMACS backend path is fully integrated.
- Requiring Ollama or any cloud LLM for deterministic commands.

---

## 4. Functional requirements (summary)

Numbering follows the internal FR prefixes used during development. Acceptance tests live in `tests/`; this section states intent only (no code sketches — **the repository source is authoritative** if anything here drifted).

### 4.1 Core (`FR-CORE-*`)

- Four-class error model with central `classify()`.
- Internal spatial units in **nm**; MDAnalysis Å exports converted at backend boundary.
- PBC heuristic warnings before compute (orchestrator choke point).
- Structured JSON logging with `trace_id` (`contextvars`; workers re-set trace id on entry).

### 4.2 Skills (`FR-SKILL-*`)

- Each skill: `skill.py` + `SKILL.md` frontmatter validated against class attributes at startup.
- CLI options generated from each skill's Pydantic `Params` model.
- `requires` / `produces` drive DAG edges and artifact lookup by kind + producer.

### 4.3 DAG (`FR-DAG-*`)

- Topological expansion of dependencies; cycle detection with explicit path in error.
- Auto-add upstream skills (e.g. `pca` when running `fel`).
- Parallel layers executed via process pool; same skill name appears once in the graph.

### 4.4 Artifacts & resume (`FR-ART-*`)

- Run directory: `manifest.json`, `plan.json`, `trace.json`, `artifacts/`, `report.md`.
- Step fingerprint hashes inputs + params + skill version + backend; `--resume` skips unchanged steps.
- Artifacts store paths + metadata on disk (no cross-run memory cache).

### 4.5 Backends (`FR-BE-*`)

- Capability negotiation per backend; MDAnalysis implements all shipped skills today.
- Subprocess backends must not use `shell=True`.
- Graceful degradation when preferred backend unavailable (when multiple backends exist).

### 4.6 Analyses (`FR-ANA-*`)

| Skill | Depends on | Notes |
|---|---|---|
| `rmsd` | — | Timeseries + convergence metrics |
| `rmsf` | — | Per-residue fluctuation + flexible regions |
| `hbond` | — | Count time series + top pairs |
| `gyrate` | — | Custom parallel `AnalysisBase` implementation |
| `pca` | — | Variance + PC1/PC2 projection artifacts |
| `fel` | `pca` | 2D free-energy grid from PCA projection |
| `end2end` | — | Per-frame first-to-last-atom distance (in-skill MDAnalysis) |

### 4.7 Parallelism (`FR-PAR-*`)

- L1: independent DAG nodes in parallel (`--workers`).
- L2: frame-parallel MDAnalysis where officially supported (`--frame-parallel`, default off).
- Unsupported skills warn and run serially.
- `gmxa benchmark` records cross-task and frame-level speedup curves.

### 4.8 LLM layer (`FR-LLM-*`)

- Deterministic commands work with LLM probe failing.
- Natural-language `plan` and `chat` require reachable local inference (Ollama by default).
- Closed-loop plan validation with bounded retries; `--react` mode experimental and capped.

### 4.9 CLI & reporting (`FR-CLI-*`, `FR-RPT-*`)

- Typer verb groups; Rich terminal output; optional zh/en via settings.
- Skills emit plots + tables + JSON; `report.md` aggregates run results with LLM narrative clearly separated when present.

### 4.10 Testing (`FR-TEST-*`)

- Unit + integration layers in CI; `@requires_data` for future real-trajectory validation.
- Coverage ≥80% on `src/gmx_agent`.
- Boundary guard CI step for security/structure rules.

---

## 5. Milestones (delivery rhythm)

| Phase | Focus |
|---|---|
| M1 — Skeleton | Installable package, config, logging, first demo skill |
| M2 — Capabilities | Seven skills, backends, DAG, artifacts, parallel matrix |
| M3 — Intelligence | Optional LLM plan/chat, session, ReAct experiment |
| M4 — Polish | Docs, benchmark curves, bilingual README, license |

---

## Appendix A: Decision record

Twenty-five design decisions from the planning phase. **「主要否决理由」** columns feed [ARCHITECTURE.md](../ARCHITECTURE.md) “Why not X” sections.

| # | Decision | Selected | Main reasons alternatives were rejected |
|---|---|---|---|
| Q1 | Project focus | Agent engineering quality; MD correct & verifiable | Dual equal priorities yield unverified depth in both |
| Q2 | Compute backend | MDAnalysis default + optional gmx | Pure gmx breaks install/CI; pure MDAnalysis loses GROMACS alignment |
| Q3 | Orchestration | Plan-DAG default + `--react` switch | Pure ReAct unreliable on small local models |
| Q4 | Skill form | Python base class + external SKILL.md | SKILL.md-only adds ceremony without removing code |
| Q5 | Test data | Real trajectories (external) + MDAnalysis bundled demo | Pure mocks do not prove analysis depth |
| Q6/Q8 | RAG | **Removed**; SKILL.md summaries instead | Too few skills; embedding/lang mismatch in old project |
| Q7 | Language | Code/docs ARCHITECTURE in English; README bilingual; CLI i18n | All-Chinese limits audience; all-English hurts local CLI UX |
| Q9 | Skill data flow | Declarative `requires` + topology sort + ArtifactStore (paths only) | Isolated skills repeat work; LLM-chosen deps unsafe |
| Q10/Q15 | Parallelism | L1 pool + L2 official matrix; custom parallel gyrate | RMSF/PCA not safely parallel in MDAnalysis; scope limit |
| Q11 | Observability | Nine defended features; no OpenTelemetry | Distributed tracing hard to justify on single-user CLI |
| Q12 | CLI | Typer + verb groups | Single NL entry unusable without LLM |
| Q13 | Outputs | Data + plots + Markdown report + optional LLM narrative layer | Plain text cannot support README visuals; mixed layers confuse trust |
| Q14 | Python/packaging | 3.11–3.13, uv, hatchling, `gmxa` script | 3.14 lacks scientific wheels |
| Q16 | Units | Internal nm; convert MDAnalysis at export | Å internally conflicts with GROMACS habits; per-artifact units burden callers |
| Q17 | Defaults | Pydantic Field single source | SKILL.md defaults would diverge |
| Q18 | LLM validation errors | Structured retry feed, max 3, then degrade | Single-shot brittle; infinite retry unsafe |
| Q19 | Errors | Four-class taxonomy + classify() | Full multi-domain fault model too heavy |
| Q20 | LLM role | Optional orchestration only | Execution must not depend on inference |
| Q21 | Session memory | Structured SessionContext + recent K turns | Full chat history wastes small-model context |
| Q22 | Configuration | Five-layer precedence + `config show` provenance | Env-only blocks versioned project defaults |
| Q23 | CI | Unit + integration in CI; **branch** coverage published as a number in README (no live badge) | A shields.io / codecov badge needs a hosted coverage upload this repo does not run; a stale static badge would be another lie. README states the last measured branch figure. `fail_under` is a conscious floor (CI fails below that number), not that figure minus one point. |
| Q24 | Repository | New directory + fresh git history | Rewriting old repo with large binaries is costly |
| Q25 | Delivery | Four milestones | Big-bang delivery hides risk late |

---

## Document boundaries (what this file omits)

The authoritative private planning document (not in git) contained additional material deliberately **excluded** from this public PRD:

- Line-by-line audit of the pre-rewrite codebase and developer machine inventory.
- Job-search / interview framing and “defensibility” questionnaires.
- Code sketches that may lag the implemented API — always prefer `src/gmx_agent/` types.

If a requirement here conflicts with code, **code wins**; file an issue or update this summary after intentional changes.
