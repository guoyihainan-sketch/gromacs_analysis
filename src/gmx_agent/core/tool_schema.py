"""Machine-readable tool schema for a Skill, derived from its Params model.

CLI (`gmxa skills … --output json`) and MCP both advertise this shape. The
parameter object is `Params.model_json_schema()` — the same field set the
CLI already uses via `model_fields` — so a parallel description table cannot
drift.
"""

from __future__ import annotations

from typing import Any

from gmx_agent.core.manifest import load_manifest_for_skill
from gmx_agent.core.skill import Skill


def tool_schema_for_skill(skill_cls: type[Skill[Any]]) -> dict[str, Any]:
    manifest = load_manifest_for_skill(skill_cls)
    return {
        "name": skill_cls.name,
        "description": skill_cls.description,
        "parameters": skill_cls.Params.model_json_schema(),
        "requires": list(skill_cls.requires),
        "produces": list(skill_cls.produces),
        "required_capabilities": sorted(
            capability.value for capability in skill_cls.required_capabilities
        ),
        "supports_frame_parallel": skill_cls.supports_frame_parallel,
        "calls_backend": skill_cls.calls_backend,
        "validation": manifest.validation,
    }


__all__ = ["tool_schema_for_skill"]
