"""Structured session state for `gmxa chat` (ticket 24).

Deliberately not a transcript. A local model's context budget is tight, so
this module resolves what a user leaves out in a follow-up turn ("now also
compute hydrogen bonds") by injecting a small, structured snapshot --
current trajectory/topology, which capabilities have already run, which
artifacts they produced, and the run directory they landed in -- into every
turn's prompt (see `llm.prompting.build_chat_prompt`), instead of replaying
the raw conversation. `recent_messages` is kept too, but only as a bounded
window for conversational tone; it is never the mechanism ellipsis
resolution relies on.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gmx_agent.core.artifact import Artifact, InputFile

# Small enough to leave most of a local model's context budget for the skill
# catalog and the structured state block, generous enough to preserve the
# last couple of exchanges' tone. Not from an external specification.
DEFAULT_MAX_RECENT_MESSAGES = 5

SESSION_FILENAME = "session.json"


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "user" | "assistant"
    text: str


def _artifact_to_json(artifact: Artifact) -> dict[str, Any]:
    return {
        "kind": artifact.kind,
        "path": str(artifact.path),
        "producer": artifact.producer,
        "units": artifact.units,
        "meta": artifact.meta,
        "fingerprint": artifact.fingerprint,
    }


def _artifact_from_json(raw: dict[str, Any]) -> Artifact:
    return Artifact(
        kind=str(raw["kind"]),
        path=Path(str(raw["path"])),
        producer=str(raw["producer"]),
        units=raw["units"] if raw.get("units") is None else str(raw["units"]),
        meta=dict(raw.get("meta") or {}),
        fingerprint=str(raw.get("fingerprint") or ""),
    )


def _input_file_to_json(input_file: InputFile) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "path": str(input_file.path),
        "size_bytes": input_file.size_bytes,
        "mtime_ns": input_file.mtime_ns,
    }
    if input_file.content_sha256 is not None:
        payload["content_sha256"] = input_file.content_sha256
    return payload


def _input_file_from_json(raw: dict[str, Any]) -> InputFile:
    return InputFile(
        path=Path(str(raw["path"])),
        size_bytes=int(raw["size_bytes"]),
        mtime_ns=int(raw["mtime_ns"]),
        content_sha256=raw.get("content_sha256"),
    )


@dataclass
class ChatSession:
    """Everything one `gmxa chat` invocation accumulates across turns.

    `run_dir` is set once, on the first turn that actually executes a skill,
    and never replaced afterwards -- this is what makes analyses within one
    session land in the same run directory (accumulating artifacts) instead
    of each turn getting its own, unlike `gmxa run`/`gmxa plan`.
    """

    run_dir: Path | None = None
    created_at: str | None = None
    trajectory: Path | None = None
    topology: Path | None = None
    completed_capabilities: list[str] = field(default_factory=list)
    artifacts: list[Artifact] = field(default_factory=list)
    input_files: list[InputFile] = field(default_factory=list)
    max_recent_messages: int = DEFAULT_MAX_RECENT_MESSAGES
    recent_messages: deque[ChatMessage] = field(default_factory=deque)

    def __post_init__(self) -> None:
        if self.recent_messages.maxlen != self.max_recent_messages:
            self.recent_messages = deque(self.recent_messages, maxlen=self.max_recent_messages)

    def record_message(self, role: str, text: str) -> None:
        self.recent_messages.append(ChatMessage(role=role, text=text))

    def update_inputs(self, *, trajectory: Path | None, topology: Path | None) -> None:
        if trajectory is not None:
            self.trajectory = trajectory
        if topology is not None:
            self.topology = topology

    def record_capability(self, skill_name: str) -> None:
        if skill_name not in self.completed_capabilities:
            self.completed_capabilities.append(skill_name)

    def to_prompt_context(self) -> str:
        """The structured-state block injected into every turn's prompt.

        This -- not `recent_messages` -- is what lets a follow-up turn omit
        the trajectory it already set: the model is instructed (see
        `build_chat_prompt`) to reuse `current_trajectory`/`current_topology`
        below when the user's message does not mention one.
        """
        trajectory_text = self.trajectory if self.trajectory is not None else "(none set yet)"
        topology_text = self.topology if self.topology is not None else "(none set yet)"
        lines = ["Session state:"]
        lines.append(f"  current_trajectory: {trajectory_text}")
        lines.append(f"  current_topology: {topology_text}")
        lines.append(
            "  completed_capabilities: "
            + (
                ", ".join(self.completed_capabilities)
                if self.completed_capabilities
                else "(none yet)"
            )
        )
        if self.artifacts:
            lines.append("  produced_artifacts:")
            for artifact in self.artifacts:
                lines.append(f"    - {artifact.producer}: {artifact.kind} at {artifact.path}")
        else:
            lines.append("  produced_artifacts: (none yet)")
        lines.append(
            f"  run_directory: {self.run_dir if self.run_dir is not None else '(not created yet)'}"
        )
        return "\n".join(lines)

    def to_json(self) -> dict[str, Any]:
        return {
            "run_dir": str(self.run_dir) if self.run_dir is not None else None,
            "created_at": self.created_at,
            "trajectory": str(self.trajectory) if self.trajectory is not None else None,
            "topology": str(self.topology) if self.topology is not None else None,
            "completed_capabilities": list(self.completed_capabilities),
            "artifacts": [_artifact_to_json(a) for a in self.artifacts],
            "input_files": [_input_file_to_json(f) for f in self.input_files],
            "max_recent_messages": self.max_recent_messages,
            "recent_messages": [{"role": m.role, "text": m.text} for m in self.recent_messages],
        }

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_json(), indent=2), encoding="utf-8")

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> ChatSession:
        max_recent = int(raw.get("max_recent_messages") or DEFAULT_MAX_RECENT_MESSAGES)
        session = cls(
            run_dir=Path(str(raw["run_dir"])) if raw.get("run_dir") else None,
            created_at=raw.get("created_at"),
            trajectory=Path(str(raw["trajectory"])) if raw.get("trajectory") else None,
            topology=Path(str(raw["topology"])) if raw.get("topology") else None,
            completed_capabilities=list(raw.get("completed_capabilities") or []),
            artifacts=[_artifact_from_json(a) for a in raw.get("artifacts") or []],
            input_files=[_input_file_from_json(f) for f in raw.get("input_files") or []],
            max_recent_messages=max_recent,
            recent_messages=deque(
                (
                    ChatMessage(role=str(m["role"]), text=str(m["text"]))
                    for m in raw.get("recent_messages") or []
                ),
                maxlen=max_recent,
            ),
        )
        return session

    @classmethod
    def load(cls, path: Path) -> ChatSession:
        return cls.from_json(json.loads(path.read_text(encoding="utf-8")))


__all__ = [
    "DEFAULT_MAX_RECENT_MESSAGES",
    "SESSION_FILENAME",
    "ChatMessage",
    "ChatSession",
]
