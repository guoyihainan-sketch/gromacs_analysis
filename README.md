# gmx-agent

CLI-first GROMACS molecular-dynamics trajectory analysis agent framework.

## Install

```bash
uv sync
uv run gmxa --version
```

### Optional: local LLM (Ollama)

Analysis and configuration work without any inference service. For `gmxa chat` and future natural-language features, install Ollama optionally:

```bash
bash scripts/setup_ollama.sh
```

See `docs/architecture-principles.md` for the optionality boundary.

See `AGENTS.md` for agent-facing conventions.

## Frame-level parallel execution support matrix

Frame-level parallelism splits trajectory frames across worker processes within a single analysis. It is **opt-in** (`--frame-parallel`) and **off by default**: MDAnalysis provides no universally safe default worker count, and combining high parallelism with large frames can exhaust memory.

Use `--frame-parallel` / `--no-frame-parallel` on any `gmxa run` command (single-skill or multi-skill) to request frame-level parallel execution where supported.

| Skill | Frame-level parallel | Basis |
|---|---|---|
| `rmsd` | supported | MDAnalysis 2.8 first introduced frame-level parallel execution for RMSD |
| `hbond` | supported | enabled in MDAnalysis 2.9 |
| `gyrate` | supported (self-implemented by this project) | no built-in MDAnalysis class; see ticket 13 |
| `rmsf` | serial only | MDAnalysis's own implementation cannot currently split-apply-combine |
| `pca` | serial only | MDAnalysis 2.9 CHANGELOG explicitly marks PCA as not parallelizable |
| `fel` | serial only | pure numpy histogram, already fast |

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

## Measuring parallel speedup

`gmxa benchmark` measures real wall-clock speedup across the two parallel axes above -- cross-task (`core/orchestrator.py`'s process pool, driven by `gmxa run <skills> --workers N`) and frame-level (the table above, driven by `--frame-parallel`) -- and writes a machine-readable data table plus a speedup curve. It only calls those two existing execution entry points and times them; it does not implement or change any parallelism itself.

```bash
uv run gmxa benchmark --skills rmsd,rmsf,gyrate,hbond --workers 1,2,4 --repeats 3
```

`--skills` picks the capabilities to measure (run together, as a DAG, for the cross-task axis; the first skill in the list that supports frame-level parallelism is used for that axis). `--workers` is the list of parallelism degrees to measure, first value as the serial baseline. `--repeats` controls how many timing samples back each data point (the **median** is reported, so one slow repeat from OS scheduling jitter doesn't skew the result). Output lands in `benchmarks/<UTC timestamp>/` (deliberately separate from `gmxa run`'s `runs/<...>` directories, which follow a different, analysis-run-shaped schema): `results.json` (full detail, including every raw repeat sample and the test environment), `results.csv` (a flat table), `speedup.png` (the curve below), and `report.md` (a human-readable summary of all of the above). Runs entirely against the bundled MDAnalysis AdK test trajectory (98 frames, 3341 atoms -- the same data every skill's own `--demo` flag uses), so it needs no GROMACS install and no user-supplied data.

![gmx-agent parallel speedup: cross-task vs frame-level, against the ideal linear reference](docs/benchmark-speedup.png)

This run (12 CPU cores, 98-frame/3341-atom demo trajectory) shows cross-task speedup topping out around 1.2x at 2 workers before regressing at 4, and frame-level parallelism for `rmsd` actually running *slower* than serial. Both are real, reproducible numbers on this trajectory, not a bug in the benchmark: at 98 frames the actual computation is milliseconds long, so process-spawn and Python-import overhead (each worker re-imports MDAnalysis/NumPy) and MDAnalysis's own frame-splitting/serialization cost dominate the wall clock -- exactly the point where Amdahl's law says an all-else-equal speedup graph is deceptive without also asking "parallel *of what*, and against what overhead?" A production-sized trajectory (thousands of frames) would amortize that fixed per-worker overhead across far more compute per worker and should show a curve that climbs closer to the ideal line before flattening out for the same reasons.
