"""Optional LLM orchestration layer (Ollama probe and future client)."""

from gmx_agent.llm.availability import LLM_UNAVAILABLE_HINT, is_llm_available

__all__ = ["LLM_UNAVAILABLE_HINT", "is_llm_available"]
