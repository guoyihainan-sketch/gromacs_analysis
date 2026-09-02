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
