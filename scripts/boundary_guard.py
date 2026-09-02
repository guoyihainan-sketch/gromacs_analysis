#!/usr/bin/env python3
"""Boundary guard: fail CI when source code crosses one of the project's
hard boundaries (shelling out unsafely, reading env vars outside the config
module, hardcoding absolute paths, or depending on a web framework).

Run directly against a set of paths (files or directories):

    python scripts/boundary_guard.py src tests pyproject.toml

Exits 0 with no output when clean, exits 1 and prints one
`path:line: [rule] message` line per violation otherwise.

This script's own source necessarily contains the patterns it searches for
(as string literals), so it always excludes itself from its own scan.
"""

from __future__ import annotations

import ast
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

FORBIDDEN_FRAMEWORKS = ("gradio", "streamlit", "fastapi", "flask")

# Directories that hold ticket markdown, planning docs, and local notes.
# These describe the boundary rules in prose/code fences and would trip a
# naive scan; they are never part of shipped source and are always excluded.
EXCLUDED_DIR_NAMES = {".scratch", "docs", ".local-docs", ".git", ".venv", "__pycache__"}


@dataclass(frozen=True)
class Violation:
    path: Path
    line: int
    rule: str
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.message}"


def _is_excluded(path: Path) -> bool:
    if path.resolve() == Path(__file__).resolve():
        return True
    return any(part in EXCLUDED_DIR_NAMES for part in path.parts)


def _iter_python_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(p for p in sorted(path.rglob("*.py")) if not _is_excluded(p))
        elif path.suffix == ".py" and not _is_excluded(path):
            files.append(path)
    return files


def check_shell_true(files: list[Path]) -> list[Violation]:
    violations = []
    for file in files:
        for lineno, line in enumerate(file.read_text().splitlines(), start=1):
            if "shell=True" in line.replace(" ", ""):
                violations.append(
                    Violation(
                        file,
                        lineno,
                        "shell-true",
                        "shell=True is forbidden; use an argv list instead",
                    )
                )
    return violations


def _is_config_module(path: Path) -> bool:
    """The dedicated config module (src/gmx_agent/config/...) is the one
    place allowed to read environment variables directly; everything else
    must go through it. The module doesn't exist yet (ticket 03 creates
    it), so this matches on path shape rather than a hardcoded file list.
    """
    parts = path.parts
    return any(
        parts[i] == "gmx_agent" and parts[i + 1] == "config"
        for i in range(len(parts) - 1)
        if parts[i] == "gmx_agent"
    )


def check_env_var_reads(files: list[Path]) -> list[Violation]:
    violations = []
    for file in files:
        if _is_config_module(file):
            continue
        for lineno, line in enumerate(file.read_text().splitlines(), start=1):
            if "os.getenv(" in line or "os.environ" in line:
                violations.append(
                    Violation(
                        file,
                        lineno,
                        "direct-env-read",
                        "read env vars via the config module, not os.getenv/os.environ directly",
                    )
                )
    return violations


def _looks_like_absolute_path(value: str) -> bool:
    """A string constant that looks like a hardcoded absolute filesystem
    path: starts with '/' and has at least one more path segment (so a
    lone '/' or a URL-scheme-relative string like '//host' doesn't count).
    """
    if not value.startswith("/") or value.startswith("//"):
        return False
    segments = [s for s in value.split("/") if s]
    return len(segments) >= 2


def check_absolute_path_literals(files: list[Path]) -> list[Violation]:
    violations = []
    for file in files:
        try:
            tree = ast.parse(file.read_text(), filename=str(file))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and _looks_like_absolute_path(node.value)
            ):
                violations.append(
                    Violation(
                        file,
                        node.lineno,
                        "absolute-path-literal",
                        f"hardcoded absolute path literal {node.value!r}; make it configurable",
                    )
                )
    return violations


def check_web_framework_imports(files: list[Path]) -> list[Violation]:
    violations = []
    for file in files:
        try:
            tree = ast.parse(file.read_text(), filename=str(file))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports = [(alias.name.split(".")[0], node.lineno) for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports = [(node.module.split(".")[0], node.lineno)]
            else:
                imports = []
            for name, lineno in imports:
                if name.lower() in FORBIDDEN_FRAMEWORKS:
                    violations.append(
                        Violation(
                            file,
                            lineno,
                            "web-framework",
                            f"forbidden web framework import '{name}'",
                        )
                    )
    return violations


def _iter_toml_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(p for p in sorted(path.rglob("*.toml")) if not _is_excluded(p))
        elif path.suffix == ".toml" and not _is_excluded(path):
            files.append(path)
    return files


def check_web_framework_dependencies(toml_files: list[Path]) -> list[Violation]:
    violations = []
    for file in toml_files:
        try:
            data = tomllib.loads(file.read_text())
        except tomllib.TOMLDecodeError:
            continue
        dep_lists = [data.get("project", {}).get("dependencies", [])]
        for group_deps in data.get("dependency-groups", {}).values():
            dep_lists.append(group_deps)
        for extra_deps in data.get("project", {}).get("optional-dependencies", {}).values():
            dep_lists.append(extra_deps)
        for deps in dep_lists:
            for dep in deps:
                dep_name = dep.lower()
                for framework in FORBIDDEN_FRAMEWORKS:
                    if dep_name.startswith(framework):
                        violations.append(
                            Violation(
                                file,
                                1,
                                "web-framework",
                                f"forbidden web framework dependency '{dep}'",
                            )
                        )
    return violations


def run_checks(paths: list[Path]) -> list[Violation]:
    files = _iter_python_files(paths)
    toml_files = _iter_toml_files(paths)
    violations: list[Violation] = []
    violations.extend(check_shell_true(files))
    violations.extend(check_env_var_reads(files))
    violations.extend(check_absolute_path_literals(files))
    violations.extend(check_web_framework_imports(files))
    violations.extend(check_web_framework_dependencies(toml_files))
    return violations


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv] or [Path("src"), Path("tests")]
    violations = run_checks(paths)
    for violation in violations:
        print(violation.format())
    if violations:
        print(f"{len(violations)} boundary violation(s) found.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
