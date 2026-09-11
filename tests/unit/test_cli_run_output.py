"""Public CLI run-output helpers are exported without a private prefix."""

from __future__ import annotations

import gmx_agent.cli.run_output as run_output

_PUBLIC_NAMES = (
    "RunOutputFormat",
    "announce_interrupted",
    "emit_tool_result_json",
    "emit_tool_result_json_from_run_dir",
    "json_output_mode",
    "print_result",
    "status_console",
    "status_spinner_enabled",
    "summarize_and_exit",
)

_MODULE_PRIVATES = ("_console", "_emit_json_output", "_rich_terminal_output")


def test_run_output_public_exports_have_no_private_prefix() -> None:
    from gmx_agent.cli.run_output import emit_tool_result_json

    assert emit_tool_result_json is run_output.emit_tool_result_json
    assert list(run_output.__all__) == list(_PUBLIC_NAMES)
    for name in _PUBLIC_NAMES:
        assert hasattr(run_output, name)


def test_run_output_keeps_true_module_privates_unexported() -> None:
    for name in _MODULE_PRIVATES:
        assert name not in run_output.__all__
        assert hasattr(run_output, name)
