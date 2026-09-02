#!/usr/bin/env bash
# Optional: install Ollama for LLM features (chat, natural-language planning).
# Not required for trajectory analysis, skills listing, benchmarks, or config.
# Not invoked automatically by uv sync, CI, or any gmxa command.
set -euo pipefail

curl -fsSL https://ollama.com/install.sh | sh

echo "Optional Ollama install finished. Pull a model, for example:"
echo "  ollama pull llama3.2"
