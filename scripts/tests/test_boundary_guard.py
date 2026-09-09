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


def run_guard(*paths: Path, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GUARD_SCRIPT), *(str(p) for p in paths)],
        capture_output=True,
        text=True,
        cwd=cwd,
    )


def test_flags_shell_true() -> None:
    fixture = FIXTURES / "violating_shell"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:5" in result.stdout
    assert "[shell-true]" in result.stdout


def test_flags_shell_true_evasions_via_bool_int_and_variable() -> None:
    """shell=bool(x), shell=1, and shell=some_variable (via a from-import
    of subprocess.run) are all non-literal-False and must be caught by AST
    analysis, since substring matching on 'shell=True' misses them all."""
    fixture = FIXTURES / "violating_shell_evasive"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:6" in result.stdout
    assert "bad.py:7" in result.stdout
    assert "bad.py:8" in result.stdout


def test_allows_shell_false_literal() -> None:
    fixture = FIXTURES / "clean_shell_false"
    result = run_guard(fixture)

    assert result.returncode == 0


def test_passes_on_clean_fixture() -> None:
    fixture = FIXTURES / "clean"
    result = run_guard(fixture)

    assert result.returncode == 0


def test_flags_direct_env_var_read() -> None:
    fixture = FIXTURES / "violating_env"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:5" in result.stdout


def test_flags_env_var_read_evasions_via_from_import_and_module_alias() -> None:
    """from os import getenv (bare call), from os import environ (bare
    subscript), and import os as _os (aliased attribute access) must all
    be caught, since substring matching on 'os.getenv(' / 'os.environ'
    misses every one of them."""
    fixture = FIXTURES / "violating_env_evasive"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:6" in result.stdout
    assert "bad.py:7" in result.stdout
    assert "bad.py:8" in result.stdout


def test_allows_env_var_read_inside_config_module() -> None:
    fixture = FIXTURES / "violating_env_exempt"
    result = run_guard(fixture)

    assert result.returncode == 0


def test_flags_absolute_path_literal() -> None:
    fixture = FIXTURES / "violating_abspath"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:5" in result.stdout


def test_flags_single_segment_absolute_path_literal() -> None:
    """'/tmp', '/data', '/home' etc. must be flagged; the old >=2-segment
    rule silently let these through even though they're among the most
    common accidental hardcoded paths."""
    fixture = FIXTURES / "violating_abspath_single_segment"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:2" in result.stdout


def test_flags_absolute_path_literal_inside_fstring() -> None:
    fixture = FIXTURES / "violating_abspath_fstring"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:2" in result.stdout


def test_allows_url_scheme_relative_url_join_separator_mime_and_regex() -> None:
    """Strings that start with '/' but are not filesystem paths must not
    be flagged: a URL with a scheme, a scheme-relative URL, a bare '/'
    used as a join separator, a MIME type, and a regex pattern whose
    segments contain non-path characters."""
    fixture = FIXTURES / "clean_abspath_lookalikes"
    result = run_guard(fixture)

    assert result.returncode == 0, result.stdout


def test_flags_web_framework_import_in_source() -> None:
    fixture = FIXTURES / "violating_framework_source"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:1" in result.stdout


def test_flags_web_framework_dynamic_import() -> None:
    """importlib.import_module('gradio') and a bare import_module(...)
    call (from a from-import) both dodge static import detection and
    must be caught separately."""
    fixture = FIXTURES / "violating_framework_dynamic_import"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:6" in result.stdout
    assert "bad.py:7" in result.stdout


def test_flags_web_framework_in_dependency_declarations() -> None:
    fixture = FIXTURES / "violating_framework_deps" / "pyproject.toml"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "pyproject.toml:6" in result.stdout
    assert "fastapi" in result.stdout.lower()


def test_flags_web_framework_in_uv_dev_dependencies() -> None:
    fixture = FIXTURES / "violating_framework_deps_uv" / "pyproject.toml"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "pyproject.toml:9" in result.stdout
    assert "streamlit" in result.stdout.lower()


