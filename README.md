Read this in [中文](README.zh.md) / English

# gmx-agent

![Free-energy landscape computed by `gmxa run fel --demo` on the bundled demo trajectory](docs/images/fel_contour_header.png)

CLI-first GROMACS molecular-dynamics trajectory analysis agent framework.

`gmx-agent` turns a handful of standard MD analyses (RMSD, RMSF, hydrogen bonds,
radius of gyration, PCA, free-energy landscapes, end-to-end distance) into declarative, self-describing
**skills** that a dependency-aware orchestrator can run standalone, chain together,
or drive from a natural-language plan — all without requiring GROMACS, a GPU, or a
running LLM.

## Quick start

This is a **goal-driven agent**, not a natural-language-to-shell wrapper: it
discovers inputs, maps a goal onto a fixed skill catalog, validates a schema, and
executes through a deterministic orchestrator.

**1. Server trial** (data directory + GROMACS + Ollama):

```bash
uv sync
uv run gmxa doctor --data-dir /path/to/md_outputs
uv run gmxa plan "check protein stability and flexible regions" --data-dir /path/to/md_outputs
```

`uv run gmxa doctor` (no `--data-dir`) is the offline preflight. Missing
GROMACS or Ollama may warn; the command still exits 0 unless you pass `--strict`.
Ollama is optional and never installed automatically
(`bash scripts/setup_ollama.sh`). OpenAI-compatible providers, a `sasa` skill,
and full GROMACS backend parity are out of scope for this delivery (next stage).

**2. Offline demo** (no GROMACS, no LLM, no external data):

```bash
uv sync
uv run gmxa run rmsd --demo
```

`--demo` runs against a trajectory bundled with the `MDAnalysisTests` package
(98 frames, 3341 atoms), so the command above produces a real, reproducible result
on any machine with `uv` installed. That AdK PSF/DCD has no periodic box, so the
PBC heuristics skip (`no frames had a box to check`). To see them run, use the
boxed MDAnalysisTests coordinates (five frames, a real centre-of-mass jump); see
[ARCHITECTURE.md](ARCHITECTURE.md) §7 for `resolve_boxed_demo_trajectory_files()`
and the `pytest` / `gmxa run rmsd --topology … --trajectory …` command.

