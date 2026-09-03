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