def test_flags_web_framework_in_poetry_dependencies() -> None:
    fixture = FIXTURES / "violating_framework_deps_poetry" / "pyproject.toml"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "pyproject.toml:7" in result.stdout
    assert "flask" in result.stdout.lower()


def test_allows_web_framework_in_mcp_optional_extra() -> None:
    fixture = FIXTURES / "allowed_framework_deps_mcp_extra" / "pyproject.toml"
    result = run_guard(fixture)

    assert result.returncode == 0, result.stdout


def test_flags_web_framework_in_main_dependencies_including_mcp() -> None:
    fixture = FIXTURES / "violating_framework_deps_mcp_main" / "pyproject.toml"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "mcp" in result.stdout.lower()


def test_flags_web_framework_import_in_core() -> None:
    fixture = FIXTURES / "violating_framework_core_import"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "[web-framework]" in result.stdout
    assert "fastapi" in result.stdout.lower()


def test_allows_web_framework_import_under_mcp_package() -> None:
    fixture = FIXTURES / "allowed_framework_mcp_import"
    result = run_guard(fixture)

    assert result.returncode == 0, result.stdout


def test_flags_domain_layer_importing_mcp_package() -> None:
    fixture = FIXTURES / "violating_domain_imports_mcp"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "[domain-imports-mcp]" in result.stdout


def test_flags_file_with_syntax_error_instead_of_silently_skipping_it() -> None:
    """A file that fails to parse must fail the guard and name the file,
    not be silently skipped -- letting every other rule bypass it too."""
    fixture = FIXTURES / "violating_syntax_error"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py" in result.stdout
    assert "[syntax-error]" in result.stdout


def test_scans_nested_directory_that_happens_to_be_named_docs() -> None:
    """A src/gmx_agent/docs/ package (nested, not the repo-root docs/)
    must still be scanned; exclusion is anchored to the top-level
    directory relative to the invocation root, not to any path segment."""
    fixture = FIXTURES / "nested_docs_dir"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "bad.py:5" in result.stdout


def test_excludes_true_top_level_docs_directory() -> None:
    """The real repo-root docs/ (here simulated by invoking with cwd set
    to the fixture root, mirroring how CI invokes the guard from the repo
    root with 'docs' as a bare top-level argument) must still be excluded."""
    fixture_root = FIXTURES / "top_level_docs_anchor_check"
    result = run_guard(Path("docs"), Path("src"), cwd=fixture_root)

    assert result.returncode == 0, result.stdout


def test_flags_core_importing_cli() -> None:
    fixture = FIXTURES / "violating_core_imports_cli"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "[core-imports-cli]" in result.stdout
    assert "bad.py" in result.stdout


def test_flags_domain_layer_importing_llm_package() -> None:
    fixture = FIXTURES / "violating_domain_imports_llm"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "[domain-imports-llm]" in result.stdout
    assert "core/bad.py" in result.stdout.replace("\\", "/")
    assert "skills/bad.py" in result.stdout.replace("\\", "/")
    assert "backends/bad.py" in result.stdout.replace("\\", "/")


def test_flags_function_local_llm_import_in_core() -> None:
    fixture = FIXTURES / "violating_domain_imports_llm_lazy"
    result = run_guard(fixture)

    assert result.returncode == 1
    assert "[domain-imports-llm]" in result.stdout
    assert "bad.py" in result.stdout


def test_passes_on_the_real_repository_source_and_tests() -> None:
    """The guard must be clean against the actual, non-fixture src/, tests/,
    and scripts/ trees (intentional violating fixtures under
    scripts/tests/fixtures are skipped when walking scripts/).
    """
    result = run_guard(
        REPO_ROOT / "src",
        REPO_ROOT / "tests",
        REPO_ROOT / "scripts",
        REPO_ROOT / "pyproject.toml",
    )

    assert result.returncode == 0, result.stdout


def test_ignores_scratch_and_docs_directories() -> None:
    """Ticket markdown under .scratch/ documents these very rules in prose
    and code fences (shell=True, absolute paths, framework names) and must
    not be scanned.
    """
    result = run_guard(REPO_ROOT / ".scratch")

    assert result.returncode == 0, result.stdout