Output lands in a self-contained
`runs/<timestamp>-<trace_id>/` directory (`manifest.json`, `plan.json`, `trace.json`,
`artifacts/`, `report.md`) — see [Architecture](#architecture) for what each piece is.

```
rmsd (mdanalysis backend, 0.171s)
  rmsd_mean: 0.437884 nm
  rmsd_max: 0.683341 nm
  rmsd_min: 0.000000 nm
  rmsd_std: 0.203347 nm
  n_frames: 98
  converged: no
run directory: runs/20260903T062435Z-0ebe7e6d
```

Machine-readable output for scripting:

```bash
uv run gmxa run rmsd --demo --output json
uv run gmxa skills list --output json
uv run gmxa skills show rmsd --output json
```

`gmxa run --output json` prints the same tool-result envelope MCP returns (`status`, `retriable`, `error_type`, `user_actionable_message`, metrics, artifact refs, `run_dir`, …). Rich progress and warnings go to stderr. The full step list stays in `run_dir/trace.json`.

`gmxa skills … --output json` is the **tool schema**: `name`, `description`, `parameters` from `Params.model_json_schema()`, plus `requires`, `produces`, `required_capabilities`, `supports_frame_parallel`, `calls_backend`, and SKILL.md `validation`. The same schema is what the optional MCP server advertises.

The same skills are also MCP tools (`uv sync --extra mcp`, then `gmxa-mcp` or `python -m gmx_agent.mcp`). Tool calls run through `execute_plan` and return a **result envelope** (`status`, `retriable`, `error_type`, `user_actionable_message`, metrics, artifact path refs, `run_dir`, …). `CallToolResult.is_error` is true for every status other than `ok` and `skipped`. Blocked and interrupted keep those statuses and still fill `user_actionable_message`. CLI and MCP share that schema and envelope; `tests/contract/` locks them together (excluding `trace_id`, timestamps, and duration).

### Exit codes

| Code | Meaning |
|------|---------|
| `0` | Success |
| `1` | `gmxa chat` exits 1 if any turn failed, even when the session ends normally (`exit` / EOF), or when the LLM service is unavailable at session start. |
| `2` | User-input error (bad paths, bad args, missing upstream artifact). |
| `3` | Backend error (compute engine failure; may be retried). |
| `4` | LLM error (reachable inference service misbehaved; may be retried). |
| `5` | Internal error (broken invariant). |
| `130` | Interrupted (Ctrl-C / SIGINT). `gmxa run` and `gmxa chat` persist interrupted run-directory metadata (prior successful steps kept) and exit 130. Ctrl-C at the chat prompt starts a new prompt instead of aborting. `gmxa plan` / `benchmark` re-raise `typer.Exit` instead of remapping it to exit 1. |

Explore from there:

```bash
uv run gmxa skills list          # every registered skill + verification status
uv run gmxa skills show fel      # one skill's SKILL.md and parameters
uv run gmxa skills show fel --output json  # tool schema for one skill
uv run gmxa run fel --demo       # auto-runs pca first, then fel (see Architecture)
uv run gmxa run rmsd rmsf --demo # multi-skill; flags must belong to a skill in this run
uv run gmxa run rmsd --demo --start 10 --stop 80 --stride 2  # 0-based frames, not ps
uv run gmxa config show          # effective config + which layer each value came from
```

Multi-skill `gmxa run rmsd rmsf` accepts the union of every registered skill's flags so Typer can parse them, but only flags **owned by a skill in that run** (including auto-added dependencies) are applied. An explicit flag owned by none of them — for example `gmxa run rmsd rmsf --mode termini` (`mode` belongs to `end2end`) — is a user-input error instead of being silently dropped.

An optional MCP extra exposes the same skills as tools (not required for the commands above):

```bash
uv sync --extra mcp
uv run gmxa-mcp                 # or: uv run python -m gmx_agent.mcp
```

An optional local LLM (Ollama) unlocks `gmxa chat` and natural-language
`gmxa plan "<request>"`. `gmxa chat --resume-session <run-dir-or-id>` reloads
the saved `session.json` and continues in that run directory. Every command
above works without an LLM:

```bash
bash scripts/setup_ollama.sh   # optional, never run automatically
```

See `docs/architecture-principles.md` for the optionality boundary. `AGENTS.md`
has agent-facing conventions for this repo.

Default `pytest` measures **branch** coverage of `gmx_agent` (`[tool.coverage.run] branch = true`). The last measured figure is **92.43%**. `fail_under = 91` is a floor: CI fails if coverage drops below 91. It is not “measured minus one point”, and the remaining gap is untested external-failure paths. That is not statement coverage.

## Documentation

| Document | Contents |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Module map, skill lifecycle, DAG, errors, backends — design deep-dive |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How to add a skill, test layout, local CI steps |
| [docs/PRD.md](docs/PRD.md) | Public product requirements and decision log |

## Architecture

```mermaid
graph TD
    CLI["CLI (Typer)<br/>gmxa run / plan / chat / skills / benchmark / config / doctor"]
    MCP["MCP (optional extra)<br/>gmxa-mcp / python -m gmx_agent.mcp"]
    DAG["DAG orchestration<br/>core/dag.py, core/orchestrator.py<br/>topological sort · auto-dependency completion · process-pool parallelism"]
    Skill["Skill<br/>skills/{rmsd,rmsf,hbond,gyrate,pca,fel,end2end}/skill.py<br/>declares requires / produces / Params"]
    Backend["Backend<br/>backends/base.py · mdanalysis_backend.py · gmx_backend.py<br/>PBC check · unit conversion · frame-level parallelism"]
    Artifact["Artifact + Report<br/>core/artifact.py, core/run_directory.py<br/>runs/&lt;id&gt;/{manifest,plan,trace}.json + artifacts/&lt;skill&gt;/ + report.md"]
    LLM["llm/ (optional)<br/>probe · client · prompting · interpretation"]

    CLI --> DAG
    MCP --> DAG
    DAG --> Skill
    Skill --> Backend
    Skill --> Artifact
    LLM -. optional: NL planning only .-> CLI
    LLM -. optional: report narrative only .-> Artifact
```

- **CLI**: parses arguments (auto-mapped from each skill's `Params` model, never
  hand-duplicated) and dispatches to the orchestrator. Deterministic by default; the
  LLM is only consulted for `gmxa chat` and natural-language `gmxa plan`, and never
  for the numbers themselves. `gmxa skills --output json` is the same tool schema the
  MCP extra advertises.
- **MCP** (optional extra): each registered Skill is a tool. Input schema is
  `Params.model_json_schema()`; the return value is the result envelope. Execution uses
  `core/run_lifecycle.execute_plan` — not a fourth handwritten loop. The stdio
  handler offloads that sync call with `anyio.to_thread.run_sync` so the event
  loop stays free. Default
  `uv sync` (no extras) does not install the MCP SDK and still runs `gmxa run rmsd --demo`.
- **DAG orchestration**: expands the requested skill set into a dependency-resolved
  execution graph (`requires=("pca",)` on `fel` auto-adds a `pca` step), runs
  independent skills across one process pool (created once per plan so
  `forkserver` preload is not thrown away each layer), and skips steps whose
  fingerprint is unchanged on `--resume`. The PBC heuristic runs only for
  steps that actually execute (not cache hits or blocked dependents) and
  walks each unique `(topology, trajectory, selection)` once, not once per
  skill. A `check_pbc` exception fails that step instead of aborting the plan.
- **Skill**: one directory per analysis (`skill.py` + `SKILL.md`); adding a new one
  needs no changes to any existing framework file.
- **Backend**: the compute layer a skill calls into. Two backends ship:
  `MDAnalysisBackend` (default; no external binaries) and `GmxBackend` (`--backend
  gmx`). PBC checks (once per unique input), unit conversion (Å → nm), and frame-level parallelism
  (`analysis.run(backend="multiprocessing")`) live on the MDAnalysis path. The
  gmx backend is real subprocess code; it has **not** earned
  `verified-against-gmx`.
- **Artifact / Report**: every skill writes its data, plots, and metadata under a
  timestamped run directory; `report.md` aggregates all of it into one page a
  reviewer can open without touching the CLI.

Directory names above are the real ones under `src/gmx_agent/` (`core/`, `cli/`,
`backends/`, `skills/`, `llm/`, `mcp/`) — not the `orchestration/`/`artifacts/` names from an
earlier design draft, which never shipped under those names.

### Execution plan preview (`plan --dry-run`)

`gmxa plan --from-file <plan.yaml> --dry-run` expands dependencies and prints the
resulting graph — tree and Mermaid, both plain text so they diff cleanly in git and
render on GitHub without a screenshot. This run asks only for `fel`; the graph
below shows `pca` auto-added as its upstream dependency:

```
Execution plan — Check trajectory stability and look for free-energy basins.
├── Layer 0
│   └── pca (auto) — backend=mdanalysis, fingerprint=83d7fe1ec8e6d343...
└── Layer 1
    └── fel — backend=mdanalysis, fingerprint=28260c0f0567a7a0...
            rationale: Free-energy landscape from the first two PCA modes.
```

```mermaid
graph TD
    n0["pca (auto)<br/>mdanalysis<br/>fp:83d7fe1ec8e6..."]
    n1["fel<br/>mdanalysis<br/>fp:28260c0f0567..."]
    n0 --> n1
```

No trajectory data or MD tooling is needed to produce this — it is the same
`--dry-run` output you get from `uv run gmxa plan --from-file <path> --dry-run`.

`--backend mdanalysis|gmx|auto` selects the compute backend on `gmxa run`,
`gmxa plan` (including `--from-file`, `--dry-run`, and `--react`), and `gmxa chat`.
If the requested backend is unavailable, the run falls back and records the
warning on the skill result (and in `trace.json`) instead of printing a separate
`WARNING:` line.

`gmxa run`, `gmxa plan`, and `gmxa chat` share the same execution flags:
`--workers`, `--step-timeout`, `--frame-parallel`, `--backend`, `--output`,
`--strict-hash`, and `--resume`. `gmxa plan --from-file … --workers 4` reaches
the process-pool worker count. `gmxa chat --output json` is accepted and emits
the same run envelope as `gmxa run --output json`. `--verbose` lives only on
the root callback (`gmxa --verbose plan --from-file …`), not on the
subcommand (`gmxa plan --verbose` is not an option).

## Capabilities and verification status

Three tiers, applied honestly rather than aspirationally:

| Tier | Meaning |
|---|---|
| `verified-against-gmx` | Compared against real GROMACS-computed benchmark numbers on a real MD system. |
| `integration-tested` | Runs correctly against the MDAnalysis-bundled test trajectory, with integration tests covering that path. No GROMACS comparison has been done. |
| `experimental` | Not covered by tests, or known to be unstable / still finding its shape. |

| Skill / feature | Verification status | Basis |
|---|---|---|
| `rmsd` | `integration-tested` | Runs against the MDAnalysis demo trajectory in `tests/integration/`; regression-anchored (`rmsd_mean=0.437884 nm`, 98 frames, `--demo`). |
| `rmsf` | `integration-tested` | Same as above; regression-anchored (`rmsf_mean=0.190457 nm` over 214 residues, flexible regions `33-58/124-133/140-158`, `--demo`). |
| `hbond` | `integration-tested` | Same as above; regression-anchored (`mean=110.795918` H-bonds/frame, top pair `ARG71-ASP76(188)`, `--demo`). |
| `gyrate` | `integration-tested` | Same as above; regression-anchored (`mean=1.812329 nm`, three gyration-tensor eigenvalue square roots `0.781858/0.971337/1.312757 nm` ascending, not `gmx gyrate` Rgx/Rgy/Rgz, `--demo`). |
| `pca` | `integration-tested` | Same as above; regression-anchored (`cumulated_variance` first three components `0.904496/0.953431/0.966961`, `--demo`). |
| `fel` | `integration-tested` | Same as above; regression-anchored (`n_basins=7`, `max=5.186832 kJ/mol`, `--demo`; auto bins from frame count). Requires `pca` (auto-run). |
| `end2end` | `integration-tested` | Same as above; regression-anchored (`distance_mean=0.979602 nm`, 98 frames, `--demo`). Direct MDAnalysis inside the skill (`calls_backend = False`). |
| `--react` mode (`gmxa plan ... --react`) | `experimental` | Autonomous, no-upfront-plan orchestration; unstable on the local 7B-class models this project targets — see [Experimental: ReAct mode](#experimental-react-mode-gmxa-plan---react) below. Off by default. |

No skill currently holds `verified-against-gmx`. The **gmx backend is shipped**
(`GmxBackend`, `--backend gmx` / `auto` + `prefer_gmx`) but has not earned that
tier: comparing against real GROMACS output needs a real MD system plus
`gmx`-computed benchmark `.xvg` files. Default compute remains MDAnalysis.

## Frame-level parallel execution support matrix

Frame-level parallelism splits trajectory frames across worker processes within a single analysis. It is **opt-in** (`--frame-parallel`) and **off by default**. When `--frame-parallel` is set without `--workers`, the MDAnalysis backend uses `os.cpu_count()` workers (or 1 if the count is unknown). Combining high parallelism with large frames can exhaust memory.

Use `--frame-parallel` / `--no-frame-parallel` on any `gmxa run` command (single-skill or multi-skill) to request frame-level parallel execution where supported.

| Skill | Frame-level parallel | Basis |
|---|---|---|
| `rmsd` | supported | MDAnalysis 2.8 first introduced frame-level parallel execution for RMSD |
| `hbond` | supported | enabled in MDAnalysis 2.9 |
| `gyrate` | supported (self-implemented by this project) | no built-in MDAnalysis class |
| `rmsf` | serial only | MDAnalysis's own implementation cannot currently split-apply-combine |
| `pca` | serial only | MDAnalysis 2.9 CHANGELOG explicitly marks PCA as not parallelizable |
| `fel` | serial only | pure numpy histogram, already fast; `--frame-parallel` warns and is ignored |
| `end2end` | serial only | per-frame endpoint distance; `--frame-parallel` warns and is ignored |

This table is enforced, not just documented: `Skill.supports_frame_parallel`
defaults to a sentinel, `register()` rejects a skill that never declares
`True` or `False`, and `tests/unit/test_frame_parallel_support_matrix.py`
walks every registered skill and fails if the attribute is inherited rather
than set on the class. A missing declaration is a hard error, not a silent
`True`.

`lang` (`GMXA_LANG`, `gmxa.toml`, or `gmxa --set lang=zh`) localises `gmxa
run` chrome and the shared run path used by `plan` / `chat` (including
interrupt strings). Allowed values are `en`, `zh`, and `auto`. Environment
matching is exact (`GMXA_LANG`, not `gmxa_lang`). `--set` is a root-callback
flag and is the highest of the five config layers; `config show` reports that
same process-wide resolution and does not take a second `--set`.

## Measuring parallel speedup

`gmxa benchmark` measures real wall-clock speedup across the two parallel axes above -- cross-task (`core/orchestrator.py`'s process pool, driven by `gmxa run <skills> --workers N`) and frame-level (the table above, driven by `--frame-parallel`) -- and writes a machine-readable data table plus a speedup curve. It only calls those two existing execution entry points and times them; it does not implement or change any parallelism itself.

```bash
uv run gmxa benchmark --skills rmsd,gyrate --workers 1,2,4 --repeats 3
```

`--skills` picks the capabilities to measure (run together, as a DAG, for the cross-task axis; the first skill in the list that supports frame-level parallelism is used for that axis). `--workers` is the list of parallelism degrees to measure; it must include `1`, and every speedup is relative to that 1-worker serial baseline (not the first listed value). Cross-task timing discards one untimed warmup run per worker count so cold process-pool creation is not a sample. `--repeats` controls how many timing samples back each data point (the **median** is reported, so one slow repeat from OS scheduling jitter doesn't skew the result). Output lands in `benchmarks/<UTC timestamp>/` (deliberately separate from `gmxa run`'s `runs/<...>` directories, which follow a different, analysis-run-shaped schema): `results.json` (full detail, including every raw repeat sample and the test environment), `results.csv` (a flat table), `speedup.png` (the curve below), and `report.md` (a human-readable summary of all of the above). Runs entirely against the bundled MDAnalysis AdK test trajectory (98 frames, 3341 atoms -- the same data every skill's own `--demo` flag uses), so it needs no GROMACS install and no user-supplied data.

![gmx-agent parallel speedup: cross-task vs frame-level, against the ideal linear reference](docs/images/speedup_curve.png)

This is a real measurement from the exact command above, run on this machine (12 CPU cores, 98-frame/3341-atom demo trajectory), not an illustrative sketch: cross-task speedup (`rmsd`+`gyrate` together) reaches 1.637x at 2 workers and 1.662x at 4 workers, while frame-level parallelism for `rmsd` runs *slower* than serial (0.158x at 2 workers, 0.106x at 4). Both are real, reproducible numbers on this trajectory, not a bug in the benchmark: at 98 frames the actual computation is milliseconds long, so process-spawn and Python-import overhead (each worker re-imports MDAnalysis/NumPy) and MDAnalysis's own frame-splitting/serialization cost dominate the wall clock -- exactly the point where Amdahl's law says an all-else-equal speedup graph is deceptive without also asking "parallel *of what*, and against what overhead?" A production-sized trajectory (thousands of frames) would amortize that fixed per-worker overhead across far more compute per worker and should show a curve that climbs closer to the ideal line before flattening out for the same reasons.

## Experimental: ReAct mode (`gmxa plan ... --react`)

`gmxa plan` defaults to a **deterministic plan-then-execute** path: the model (or a hand-written YAML file) produces one complete plan up front, the plan is expanded into a dependency-resolved execution graph (`core/dag.py`), and that graph is executed exactly as written. This is the project's default, and it is unaffected by the flag below.

`--react` switches to a fundamentally different, **experimental** orchestration style: the model chooses one skill at a time, sees that step's result, and decides for itself whether to run another skill or declare the request satisfied — no plan is ever produced up front. This mode is included to demonstrate both orchestration paradigms and their respective costs, **not because it is recommended for everyday use**.

```bash
gmxa plan "check trajectory stability" --react                 # step cap defaults to 15
gmxa plan "check trajectory stability" --react --max-steps 5   # tighter budget
```

**Why this stays off by default.** Autonomous, multi-turn tool calling asks a lot more of a model than generating one structured plan: it has to keep choosing correctly, turn after turn, without ever losing track of whether the task is actually done. On the local, 7B-class models this project targets, that reliably shows up as:

- Parameter values (paths, selection strings) subtly wrong or hallucinated on later turns, once the model is reasoning over its own prior output instead of the user's original request.
- Never emitting `"done": true` — the model keeps proposing "one more check" indefinitely.
- Structured-output breakdown after a few turns (invalid JSON, or a shape that matches neither the "run a skill" nor the "done" schema).

A hard step cap (`--max-steps`, default 15) is the only thing standing between that failure mode and an unbounded loop. When the cap is hit, the loop stops forcibly, an explicit warning says so (this is a budget cutoff, not a genuine completion), and whatever results were already produced are still returned rather than discarded. Every step's chosen action and outcome is written to `react_trace.json` in the run directory, alongside the usual run artifacts.
