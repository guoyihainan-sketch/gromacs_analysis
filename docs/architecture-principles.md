# Architecture principles

## LLM is an optional orchestration layer

Language models are **optional orchestration**, never an execution-layer dependency.

- Analysis skills, backends, artifact writing, and run metadata must run with no inference service installed.
- The `gmx_agent.llm` package is imported only from LLM-facing CLI paths and the `llm/` package itself (for example `gmxa chat`, `gmxa plan`, report interpretation). `core/`, `skills/`, and `backends/` must not import it — CI `boundary_guard` rule `domain-imports-llm` enforces this, including function-local imports.
- When Ollama is absent, or is up but `llm_model` is not in the tags list, core commands (`run`, `config show`, and others that do not require natural language) keep working; `gmxa chat` prints a one-line optional install hint and exits 1.
- `LLMError` is reserved for failures against a **reachable** service (HTTP errors, malformed API responses), not for "nothing listening".
- A completed scientific run never fails because the model misbehaved: report interpretation catches transport and unexpected errors (including `ValueError` / `http.client.HTTPException`) and writes a warning instead of exiting 1.
- Interpretation is bounded by `llm_interpretation_timeout_s` (default 15s) and shows a status spinner while it runs.

Optional local setup: `scripts/setup_ollama.sh` (never run automatically).

Configure the probe via settings (five-layer precedence applies):

| Field | Default | Env var |
|---|---|---|
| `llm_base_url` | `http://127.0.0.1:11434` | `GMXA_LLM_BASE_URL` |
| `llm_model` | `llama3.2` | `GMXA_LLM_MODEL` |
| `llm_probe_timeout_s` | `2.0` | `GMXA_LLM_PROBE_TIMEOUT_S` |
| `llm_tags_path` | `api/tags` | `GMXA_LLM_TAGS_PATH` |
| `llm_interpretation_timeout_s` | `15.0` | `GMXA_LLM_INTERPRETATION_TIMEOUT_S` |
