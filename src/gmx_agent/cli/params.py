"""Turn a Skill's pydantic `Params` model into a Typer-introspectable signature.

Every CLI option's name, type, default, and help text comes from the
model's field declarations -- there is no hand-written, parallel option list
to keep in sync with it.
"""

from __future__ import annotations

import inspect

import typer
from pydantic import BaseModel
from pydantic_core import PydanticUndefined


def build_params_signature(params_model: type[BaseModel]) -> inspect.Signature:
    parameters = []
    for field_name, field_info in params_model.model_fields.items():
        cli_flag = f"--{field_name.replace('_', '-')}"
        default = None if field_info.default is PydanticUndefined else field_info.default
        option = typer.Option(default, cli_flag, help=field_info.description or "")
        parameters.append(
            inspect.Parameter(
                field_name,
                inspect.Parameter.KEYWORD_ONLY,
                default=option,
                annotation=field_info.annotation,
            )
        )
    return inspect.Signature(parameters)
