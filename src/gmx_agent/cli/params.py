"""Turn a Skill's pydantic `Params` model into a Typer-introspectable signature.

Every CLI option's name, type, default, and help text comes from the
model's field declarations -- there is no hand-written, parallel option list
to keep in sync with it.
"""

from __future__ import annotations

import inspect

import typer
from pydantic import BaseModel
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined


def cli_flag_spec(field_name: str, field_info: FieldInfo) -> str:
    """Typer flag declaration for one params field.

    Boolean fields get the paired ``--flag/--no-flag`` form (the same idiom
    `--frame-parallel` already uses): a field defaulting to True is otherwise
    impossible to turn off from the command line.
    """
    dashed = field_name.replace("_", "-")
    flag = f"--{dashed}"
    if field_info.annotation is bool:
        negative = f"--no-{dashed}"
        return f"{flag}/{negative}"
    return flag


def build_params_option(field_name: str, field_info: FieldInfo) -> inspect.Parameter:
    default = None if field_info.default is PydanticUndefined else field_info.default
    option = typer.Option(
        default, cli_flag_spec(field_name, field_info), help=field_info.description or ""
    )
    return inspect.Parameter(
        field_name,
        inspect.Parameter.KEYWORD_ONLY,
        default=option,
        annotation=field_info.annotation,
    )


def build_params_signature(params_model: type[BaseModel]) -> inspect.Signature:
    return inspect.Signature(
        [
            build_params_option(field_name, field_info)
            for field_name, field_info in params_model.model_fields.items()
        ]
    )
