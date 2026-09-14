# gmx-agent — Product Requirements (public)

| Item | Value |
|---|---|
| Status | Acceptance-bounded MVP for a goal-driven GROMACS analysis agent |
| Delivery | CLI-first agent: discover inputs → constrained plan → execute → explain |
| Package | `gmx-agent` · import `gmx_agent` · command `gmxa` |

This document defines **what ships**, **what does not**, and **how to accept** the current delivery window. Implementation detail lives in [ARCHITECTURE.md](../ARCHITECTURE.md). Extension guide: [CONTRIBUTING.md](../CONTRIBUTING.md).

---

## 1. Problem statement

Users who are **not GROMACS experts** need trajectory analysis. They can state goals
("check if the protein is stable", "find flexible regions") but should not need to
know `gmx rms` flags, index groups, or which files are topology vs trajectory.

A thin "NL → shell command" wrapper fails that user: they would still have to
debug GROMACS themselves. This product is an **agent**:

1. Discover usable inputs in a data directory (or accept `--demo`).
2. Map the goal onto a **fixed set of typed analysis workflows** (skills).
3. Validate the plan against schemas; repair only inside those schemas with a hard budget.
4. Execute through a deterministic orchestrator (not free-form shell).
5. Emit artifacts + a Markdown report; optional LLM narrative is clearly labeled.

---

## 2. Target user and primary path

| Role | Expectation |
|---|---|
| MD beginner / analyst | Provides a data directory + natural-language goal; does not write GROMACS commands |
| Interview / engineering reviewer | Can explain constrained Planner/Executor + bounded failure recovery |
| CI / offline developer | Runs deterministic `gmxa run … --demo` without GROMACS or Ollama |

**Primary trial path (server with data + GROMACS + Ollama):**

```bash
uv sync
uv run gmxa doctor --data-dir /path/to/md_outputs
uv run gmxa plan "check protein stability and flexible regions" --data-dir /path/to/md_outputs
```

**Offline demo path (no GROMACS / no LLM):**

```bash
uv sync
uv run gmxa run rmsd --demo
```

---

## 3. Goals and success criteria (this delivery)

| ID | Goal | Success signal |
|---|---|---|
| **G1** | Goal-driven agent, not command translator | NL `plan` + `--data-dir` produces a schema-valid plan and runs skills without requiring GROMACS CLI knowledge |
| **G2** | Preflight before spend | `gmxa doctor` reports Python/uv env, `gmx` presence, Ollama/model, data discovery, writable run root — before LLM/GROMACS work |
| **G3** | Core analysis coverage | Acceptance skills: `rmsd`, `rmsf`, `gyrate`, `hbond`, plus `pca`/`fel` as the fifth (dependent) workflow example |
| **G4** | Constrained planning | LLM output must match registered skills + Pydantic params; max **2 repair retries** after the first attempt (3 attempts total) |
| **G5** | Local-first compute | Default backend MDAnalysis; GROMACS optional; deterministic commands work offline |
| **G6** | Trialable in one session | README documents copy-paste commands; at least one E2E demo produces `runs/.../report.md` |

---

## 4. Scope

### 4.1 In scope (hard acceptance)

| Domain | Summary |
|---|---|
| CLI | `run`, `plan`, `chat`, `skills`, `benchmark`, `config`, **`doctor`** |
| Agent loop | NL plan generation with schema validation + bounded self-correction |
| Data discovery | `--data-dir` discovers topology / trajectory / optional index; ambiguity → actionable error |
| Core skills | `rmsd`, `rmsf`, `gyrate`, `hbond`; `pca` + `fel` as extension / dependency demo |
| Backends | MDAnalysis default; optional `gmx` for capabilities it implements |
| Packaging | `uv` manages Python deps; does **not** bundle GROMACS |
| Reliability | Error taxonomy, timeouts, resume fingerprints, LLM attempt trace in `plan.json` |
| Performance | Existing `gmxa benchmark` + instrumentation; mock/dry-run stability; no claim of cluster-scale scheduling |
| Reporting | Plots / CSV / JSON artifacts + `report.md`; LLM interpretation optional and separated |

### 4.2 Explicitly out of scope (this delivery)

- Web UI (Gradio / Streamlit / FastAPI).
- OpenAI-compatible / multi-provider LLM layer (next stage; Ollama is the shipped NL backend).
- Native model tool-calling APIs (Chat Completions `tools` / Ollama `/api/chat` tools).
- New `sasa` skill (common, but not implemented; do not block acceptance).
- Full GROMACS backend parity for every skill (`gmx` today: RMSD/RMSF).
- Free-form shell repair, package install, or deletion/overwrite of user source data.
- Unlimited ReAct / autonomous loops (experimental `--react` remains capped and off by default).
- Installing GROMACS for the user; generating simulation trajectories.
- Vector RAG over GROMACS documentation.

### 4.3 Assumptions for server trial

- GROMACS (`gmx` or `gmx_mpi`) is already on `PATH` when the user wants the `gmx` backend.
- User supplies a readable data directory containing common MD files (e.g. `.tpr`/`.gro`/`.pdb` + `.xtc`/`.trr`/`.dcd`).
- Ollama is reachable when using NL `plan` / `chat` (optional setup: `scripts/setup_ollama.sh`).
- Python environment is installed via `uv sync` in this repo.

---

## 5. Agent design (interview narrative)

Two engineering points this codebase is built to defend:

### 5.1 Constrained Planner / Executor

