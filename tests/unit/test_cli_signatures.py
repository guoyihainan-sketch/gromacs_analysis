"""Typer signatures for `gmxa plan` / `gmxa chat` have one flag list, not two.

`gmxa run <skill>` still overlays `__signature__` because skill params are
dynamic. plan/chat must not also hand-write the same common flags on the
`def` and again on `__signature__` — that split is how E2 shipped
`--resume` in help while the body did `_ = resume`.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from types import FunctionType

import pytest
from typer.main import get_command
from typer.testing import CliRunner

from gmx_agent.cli.chat import _chat_unique_parameters, chat_command
from gmx_agent.cli.main import app
from gmx_agent.cli.plan import _plan_unique_parameters, plan_command
from gmx_agent.cli.run_commands import _common_run_parameters
from gmx_agent.core.errors import UserInputError

runner = CliRunner()

_COMMON_FLAG_PARAM_NAMES = frozenset(parameter.name for parameter in _common_run_parameters())


def _declared_parameter_names(fn: FunctionType) -> frozenset[str]:
    """Names the function object itself accepts, ignoring any `__signature__` overlay."""
    code = fn.__code__
    return frozenset(code.co_varnames[: code.co_argcount + code.co_kwonlyargcount])


def _option_cli_names(parameter: inspect.Parameter) -> list[str]:
    default = parameter.default
    param_decls = getattr(default, "param_decls", None) or ()
    names: list[str] = []
    for decl in param_decls:
        if not isinstance(decl, str):
            continue
        for part in decl.split("/"):
            part = part.strip()
            if part.startswith("--"):
                names.append(part)
    return names


_OPTION_ROW_FLAG = re.compile(r"^│ (--[a-z0-9-]+)")


def _option_block_flags(help_text: str) -> list[str]:
    flags: list[str] = []
    in_options = False
    for line in help_text.splitlines():
        if "─ Options" in line:
            in_options = True
            continue
        if in_options and line.startswith("╰"):
            break
        if in_options:
            match = _OPTION_ROW_FLAG.match(line)
            if match:
                flags.append(match.group(1))
    return flags


def _primary_option_names(parameters: list[inspect.Parameter]) -> list[str]:
    names: list[str] = []
    for parameter in parameters:
        cli_names = _option_cli_names(parameter)
        if cli_names:
            names.append(cli_names[0])
    return names


def _click_command(name: str) -> object:
    command = get_command(app).commands[name]
    return command


def test_plan_command_def_does_not_handwrite_common_flags() -> None:
    leftover = _declared_parameter_names(plan_command) & _COMMON_FLAG_PARAM_NAMES
    assert leftover == frozenset()


def test_chat_command_def_does_not_handwrite_common_flags() -> None:
    leftover = _declared_parameter_names(chat_command) & _COMMON_FLAG_PARAM_NAMES
    assert leftover == frozenset()


def test_plan_typer_parameters_come_from_the_shared_factories() -> None:
    expected = [parameter.name for parameter in _plan_unique_parameters()]
    expected.extend(parameter.name for parameter in _common_run_parameters())
    assert list(inspect.signature(plan_command).parameters) == expected


def test_chat_typer_parameters_come_from_common_factory_plus_resume_session() -> None:
    expected = [
        "ctx",
        *(parameter.name for parameter in _common_run_parameters()),
        *(parameter.name for parameter in _chat_unique_parameters()),
    ]
    assert list(inspect.signature(chat_command).parameters) == expected


def _assert_help_lists_factory_flags_once(
    command: str,
    parameters: list[inspect.Parameter],
    help_text: str,
) -> None:
    listed = _option_block_flags(help_text)
    expected = _primary_option_names(parameters)
    assert expected, f"{command} factories must declare CLI flags"
    for flag in expected:
        assert listed.count(flag) == 1, f"{command} --help should list {flag} once, got {listed}"
    extras = [flag for flag in listed if flag not in expected and flag != "--help"]
    assert extras == [], f"{command} --help listed unexpected flags: {extras}"
    registered = {param.name: param.help for param in _click_command(command).params}
    for parameter in parameters:
        help_msg = getattr(parameter.default, "help", None)
        if help_msg:
            assert registered.get(parameter.name) == help_msg


def test_plan_help_lists_each_factory_flag_once() -> None:
    result = runner.invoke(app, ["plan", "--help"])
    assert result.exit_code == 0, result.output
    _assert_help_lists_factory_flags_once(
        "plan",
        [*_plan_unique_parameters(), *_common_run_parameters()],
        result.output,
    )


def test_chat_help_lists_each_factory_flag_once() -> None:
    result = runner.invoke(app, ["chat", "--help"])
    assert result.exit_code == 0, result.output
    _assert_help_lists_factory_flags_once(
        "chat",
        [*_common_run_parameters(), *_chat_unique_parameters()],
        result.output,
    )


def _plan_json(*, skill: str) -> str:
    return json.dumps(
        {
            "thought": "demo analysis",
            "trajectory": "demo.dcd",
            "topology": "demo.psf",
            "steps": [
                {
                    "skill": skill,
                    "params": {"demo": True},
                    "rationale": "user asked for it",
                }
            ],
        }
    )


def test_chat_resume_flag_reloads_session_like_resume_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("GMXA_RUN_ROOT", str(tmp_path / "runs"))
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    responses = iter([_plan_json(skill="rmsd"), _plan_json(skill="rmsf")])
    monkeypatch.setattr("gmx_agent.cli.chat.generate", lambda _prompt, **_kw: next(responses))

    first = runner.invoke(app, ["chat"], input="analyze RMSD\nexit\n")
    assert first.exit_code == 0, first.output
    run_dirs = list((tmp_path / "runs").iterdir())
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]

    second = runner.invoke(
        app,
        ["chat", "--resume", str(run_dir)],
        input="status\nnow also compute RMSF\nexit\n",
    )
    assert second.exit_code == 0, second.output
    assert "completed analyses: rmsd" in second.output
    assert "rmsf: ok" in second.output


def test_chat_resume_and_resume_session_are_mutually_exclusive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("gmx_agent.cli.chat.is_llm_available", lambda _settings: True)
    result = runner.invoke(
        app,
        ["chat", "--resume", str(tmp_path), "--resume-session", str(tmp_path)],
    )
    assert result.exit_code != 0
    assert isinstance(result.exception, UserInputError)
    assert "only one of --resume and --resume-session" in str(result.exception)
