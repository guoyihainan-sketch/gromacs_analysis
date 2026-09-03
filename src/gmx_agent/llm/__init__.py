"""Optional LLM orchestration layer (Ollama probe, generate client, prompting)."""

from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT, is_llm_available
from gmx_agent.llm.client import generate

__all__ = ["LLM_UNAVAILABLE_HINT", "generate", "is_llm_available"]
