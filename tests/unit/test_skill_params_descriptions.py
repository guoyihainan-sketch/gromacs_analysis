"""FR-SKILL-6 seam: every registered skill's `Params` field must carry a
`description` long enough to double as CLI help text, LLM tool-schema text,
and docs prose without a human writing three separate strings.
"""

from __future__ import annotations

import pytest

from gmx_agent.skills.registry import all_skills

_MIN_DESCRIPTION_LENGTH = 10


@pytest.mark.parametrize("skill_name", list(all_skills()))
def test_every_params_field_has_a_sufficiently_long_description(skill_name: str) -> None:
    skill_cls = all_skills()[skill_name]
    for field_name, field_info in skill_cls.Params.model_fields.items():
        assert field_info.description, f"{skill_name}.{field_name} has no description"
        assert len(field_info.description) >= _MIN_DESCRIPTION_LENGTH, (
            f"{skill_name}.{field_name} description is too short: {field_info.description!r}"
        )
