"""Rich console plain-text behavior when output is not a terminal."""

from __future__ import annotations

import io

from rich.console import Console


def test_console_without_terminal_emits_no_ansi_escape_sequences() -> None:
    buffer = io.StringIO()
    console = Console(file=buffer, force_terminal=False)
    console.print("[red]test[/red]")
    assert "\x1b[" not in buffer.getvalue()
