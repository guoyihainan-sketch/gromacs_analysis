# Architecture

Design reference for **gmx-agent**: how modules fit together, how a skill runs from CLI invocation to artifacts on disk, and why the major choices were made.

For a quick tour and copy-paste commands, see [README.md](README.md). For product goals and a full decision log, see [docs/PRD.md](docs/PRD.md). For adding a new analysis capability, see [CONTRIBUTING.md](CONTRIBUTING.md). For the LLM optionality boundary in one page, see [docs/architecture-principles.md](docs/architecture-principles.md).

![Free-energy landscape from `gmxa run fel --demo` (project header image, not a module diagram)](docs/images/fel_contour_header.png)

The module graph is Mermaid source in [README.md § Architecture](README.md#architecture).

---

## 1. Design stance

**gmx-agent** is a CLI-first framework for declarative MD trajectory analysis. The engineering bet is on **testable seams** (Skill contract, Backend ABC, DAG builder, artifact store, error taxonomy) rather than on model magic or web UI.

Capabilities are packaged as **skills** — one directory per analysis, discovered at import time, orchestrated by a dependency-aware DAG, executed against a pluggable **backend**, and recorded under a timestamped **run directory** (`manifest.json`, `plan.json`, `trace.json`, `artifacts/`, `report.md`).

### Why not a monolithic script pipeline?

A flat “parse paths → call gmx → print text” script (the pre-rewrite baseline) cannot express **cross-skill dependencies** (`fel` needs `pca` projections), **parallel scheduling**, **resume**, or **consistent metadata** without rewriting the glue on every new analysis. The framework cost is paid once; each new skill stays local to its directory. *(ADR Q1, Q9)*

---

## 2. Module map

Source lives under `src/gmx_agent/`. Names below are the shipped layout (not the `orchestration/` names from early drafts).

| Module | Responsibility |
|---|---|
| `cli/` | Typer entry (`gmxa`), argument mapping from each skill's `Params` model, run/plan/chat/skills/benchmark/config commands, terminal rendering (Rich + i18n). |
| `core/` | Domain types: `Skill`, `SkillResult`, `Artifact`, DAG (`dag.py`), process-pool orchestration (`orchestrator.py`), fingerprints, run-directory writers, errors, units, PBC helpers, plotting, benchmark timing. |
| `skills/` | One subpackage per analysis (`rmsd/`, `rmsf/`, …). Each contains `skill.py` + `SKILL.md`. Discovery is automatic — see `skills/discovery.py`. |
| `backends/` | Compute engines implementing `Backend` (`compute_rmsd`, `compute_rmsf`, …). `MDAnalysisBackend` is the default. `GmxBackend` is shipped (`--backend gmx`) but has not earned `verified-against-gmx`. |
| `config/` | `Settings` via pydantic-settings; **only** place allowed to read environment variables (enforced by `scripts/boundary_guard.py`). |
| `llm/` | Optional natural-language planning, chat, report interpretation. **Not imported** from skill or backend code. |
| `mcp/` | Optional MCP server (`uv sync --extra mcp`). Each registered Skill is a tool whose input schema is `Params.model_json_schema()` and whose return value is the tool-result envelope. Execution goes through `core/run_lifecycle.execute_plan` — the same kernel as `gmxa run` / `plan` / `chat`. The call handler offloads sync `execute_skill_tool` with `anyio.to_thread.run_sync` so analysis does not block the event loop. **Not imported** from `core/`, `skills/`, or `backends/`. CLI `gmxa run --output json` and MCP share one tool schema and one result envelope; `tests/contract/` locks CLI stdout against MCP (excluding `trace_id`, timestamps, and duration). `CallToolResult.is_error` is true for every envelope status other than `ok` and `skipped` (`failed`, `blocked`, `interrupted`). Blocked and interrupted envelopes keep those statuses and fill `user_actionable_message` (upstream failed / interrupted; see `run_dir`). |

### Why not microservices or a plugin host process?

This is a **single-process CLI** (plus worker processes for parallelism, plus an optional MCP stdio server). A sidecar service would break “clone repo → `uv sync` → run demo” reproducibility, add deployment surface, and complicate CI. Third-party extension uses Python **entry points** (`gmx_agent.skills` group) instead. The MCP extra is an optional second *entry*, not a second *kernel*. *(ADR Q14, Q23)*

---

## 3. Skill contract and lifecycle

Every analysis implements `Skill[ParamsT]` in `core/skill.py`:

| Class attribute | Purpose |
|---|---|
| `name` | CLI subcommand name (`gmxa run <name>`). |
| `description` | One-line summary for `gmxa skills list`. |
| `Params` | Pydantic model — **single source of truth** for defaults, types, and CLI `--help` text. |
| `requires` | Upstream skill names for DAG auto-completion (e.g. `fel` → `("pca",)`). |
| `produces` | **Artifact kinds** (`timeseries`, `per_residue`, `pca_projection`, …), not metric names. |
| `required_capabilities` | Backend features the skill needs (`Capability.RMSF`, …). |
| `supports_frame_parallel` | Required `True`/`False` per skill. The base default is a sentinel; `register()` rejects an undeclared subclass. |
| `calls_backend` | Whether `run()` actually invokes `Backend.compute_*` (false for `pca`, `fel`, `end2end`). |

Each skill also ships **`SKILL.md`** with YAML frontmatter (`name`, `requires`, `produces`, `validation`, …). At startup, `core/manifest.py` validates frontmatter against the class — a mismatch fails the entire CLI immediately.

### Lifecycle (one step in a run)

```
CLI resolves Params
  → build_execution_plan() expands requires
  → orchestrator assigns layer + optional ProcessPool worker
  → worker: set_trace_id, configure_logging, rebuild SkillContext + ArtifactStore (+ upstream artifacts)
  → describe_inputs() → step fingerprint (cache / --resume)
  → pbc_check_inputs() → orchestrator calls Backend.check_pbc() once per unique (topology, trajectory, selection)
  → skill.run(ctx, params) → SkillResult
  → artifacts written under run_dir; metrics rendered; trace.json updated
```

Key hooks skills must implement for correctness:

- **`describe_inputs(params)`** — input file identity for fingerprints (`InputFile`: path, size, mtime, plus `content_sha256` for topology/trajectory; `--strict-hash` hashes every input and drops mtime from the key).
- **`pbc_check_inputs(params)`** — return `PbcCheckInputs(topology, trajectory, selection)` if this skill loads trajectory data; return `None` only when the skill consumes upstream artifacts exclusively (`requires` non-empty). `selection` must be the group the skill actually analyses: the centre-of-mass criterion follows it, and the span criterion falls back to its bounding box when molecules cannot be named. `hbond` defaults `--selection` to the whole system (`all`) — CA-only is not a hydrogen-bonding group — so a default run still passes the whole-system selection, which the span criterion handles by grouping atoms **per molecule** (`AtomGroup.fragindices`) where connectivity allows and per residue where it does not — a whole-system selection has no bounding box to fall back to, so whenever coverage is **< 1.0** its check is reported as limited. Naming `--selection protein` both restricts the H-bond count to that group and gives the span criterion a bounding-box fallback. The orchestrator is the **only** caller of `check_pbc()` — skills must not call it themselves.
- **`run(ctx, params)`** — returns `SkillResult` with typed `Metric` values, artifact list, warnings, `input_files` for `manifest.json`.

`SkillContext` carries `backend`, `settings`, `trace_id`, `run_dir`, `artifacts` (`ArtifactStore`), `strict_hash`, and `frame_parallel`. It deliberately does **not** embed trajectory paths — each skill resolves inputs from its own `Params` (including `--demo`).

### Why not pure SKILL.md / no Python base class?

A manifest-only skill would still need an execution entry point somewhere, doubling the contract surface without removing code. Pure dynamic plugins also fight static typing (`mypy strict` on `src/`) and test seams. The chosen split: **Python for behavior + SKILL.md for human/agent-readable declaration**, validated together. *(ADR Q4)*

### Why not let the LLM wire dependencies at runtime?

`requires` is declared on the class; `build_execution_plan()` performs deterministic closure and cycle detection. Letting a 7B model infer edges would make correctness probabilistic and break `--dry-run` / plan files. LLM involvement stays in optional `plan` / `chat` paths. *(ADR Q3, Q9, Q20)*

---

## 4. Dependency-driven DAG orchestration

`core/dag.py::build_execution_plan(targets, get_skill=...)`:

1. DFS-walks each target's `requires`, detecting cycles (`InternalError: dependency cycle detected: a -> b -> c -> a`).
2. Topologically orders nodes (post-order visit list).
3. Assigns **parallel layers** by longest-path depth: steps in the same layer have no dependency edge between them and may run concurrently.
4. Marks steps not in the original target list as `auto_added=True` (e.g. `pca` when user asks only for `fel`).

`core/orchestrator.py` executes layer-by-layer with one `ProcessPoolExecutor` created lazily on the first pooled layer and closed when the plan finishes — so `set_forkserver_preload` actually pays off instead of being undone by a new pool (and a cold template) per layer. Each worker receives serialized params, settings, the parent-computed step fingerprint/input files, optional precomputed PBC warnings (computed after blocked/cache-hit skips; a `check_pbc` exception fails that step only), upstream artifacts, and re-establishes `trace_id` via `set_trace_id()` (contextvars do not cross processes). The parent keeps upstream fingerprints for `fingerprint_for_skill_step`; they are not packed on the worker IPC payload. `StepExecution.worker_trace_id` is written onto `TraceStep` so JSON log lines can join a step. Workers also call `configure_logging(settings)` after rebuilding Settings so forkserver/spawn processes (which do not inherit parent handlers) write JSON lines. `PlanExecutionHooks.on_step_start` / `on_step_done` are wired from `cli/run_execute.py` to the Rich spinner so each skill shows progress; `on_step_cached` logs a skip. `gmxa-mcp` loads settings and configures logging the same way before `run_stdio()`. `--step-timeout` is best-effort on POSIX: SIGALRM is armed in the process that runs `skill.run()` (worker or in-process). A single GIL-releasing native call (`np.linalg`, PCA covariance) can overshoot until it returns. Pooled layers also wait on `future.result(timeout=...)` as a parent backstop; the parent still does not SIGTERM the pool, so in-flight siblings are not converted into `BrokenProcessPool`. A configured timeout does not force a single-skill run into the process pool. CI is Linux.

`plan.json` records `{trace_id, targets, layers, steps:[{skill, requires, auto_added, layer}]}`.

User-authored plans (`gmxa plan --from-file` / `gmxa chat`) validate skills/params with `validate_user_plan` (no return value) and keep **per-skill** Params via `params_for_execution_plan`. Flattening every step's kwargs into one dict is forbidden: two steps with different `selection` values would silently execute the last one. Auto-added dependencies inherit inputs only from the authored step that required them (`fel --demo` → auto-`pca` is demo; `fel` on a real trajectory → auto-`pca` uses that trajectory). A sibling's `demo: true` does not leak. If several authored steps caused the same auto-add and they disagree on any field that would flow into the auto-added skill's Params (`demo`, `selection`, and the rest), the plan is rejected. Duplicate `step.skill` entries are rejected at validation.

### Why not sequential-only or ad-hoc shell scripts?

Independent skills (`gmxa run rmsd rmsf`) would waste wall clock if run serially on separate cores. A shell `&&` chain cannot auto-insert `pca` before `fel` or skip unchanged steps on `--resume`. *(ADR Q9, Q10)*

### Why not threads for cross-task parallelism?

MDAnalysis work is **CPU-bound**; Python threads contend on the GIL. Process pools isolate memory and match MDAnalysis's multiprocessing backend model. *(ADR Q10, FR-PAR-1)*

---

## 5. Parallel execution (two axes)

| Axis | Mechanism | CLI |
|---|---|---|
| **L1 — cross-task** | DAG layers → `ProcessPoolExecutor` | `--workers N` on `gmxa run` |
| **L2 — frame-level** | `Backend.compute_* (frame_parallel=True, n_workers=…)` | `--frame-parallel` / `--no-frame-parallel` (default **off**); `--workers N` is forwarded as `SkillContext.n_workers` into `compute_*`. If `--frame-parallel` is set and `--workers` is omitted, the MDAnalysis backend defaults `n_workers` to `os.cpu_count() or 1` (MDAnalysis 2.10 otherwise uses 1 worker). |

Skills opt out with `supports_frame_parallel = False` (`rmsf`, `pca`, `fel`, `end2end`). Unsupported requests produce a **warning** and run serially — there is no force/bypass flag. `fel` is included: requesting `--frame-parallel` on a FEL run warns the same way as `pca`/`rmsf`. MDAnalysis `compute_rmsf(..., frame_parallel=True)` also warns, because `rms.RMSF` is not split-apply-combine-safe.

The support matrix is documented in [README.md](README.md#frame-level-parallel-execution-support-matrix) and enforced by `tests/unit/test_frame_parallel_support_matrix.py`.

### Why not parallelize everything (RMSF, PCA, FEL)?

MDAnalysis marks RMSF and PCA as not split-apply-combine-safe; FEL is cheap NumPy histogram work. Forcing frame-parallel would risk wrong numerics or add complexity without measurable gain. `gyrate` is the one analysis where this project supplies a custom parallel `AnalysisBase` subclass. *(ADR Q10/Q15)*

---

## 6. Artifacts, fingerprints, and resume

**Artifacts** (`core/artifact.py`) store **paths + JSON sidecar metadata** under `runs/<timestamp>-<trace_id>/artifacts/<skill>/`. Kinds are strings (`timeseries`, `table`, `plot`, `pca_projection`, …). `ArtifactStore.get(kind, producer=...)` requires an explicit producer when multiple skills could share a kind.

Two fingerprint concepts (do not conflate):

| Fingerprint | Inputs | Used for |
|---|---|---|
| **Step fingerprint** | `describe_inputs`, serialized params, `skill.version`, backend name, hash mode, `tool_version()`, MDAnalysis/GROMACS versions; topology/trajectory content sha256 | `--resume` skip (`SKIPPED` + `cache_hit=True`) |
| **Artifact fingerprint** | File content sha256 | Diffing artifact files between runs |

`--strict-hash` hashes input files in 1 MiB chunks; it must not `read_bytes()` an entire trajectory into memory.

Corrupt `trace.json` / `manifest.json` (including a non-numeric `duration_s`) raise `UserInputError` naming `--resume`, not a raw `ValueError` conversion message.

Run-directory metadata (`trace.json`, `manifest.json`, `report.md`, ReAct traces, chat sessions) is always read and written as UTF-8. Locale default encodings are not used.

Run directory layout (always created for `gmxa run`, not for `config`/`skills` listing):

```
runs/<timestamp>-<trace_id[:8]>/
├── manifest.json
├── plan.json
├── trace.json
├── artifacts/<skill>/...
└── report.md
```

Upstream artifacts accumulate in a single `ArtifactStore` across DAG layers (cache hits and freshly computed steps). Process-pool workers receive `tuple(artifact_store.all())` as `_WorkerPayload.upstream_artifacts` so a later in-process layer can still `get()` layer-0 outputs (e.g. `fel` reading `pca_projection` after a pooled `rmsd`+`pca` layer).

### Why not in-memory artifact caches?

Disk paths keep runs **diffable**, **resumable**, and inspectable without a long-lived daemon. Storing only paths (not ndarray payloads) keeps worker IPC small. *(ADR Q13, FR-ART-1)*

---

## 7. Backend abstraction

`backends/base.py` defines `Backend` with one typed method per capability (`compute_rmsd`, `compute_rmsf`, `compute_hbonds`, `compute_gyrate`, …). Results are plain dataclasses with **nm** as the internal unit for spatial quantities.

`gmxa run`, `gmxa plan`, and `gmxa chat` all resolve compute backends through `resolve_run_backend`, which accepts `mdanalysis`, `gmx`, and `auto` (plus `prefer_gmx` fallback warnings). `resolve_backend` is the name-to-instance lookup and does not understand `auto`. `gmxa run` prints both `BackendResolution.requested` and the resolved backend name. Skills call `ctx.backend.compute_*`; they do not spawn subprocesses directly. `XvgSeries` holds numeric columns only — `@` headers are skipped (`-xvg none`) and there is no title / axis-label metadata.

`Backend.check_pbc()` is abstract and returns heuristic warnings. MDAnalysis implements trajectory box checks; the GROMACS backend must override it — a no-op would **silently** skip warnings.

The bundled `--demo` AdK PSF/DCD has no periodic box, so `gmxa run rmsd --demo` skips the heuristics (`no frames had a box to check`). That first-command path is left unchanged. To see the check actually run, use the boxed MDAnalysisTests coordinates (`test.gro` / `test.xtc`, five frames, a real centre-of-mass jump):

```bash
uv run python -c "from gmx_agent.core.input_resolution import resolve_boxed_demo_trajectory_files; print(*resolve_boxed_demo_trajectory_files(), sep='\n')"
# then: uv run gmxa run rmsd --topology <gro> --trajectory <xtc> --selection all
uv run pytest tests/unit/test_pbc.py::test_check_pbc_on_boxed_demo_dataset_runs_heuristics_not_boxless_skip -q
```

Two heuristics, both O(N) per frame: adjacent-frame centre-of-mass displacement over half the shortest box edge, and a maximum span over `MOLECULE_SPAN_THRESHOLD_FRACTION` of it. The MDAnalysis path takes that centre from `AtomGroup.center_of_mass()` (mass-weighted, still in Å before the existing `/ ANGSTROM_PER_NM` conversion), not the geometric mean of coordinates.

The span is the widest bounding-box diagonal over three groupings, resolved once per trajectory into `reduceat` plans rather than re-derived per frame. All three are upper bounds on the true maximum atom-atom distance, which would need an N x N matrix per frame:

- **Per molecule**, from bond topology, where the topology can name molecules.
- **Over the selection as a whole**, where it cannot and the selection is a named one. This needs no connectivity, and is what the criterion measured before molecules were available.
- **Per residue**, always. Residue records are mandatory in every format `--topology` accepts. A residue sits inside a molecule, so where connectivity is sound this adds nothing; where it leaves a molecule unbonded it is the only grouping that still sees it, and it keeps a counterion (one atom, span zero) distinct from an unparameterised ligand (one residue, span of the box).

Bonds being present is not the same as molecules being identifiable — an ordinary `.pdb` carries CONECT for one ligand and decomposes a protein into one fragment per atom, every span zero. Connectivity reaching under `CONNECTIVITY_COVERAGE_THRESHOLD` of the particles that *could* be bonded is therefore treated as absent (the grouping gate). Massless virtual sites (TIP4P, TIP5P) and sole atoms of their residue (counterions, coarse-grained solvent beads) are excluded from that denominator: they are unbonded by construction, and counting them measures the water model rather than the topology. Mass zero alone is not the discriminator — MDAnalysis guesses 0 for any atom name it cannot map to an element — so a massless atom is dropped only when its residue also holds a mass-bearing atom. Over real topologies the metric reads 1.0 and over impoverished ones under 0.05, so the constant carries no load.

Only a whole-system selection has no bounding box to fall back on, its own being the box. There the check is reported as **limited** whenever coverage is **< 1.0** (exact integer equality of explained/connectable atoms), not only when molecules fail the 0.5 identification gate: a sound protein+water box plus one unbonded 20-atom ligand still scores ~0.988 and would otherwise pass silently. That leftover is the undetectable case — a molecule broken across more than one residue, among an unbonded minority. Each of its residues is individually intact, so residue grouping cannot see it either. Supplying a `.tpr`/`.psf` answers it; naming a selection also would. `hbond` defaults `--selection` to `all` (so `--demo` still counts the whole AdK system) but accepts a named group such as `protein` to both exclude solvent H-bonds and give this check a bounding-box fallback.

Guessing the missing bonds by distance is deliberately not attempted: on a molecule split across the boundary the guess returns two compact molecules, i.e. a confident all-clear on the one artifact this check exists to find.

Some skills bypass backend compute methods by design:

- **`pca`** calls `MDAnalysis.analysis.pca.PCA` directly (covariance needs full-trajectory statistics).
- **`fel`** consumes upstream `pca_projection` artifacts only.
- **`end2end`** computes distances with MDAnalysis inside the skill.

These set `calls_backend = False`. `serialized_backend` in `core/run_serialization.py` then records `backend` / `backend_used` as JSON `null`; stdout, `trace.json`, and `report.md` all use that same attribution (`report.md` and the result line render it as `n/a — computed in-skill`).

### Why not a single `compute(kind, **kwargs)` dispatch?

Per-method typing catches missing capabilities at compile time and keeps unit tests focused. A stringly dispatch would push errors to runtime and obscure which backends implement what. *(implicit in FR-BE-1 evolution)*

### Why dual backend (MDAnalysis + gmx) instead of one?

Pure **gmx** requires a local GROMACS install — CI and first-time contributors cannot run tests. Pure **MDAnalysis** loses alignment with GROMACS-native workflows and index-group semantics. Default MDAnalysis + optional gmx matches “works everywhere” and “faithful to GROMACS when available”. *(ADR Q2)*

**Selection semantics (known limitation):** The gmx backend maps MDAnalysis-style selection strings to preset GROMACS index groups (`Protein`, `Backbone`, `C-alpha`, …). This is an approximate mapping, not a full MDAnalysis selection translator. Selections with boolean operators (`and`, `or`, `not`) or atom-name filters such as `name CA` may resolve to preset groups whose atom sets differ from MDAnalysis — for example, `"protein and name CA"` maps to the `C-alpha` group, which typically includes **all** CA atoms in the index file, not only protein CA atoms. In protein+ligand or protein+DNA systems the gmx and MDAnalysis backends may both succeed yet compute different atom sets. Runtime warnings are emitted for selections likely to mismatch; cross-backend parity checks against real GROMACS output must account for this gap.

**RMSD reference and weighting (cross-backend contract):** `gmx rms` mass-weights by default (`-mw yes`), so the MDAnalysis backend passes `weights="mass"` rather than the gmx argv passing `-mw no` — GROMACS keeps its own convention and MDAnalysis follows it. For a CA selection such as `"protein and name CA"`, both backends also superpose on the same atoms: MDAnalysis `rms.RMSD(..., select=selection)` fits on that selection, and gmx maps it to fit/rmsd groups `(C-alpha, C-alpha)` rather than fitting on `Backbone`. The **reference structure still differs and is not reconcilable from here**: `MDAnalysis.analysis.rms.RMSD` fits against trajectory frame `ref_frame` (default 0; tunable on the MDAnalysis backend), `gmx rms` against the structure given to `-s` and rejects a non-zero `ref_frame`. The two agree only when the topology is the trajectory's first frame and `ref_frame` is 0. Each backend's half of the weighting contract is pinned separately: `tests/unit/test_backend_rmsd_weighting.py` asserts the MDAnalysis path returns the mass-weighted value on a hand-worked fixture, and `tests/unit/test_gmx_backend.py` asserts `-mw` never appears in the `gmx rms` argv, leaving GROMACS on its own default. Nothing compares the two backends against each other at runtime — that needs a GROMACS install and is gated behind `requires_data`.

**RMSF fit reference (cross-backend contract):** both backends remove rigid-body motion before measuring fluctuation (MDAnalysis `AlignTraj`; `gmx rmsf -fit`). The **reference still differs**: `AlignTraj(universe, universe, …)` superposes onto **frame 0 of the trajectory**, while `gmx rmsf -fit` superposes onto the structure given to `-s`. Same caveat as RMSD: the two agree only when that topology is the trajectory's first frame. Frame-level parallelism is unsupported on both paths (`rms.RMSF` is not split-apply-combine-safe; the gmx argv ignores `--frame-parallel`).

**RMSF residue pooling (cross-backend contract):** a multi-atom-per-residue selection is reduced to one number per resid as the mass-weighted RMS of the per-atom RMSF values, ``sqrt(sum(m_i v_i^2) / sum(m_i))``, matching `gmx rmsf -res`. The MDAnalysis backend applies that reduction after `rms.RMSF`; the gmx path keeps `-res` and does not pass a weighting flag. For the default `"protein and name CA"` selection there is one atom per residue, so pooling is a no-op and the two conventions agree. `tests/unit/test_backend_mdanalysis_rmsf.py` pins the MDAnalysis path on a hand-worked two-atom residue whose masses and per-atom RMSF differ.

**Frame range (cross-backend contract):** `--start` / `--stop` / `--stride` on `TrajectoryInputParams` are 0-based Python-slice indices (inclusive start, exclusive stop), not picoseconds. The MDAnalysis path passes them to `analysis.run(start/stop/step)` (and to `PCA.transform` / the end2end timestep loop). Hydrogen-bond counts are emitted in sliced order keyed by MDAnalysis's absolute frame number (`results.hbonds[:, 0]`), not by treating that column as an index into the shortened series. `pca` writes those absolute numbers as `frame_index`; `fel` then filters the projection by them so discarding an equilibration window changes occupancy and `n_basins` whether the slice ran in pca, in fel, or in both. The gmx path refuses a non-default slice with `UserInputError`: `gmx -b/-e` are times, and this backend does not invent a frame-to-ps mapping.

**Interactive GROMACS prompts (known limitation):** `gmx rms`, `gmx rmsf`, and `gmx make_ndx` are driven with fixed stdin responses that assume the default GROMACS prompt order. A GROMACS version that adds or reorders prompts consumes those answers and then hits EOF — `run_gmx_command` sends an empty string when stdin is omitted, so the child gets EOF instead of inheriting the parent terminal — and fails as a classified backend error rather than hanging on a TTY until `gmx_timeout_s` (default 600 s). This is separate from orchestrator step timeout (`--step-timeout`), which should be set wider than `gmx_timeout_s` so gmx-level failures classify first.

### Why internal nm, converting at MDAnalysis export?

GROMACS and MDAnalysis habits differ (Å vs nm). Converting at backend boundaries via `core/units.py` keeps skill code and metrics homogeneous; duplicating unit fields on every artifact would push conversion burden to every consumer. *(ADR Q16)*

---

## 8. Error taxonomy

Four user-visible classes in `core/errors.py`:

| Class | Meaning | Retry? | Exit code |
|---|---|---|---|
| `UserInputError` | Bad paths, bad args, missing upstream artifact | Never | `2` |
| `BackendError` | Compute engine failure | Retriable | `3` |
| `LLMError` | Reachable LLM service misbehaved | Retriable | `4` |
| `InternalError` | Broken invariant (duplicate skill, cycle, manifest mismatch) | Never | `5` |

Everything passes through **`classify(exc)`** before reaching the CLI — one mapping from raw exceptions (`FileNotFoundError` / pydantic `ValidationError` → `UserInputError`, generic `OSError` → `BackendError`, bare `ValueError` → `InternalError`, …). `report_and_exit` maps each class to the exit code in the table above and appends a retry hint when `error.retry_policy` is `RetryPolicy.RETRIABLE`. `130` is only for `KeyboardInterrupt`. User-input sites that raise a bare `ValueError` must wrap it as `UserInputError` themselves; `classify()` must not treat every `ValueError` as the user's fault.

`SkillStatus` in results/trace: `OK`, `FAILED`, `SKIPPED` (cache hit), `BLOCKED` (upstream failed), `INTERRUPTED`. An uncaught exception after some steps finished is appended as a synthetic `"<run>"` failed step; completed steps stay in `trace.json`. The tool-result envelope keeps `blocked` / `interrupted` (no synthetic `error_type`) and still fills `user_actionable_message` so MCP can mark `is_error`.

### Why not MatwingsVenus-style multi-domain fault trees?

Full three-domain, three-strategy fault models excel in long-running services but add types nobody invokes in a single-user CLI. Four classes plus `RetryPolicy` cover actionable user messaging without ceremony. *(ADR Q19)*

---

## 9. Configuration layering

`config/settings.py` merges five layers (highest wins):

1. CLI `--set KEY=VALUE` on the root `gmxa` callback (highest; every command)
2. Environment (`GMXA_*`)
3. Project file `./gmxa.toml`
4. User file `~/.gmx-agent/gmxa.toml`
5. Code defaults

Business code reads **`load_settings()`** only — direct `os.environ` access outside `gmx_agent/config/` fails CI boundary guard.

### Layered web-framework authorization

`scripts/boundary_guard.py` does **not** blanket-ban web frameworks. It is a **layered allow-list**:

- **Imports:** `gradio`, `streamlit`, `fastapi`, `flask`, and the MCP SDK stack (`mcp`, `starlette`, `uvicorn`) may appear only under `gmx_agent/mcp/` and future `gmx_agent/api/`. They remain forbidden in `core/`, `skills/`, `backends/`, and every other package.
- **Dependencies:** still forbidden in `project.dependencies` (the zero-extra runtime: `uv sync` with no extras). Allowed in `project.optional-dependencies` extras named `mcp` or `api`. Other extras, `[dependency-groups]`, and Poetry/uv-dev tables stay forbidden.

`core/`, `skills/`, and `backends/` also must not import `gmx_agent.mcp`. Default `uv sync` (no extras) must still run `gmxa run rmsd --demo`.

Notable defaults: `default_backend=mdanalysis` (allowed values: `mdanalysis`, `gmx`, `auto` — not a free-form string), logs under `~/.gmx-agent/gmx-agent.log`, `run_root=runs` (relative to cwd). `lang` localises **`gmxa run` only**; other commands stay in English. `tool_result_max_bytes` (default 65536) caps a serialized tool-result envelope. Unknown keys in a TOML layer raise `UserInputError` naming the file path and key, with a closest-field suggestion when one is obvious. `gmxa benchmark` resolves `default_backend` through `resolve_run_backend`, the same as `run` / `plan` / `chat`.

### Why not environment-only configuration?

Version-controlled `./gmxa.toml` lets labs pin backend choice, worker counts, and language without shell profile edits. A single env layer cannot express “project defaults vs user overrides” cleanly. *(ADR Q22)*

---

## 10. Optional LLM layer

Language models **never** execute analyses. They may:

- Turn natural language into a structured plan (`gmxa plan "…"`).
- Drive experimental multi-step `--react` mode.
- Add narrative paragraphs to reports (clearly separated from computed metrics). A hung or crashing model call is capped by `llm_interpretation_timeout_s` and recorded as a warning; the run still exits 0.

Core commands (`run`, `skills`, `benchmark`, `config`, `plan --from-file`) must succeed with **no** inference service. `is_llm_available` requires the tags endpoint **and** that `settings.llm_model` appears in the model list (Ollama up with the model not pulled is unavailable). Planning, chat, and `--react` prompts drop oldest `recent_messages` / previous-output / step-history text when *those optional blocks* are what push `estimate_token_count` over `SKILL_CATALOG_TOKEN_BUDGET`. The skill catalog is required on all three paths. If the required catalog text is already at or slightly over ~2000 tokens, the assembled prompt may sit over the budget; the catalog is not truncated to chase the ceiling. See [docs/architecture-principles.md](docs/architecture-principles.md).

### Why not cloud LLM SDKs or mandatory Ollama?

Local-first reproducibility for reviewers and CI; no API keys in the default path. Cloud fallback would contradict offline test requirements. *(ADR Q20, G4)*

### Why not RAG over GROMACS docs?

At seven skills, deterministic `SKILL.md` summaries beat vector retrieval latency and the old project's mismatched Chinese embedding model vs English documentation. *(ADR Q6/Q8)*

---

## 11. Architecture-relevant decisions

Full 25-row log: [docs/PRD.md § Appendix A](docs/PRD.md#appendix-a-decision-record). Subset most tied to this document:

| # | Decision | Chosen | Main reason alternatives were rejected |
|---|---|---|---|
| Q2 | Compute backend | MDAnalysis default + optional gmx | Pure gmx breaks CI/install; pure MDAnalysis drops GROMACS alignment |
| Q3 | Orchestration | Plan-DAG default; `--react` experimental | Pure ReAct unreliable on small local models |
| Q4 | Skill shape | Python `Skill` + `SKILL.md` | Manifest-only is ceremony without removing code |
| Q9 | Inter-skill data | Declarative `requires` + `ArtifactStore` | Independent skills repeat work; LLM-chosen deps are unsafe |
| Q10/Q15 | Parallelism | L1 process pool + L2 per official matrix | Not all analyses are parallelizable; custom parallel RMSF/PCA out of scope |
| Q16 | Units | Internal nm via `core/units.py` | Per-artifact units force callers to convert everywhere |
| Q17 | Parameter defaults | Pydantic `Field` only | Dual defaults in SKILL.md diverge |
| Q19 | Errors | Four-class taxonomy + `classify()` | Full enterprise fault model too heavy for CLI |
| Q20 | LLM role | Optional orchestration only | Execution must not depend on inference |
| Q22 | Config | Five-layer merge + `config show` | Env-only blocks versioned project config |
| Q12 | CLI surface | Typer verb groups | Single NL entry unusable without LLM |

---

## 12. Testing and CI seams (pointer)

Tests mirror module boundaries:

- **`tests/unit/`** — pure functions, skill `run()` with constructed `SkillContext`, DAG/orchestrator logic, manifest validation, CLI via `CliRunner`.
- **`tests/integration/`** — full `gmxa run` / `plan` / `benchmark` subprocess paths, run-directory JSON contracts, cache/resume.

Default `pytest` excludes `@pytest.mark.requires_data` (real trajectory fixtures for gmx↔MDAnalysis parity). CI runs six steps — see [CONTRIBUTING.md § Verify locally](CONTRIBUTING.md#verify-locally).

---

## 13. Related documents

| Document | Audience |
|---|---|
| [README.md](README.md) / [README.zh.md](README.zh.md) | Users — quick start, capability table, verification tiers |
| [docs/PRD.md](docs/PRD.md) | Stakeholders — goals, FR summary, full ADR table |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contributors — skill tutorial, test layout |
| [docs/architecture-principles.md](docs/architecture-principles.md) | LLM optionality boundary |
| [AGENTS.md](AGENTS.md) | Agent/coding conventions |
