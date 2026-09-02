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
