"""Process-boundary tests for the boundary guard script.

Each test invokes the guard as a subprocess against a fixture directory and
asserts on its exit code and reported violations, never on its internals.
"""

import subprocess
import sys
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
GUARD_SCRIPT = Path(__file__).parent.parent / "boundary_guard.py"
REPO_ROOT = Path(__file__).parent.parent.parent


def run_guard(*paths: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GUARD_SCRIPT), *(str(p) for p in paths)],
        capture_output=True,
        text=True,
    )


def test_flags_shell_true() -> None:
    fixture = FIXTURES / "violating_shell"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:5" in result.stdout
    assert "shell=True" in result.stdout or "shell_true" in result.stdout.lower()


def test_passes_on_clean_fixture() -> None:
    fixture = FIXTURES / "clean"
    result = run_guard(fixture)

    assert result.returncode == 0


def test_flags_direct_env_var_read() -> None:
    fixture = FIXTURES / "violating_env"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:5" in result.stdout


def test_allows_env_var_read_inside_config_module() -> None:
    fixture = FIXTURES / "violating_env_exempt"
    result = run_guard(fixture)

    assert result.returncode == 0


def test_flags_absolute_path_literal() -> None:
    fixture = FIXTURES / "violating_abspath"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:5" in result.stdout


def test_flags_web_framework_import_in_source() -> None:
    fixture = FIXTURES / "violating_framework_source"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:1" in result.stdout


def test_flags_web_framework_in_dependency_declarations() -> None:
    fixture = FIXTURES / "violating_framework_deps" / "pyproject.toml"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "fastapi" in result.stdout.lower()


def test_passes_on_the_real_repository_source_and_tests() -> None:
    """The guard must be clean against the actual, non-fixture src/ and
    tests/ trees, whatever their current contents (ticket 01 skeleton today,
    real application code once ticket 03 lands).
    """
    result = run_guard(REPO_ROOT / "src", REPO_ROOT / "tests")

    assert result.returncode == 0, result.stdout


def test_ignores_scratch_and_docs_directories() -> None:
    """Ticket markdown under .scratch/ documents these very rules in prose
    and code fences (shell=True, absolute paths, framework names) and must
    not be scanned.
    """
    result = run_guard(REPO_ROOT / ".scratch")

    assert result.returncode == 0, result.stdout
