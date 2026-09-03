"""Unit tests for `llm.prompting.build_chat_prompt` (ticket 24)."""

from __future__ import annotations

from gmx_agent.llm.prompting import build_chat_prompt


def test_build_chat_prompt_includes_message_context_and_catalog() -> None:
    prompt = build_chat_prompt(
        "compute the RMSD",
        session_context="Session state:\n  current_trajectory: (none set yet)",
        skill_catalog="- rmsd: ...",
    )

    assert "compute the RMSD" in prompt
    assert "current_trajectory: (none set yet)" in prompt
    assert "- rmsd: ..." in prompt
    assert "valid JSON" in prompt


def test_build_chat_prompt_includes_recent_messages_when_given() -> None:
    prompt = build_chat_prompt(
        "now also compute hydrogen bonds",
        session_context="Session state:\n  current_trajectory: data/traj.dcd",
        skill_catalog="- hbond: ...",
        recent_messages=[("user", "analyze the RMSD of this trajectory"), ("assistant", "done")],
    )

    assert "analyze the RMSD of this trajectory" in prompt
    assert "done" in prompt


def test_build_chat_prompt_omits_recent_conversation_section_when_empty() -> None:
    prompt = build_chat_prompt(
        "compute the RMSD",
        session_context="Session state:\n  current_trajectory: (none set yet)",
        skill_catalog="- rmsd: ...",
    )

    assert "Recent conversation" not in prompt


def test_build_chat_prompt_instructs_reuse_of_session_trajectory_when_omitted() -> None:
    """Checklist item: a follow-up turn that omits the trajectory must be
    resolvable from the session's structured state, not raw history -- the
    prompt must both carry that state and tell the model to prefer it."""
    session_context = (
        "Session state:\n  current_trajectory: data/traj.dcd\n  current_topology: data/topo.psf"
    )

    prompt = build_chat_prompt(
        "now also compute hydrogen bonds",
        session_context=session_context,
        skill_catalog="- hbond: ...",
    )

    assert "data/traj.dcd" in prompt
    assert "data/topo.psf" in prompt
    assert "reuse the" in prompt