- **Planner (LLM, optional):** emits JSON matching a closed skill catalog and each skill's Pydantic `Params`.
- **Validator:** rejects unknown skills, invalid params, duplicate steps; feeds structured errors back for repair.
- **Executor:** expands dependencies into a DAG, runs backends without `shell=True`, writes fingerprintable artifacts.

The hard problem is not "chaining tools" — it is turning unstable natural language into a **verifiable** plan.

### 5.2 Bounded failure recovery + observability

| Failure class | Behavior |
|---|---|
| Missing env / files | `doctor` / discovery fails **before** LLM spend when possible |
| Invalid LLM plan | Up to 2 schema repairs; then degrade with actionable skill list |
| Backend / GROMACS error | Classified error, user-actionable message, no free-form shell rewrite |
| Step timeout / pool break | Retriable taxonomy; `--resume` keeps successful steps |

Traces live under `runs/<id>/` (`plan.json` generation metadata, `trace.json` steps, `report.md`).

---

## 6. Functional requirements (summary)

### 6.1 Doctor (`FR-DOC-*`)

- Check: importable package, recommended `uv` workflow, GROMACS probe + version, Ollama reachability + configured model, run-root writability.
- Optional `--data-dir`: list discovered topology/trajectory/index candidates; report missing or ambiguous pairs without inventing paths.

### 6.2 Data-dir planning (`FR-DATA-*`)

- `gmxa plan "<goal>" --data-dir DIR` injects discovered topology/trajectory into the plan context.
- Ambiguity or missing files → `UserInputError` with concrete next action (rename, pick file, or pass `--topology`/`--trajectory`).

### 6.3 NL planning (`FR-LLM-*`)

- Ollama `/api/generate` with JSON format; deterministic compute never requires LLM.
- Max attempts = 3 (first try + 2 repairs). Repair may only change skill choice / params inside schema — never arbitrary shell.
- Prefer acceptance skills when the user goal matches them; other registered skills remain available but are not acceptance blockers.

### 6.4 Analyses (`FR-ANA-*`)

| Skill | Acceptance role | Notes |
|---|---|---|
| `rmsd` | Core | Stability |
| `rmsf` | Core | Flexibility |
| `gyrate` | Core | Compactness |
| `hbond` | Core | Interactions |
| `pca` / `fel` | Fifth workflow example | `fel` auto-depends on `pca` |
| `end2end` | Non-core extension | Shipped, not an acceptance gate |
| `sasa` | Out of scope | Next stage |

### 6.5 Performance (`FR-PERF-*`)

- Documented knobs: `--workers`, `--step-timeout`, `gmx_timeout_s`, LLM generate timeout/retries, concurrency caps.
- `gmxa benchmark` measures cross-task and frame-parallel speedup on demo data (no external trajectory required).
- Large real-trajectory performance is a **follow-up metric**, not a must-pass gate for this delivery.

---

## 7. Definition of Done

1. This PRD states in-scope, out-of-scope, assumptions, and acceptance commands.
2. `uv sync && uv run gmxa run rmsd --demo` produces a run directory with `report.md`.
3. `uv run gmxa doctor` exits 0 on a healthy offline machine (GROMACS/Ollama may be "missing" warnings, not hard failures unless `--strict`).
4. `uv run gmxa doctor --data-dir <dir>` reports discovered or missing MD inputs.
5. With Ollama available, `uv run gmxa plan "<goal>" --data-dir <dir>` (or `--demo` via params) can produce a valid plan and execute core skills without the user writing GROMACS commands.
6. NL plan self-correction is capped at 2 repairs; generation metadata is persisted.
7. README documents the trial path; OpenAI-compatible / SASA / full gmx parity are **not** claimed done.

---

## 8. Milestones

| Phase | Focus |
|---|---|
| M1 | Skeleton, demo skill, packaging |
| M2 | Core skills, backends, DAG, artifacts, parallel matrix |
| M3 | Optional LLM plan/chat, doctor, data-dir discovery, bounded repair |
| M4 | Docs, benchmark, bilingual README, acceptance PRD |

---

## Appendix A: Decision record

| # | Decision | Selected | Main reasons alternatives were rejected |
|---|---|---|---|
| Q1 | Product focus | Goal-driven analysis agent for non-experts | Pure CLI wrapper still requires GROMACS literacy |
| Q2 | Compute backend | MDAnalysis default + optional gmx | Pure gmx breaks install/CI; pure MDAnalysis loses native alignment |
| Q3 | Orchestration | Plan-DAG default + capped `--react` | Unbounded ReAct unreliable on small local models |
| Q4 | Skill form | Python base class + SKILL.md | SKILL.md-only adds ceremony without removing code |
| Q5 | Acceptance skills | rmsd/rmsf/gyrate/hbond + pca/fel | SASA not implemented; expanding scope burns the trial window |
| Q6 | LLM provider | Ollama only this delivery | OpenAI-compatible needs a new provider layer |
| Q7 | Repair budget | 2 schema repairs (3 attempts) | Infinite retry wastes tokens and hides bad prompts |
| Q8 | Dependencies | uv for Python; doctor for gmx/ollama | Bundling GROMACS is fragile across HPC sites |
| Q9 | RAG | Removed | Too few skills; embedding/lang mismatch |
| Q10 | Units | Internal nm | Matches GROMACS habit; convert MDAnalysis at boundary |
| Q11 | Observability | Trace + plan generation metadata; no OpenTelemetry | Overkill for single-user CLI |
| Q12 | Delivery | Acceptance-bounded MVP | Open-ended "framework polish" causes endless churn |

---

## Document boundaries

If this file conflicts with code, **update this file after an intentional product change**, or file an issue. Code remains the runtime authority for APIs; this PRD is the authority for **acceptance scope**.
