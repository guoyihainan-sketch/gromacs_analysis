"""Skill Params.model_fields['selection'] default and description.

Identical CA-selection overrides inherit TrajectorySelectionParams.selection.
end2end keeps its endpoint help text via selection_field, not a repeated Field.
"""

from __future__ import annotations

import pytest

from gmx_agent.skills.end2end.skill import End2EndParams
from gmx_agent.skills.gyrate.skill import GyrateParams
from gmx_agent.skills.params import TrajectorySelectionParams, selection_field
from gmx_agent.skills.pca.skill import PcaParams
from gmx_agent.skills.rmsd.skill import RmsdParams
from gmx_agent.skills.rmsf.skill import RmsfParams

_INHERITING_PARAMS = (RmsdParams, RmsfParams, GyrateParams, PcaParams)


def test_end2end_selection_keeps_endpoint_description_and_ca_default() -> None:
    field = End2EndParams.model_fields["selection"]
    assert field.default == "protein and name CA"
    assert field.description == "Atom selection for the two endpoints. Default: protein CA."


@pytest.mark.parametrize("params_cls", _INHERITING_PARAMS)
def test_ca_selection_skills_match_trajectory_selection_params(
    params_cls: type[TrajectorySelectionParams],
) -> None:
    field = params_cls.model_fields["selection"]
    assert field.default == "protein and name CA"
    assert field.description == "MDAnalysis atom selection. Default: protein and name CA."
    assert field.annotation is str


@pytest.mark.parametrize("params_cls", _INHERITING_PARAMS)
def test_identical_selection_override_is_not_redeclared(
    params_cls: type[TrajectorySelectionParams],
) -> None:
    assert "selection" not in params_cls.__annotations__


def test_selection_field_pins_ca_default_for_end2end_description() -> None:
    field = selection_field(
        description="Atom selection for the two endpoints. Default: protein CA."
    )
    assert field.default == "protein and name CA"
    assert field.description == "Atom selection for the two endpoints. Default: protein CA."
