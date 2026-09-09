#!/usr/bin/env python3
"""Boundary guard: fail CI when source code crosses one of the project's
hard boundaries (shelling out unsafely, reading env vars outside the config
module, hardcoding absolute paths, depending on a web framework, or
domain layers importing the optional LLM package).

Run directly against a set of paths (files or directories), invoked with
the current working directory set to the repository root:

    python scripts/boundary_guard.py src tests scripts pyproject.toml

Exits 0 with no output when clean, exits 1 and prints one
`path:line: [rule] message` line per violation otherwise.

All checks are AST-driven rather than substring/regex scans, specifically
so that renaming an import, aliasing a module, or wrapping a literal in an
f-string does not let a violation slip past the guard. See each check
function's docstring for exactly what it resolves.

This script's own source necessarily contains the patterns it searches for
(as string literals), so it always excludes itself from its own scan.
Web-framework imports and dependencies are a layered allow-list, not a
blanket ban: `gmx_agent/mcp/` and `gmx_agent/api/` may import them, and
`project.optional-dependencies` extras named `mcp` or `api` may declare
them. `project.dependencies` (the zero-extra runtime) stays forbidden.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORBIDDEN_FRAMEWORKS = ("gradio", "streamlit", "fastapi", "flask")
# MCP SDK and the HTTP stack it typically pulls in. Forbidden in core/skills/
# backends (and every other package except gmx_agent/mcp and gmx_agent/api).
FORBIDDEN_IN_CORE_FRAMEWORKS = FORBIDDEN_FRAMEWORKS + ("mcp", "starlette", "uvicorn")
ALLOWED_WEB_FRAMEWORK_PACKAGES = frozenset({"mcp", "api"})
ALLOWED_WEB_FRAMEWORK_EXTRAS = frozenset({"mcp", "api"})
SUBPROCESS_CALL_NAMES = {
    "run",
    "Popen",
    "call",
    "check_call",
    "check_output",
    "getoutput",
    "getstatusoutput",
}
ENV_READ_ATTRS = {"getenv", "environ", "environb", "getenvb"}

# Directories that hold ticket markdown, planning docs, and local notes.
# These describe the boundary rules in prose/code fences and would trip a
# naive scan; they are never part of shipped source and are always excluded.
# Anchored to the top level of the invocation root (see _is_excluded) so a
# nested package that happens to be named e.g. "docs" is still scanned.
ROOT_EXCLUDED_DIR_NAMES = {".scratch", "docs", ".local-docs"}
# Tooling/VCS artifacts that are excluded no matter how deep they appear
# (every package can have its own __pycache__, for instance).
ANYWHERE_EXCLUDED_DIR_NAMES = {".git", ".venv", "__pycache__"}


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
    if any(part in ANYWHERE_EXCLUDED_DIR_NAMES for part in path.parts):
        return True
    # The guard is always invoked with cwd == repository root (see the CI
    # workflow), so a path's first component relative to cwd tells us
    # whether it sits directly under one of the excluded root directories,
    # as opposed to merely containing a same-named directory deeper down.
    try:
        rel = path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        rel = path
    return bool(rel.parts) and rel.parts[0] in ROOT_EXCLUDED_DIR_NAMES


def _is_guard_self_test_fixture(path: Path) -> bool:
    """True for files under scripts/tests/fixtures relative to the repo cwd.

    Those trees exist to *contain* violations. Walking ``scripts/`` as a
    directory must skip them; passing a fixture directory itself as an
    explicit argument (the self-tests) must still scan it.
    """
    try:
        rel = path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        return False
    return rel.parts[:3] == ("scripts", "tests", "fixtures")


def _iter_python_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            if _is_guard_self_test_fixture(path):
                files.extend(p for p in sorted(path.rglob("*.py")) if not _is_excluded(p))
            else:
                files.extend(
                    p
                    for p in sorted(path.rglob("*.py"))
                    if not _is_excluded(p) and not _is_guard_self_test_fixture(p)
                )
        elif path.suffix == ".py" and not _is_excluded(path):
            files.append(path)
    return files


def _iter_toml_files(paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            if _is_guard_self_test_fixture(path):
                files.extend(p for p in sorted(path.rglob("*.toml")) if not _is_excluded(p))
            else:
                files.extend(
                    p
                    for p in sorted(path.rglob("*.toml"))
                    if not _is_excluded(p) and not _is_guard_self_test_fixture(p)
                )
        elif path.suffix == ".toml" and not _is_excluded(path):
            files.append(path)
    return files


def _safe_parse(file: Path) -> ast.Module | None:
    try:
        return ast.parse(file.read_text(), filename=str(file))
    except SyntaxError:
        return None


def check_syntax_errors(files: list[Path]) -> list[Violation]:
    """Flag any file that fails to parse. A file too broken to parse cannot
    be checked by any of the other rules either -- silently skipping it (the
    old behaviour of every `_safe_parse(file) is None: continue` call site)
    would let it bypass all four architectural checks at once. Reported
    separately from the per-rule checks below because it is the one failure
    mode that means "this file couldn't be analyzed" rather than "this file
    was analyzed and found to violate rule X".
    """
    violations = []
    for file in files:
        try:
            ast.parse(file.read_text(), filename=str(file))
        except SyntaxError as exc:
            violations.append(
                Violation(
                    file,
                    exc.lineno or 1,
                    "syntax-error",
                    f"file could not be parsed and was not checked against any rule: {exc.msg}",
                )
            )
    return violations


# --- import-alias resolution -------------------------------------------------
#
# A module can be reached under any name a contributor chooses: `import os`,
# `import os as _os`, `from os import getenv`, `from os import getenv as g`.
# Rather than special-case every rule, each check collects the bindings once
# per file and asks "does this expression resolve to module.attr?" via
# _resolves_to, regardless of which import shape was used to reach it.


@dataclass(frozen=True)
class ImportBindings:
    # local name -> dotted module path, e.g. {"_os": "os", "sp": "subprocess"}
    module_aliases: dict[str, str] = field(default_factory=dict)
    # local name -> (module, original attr name), e.g. {"ge": ("os", "getenv")}
    attr_aliases: dict[str, tuple[str, str]] = field(default_factory=dict)


def _collect_import_bindings(tree: ast.Module) -> ImportBindings:
    module_aliases: dict[str, str] = {}
    attr_aliases: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                module_aliases[local] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                local = alias.asname or alias.name
                attr_aliases[local] = (node.module, alias.name)
    return ImportBindings(module_aliases, attr_aliases)


def _resolves_to(
    node: ast.expr, bindings: ImportBindings, module: str, attrs: set[str]
) -> str | None:
    """Return the resolved attr name if `node` is an access of `module.attr`
    for one of `attrs`, however it was imported or aliased; else None."""
    if (
        isinstance(node, ast.Attribute)
        and node.attr in attrs
        and isinstance(node.value, ast.Name)
        and bindings.module_aliases.get(node.value.id) == module
    ):
        return node.attr
    if isinstance(node, ast.Name):
        binding = bindings.attr_aliases.get(node.id)
        if binding and binding[0] == module and binding[1] in attrs:
            return binding[1]
    return None


# --- rule 1: shell=True (and any other non-literal-False shell=) -----------


def _is_literal_false(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is False


def check_shell_true(files: list[Path]) -> list[Violation]:
    """Flag any call resolving to subprocess.{run,Popen,call,...} whose
    `shell=` keyword argument is not the literal `False`. A non-literal
    value (a variable, bool(x), 1, ...) is exactly the dangerous case: the
    caller can't prove at review time that it won't be True at runtime, so
    it is treated the same as an explicit shell=True.
    """
    violations = []
    for file in files:
        tree = _safe_parse(file)
        if tree is None:
            continue
        bindings = _collect_import_bindings(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            attr = _resolves_to(node.func, bindings, "subprocess", SUBPROCESS_CALL_NAMES)
            if attr is None:
                continue
            for kw in node.keywords:
                if kw.arg == "shell" and not _is_literal_false(kw.value):
                    violations.append(
                        Violation(
                            file,
                            node.lineno,
                            "shell-true",
                            f"subprocess.{attr}(..., shell=...) with a non-literal-False "
                            "value is forbidden; use an argv list instead",
                        )
                    )
    return violations


# --- rule 2: direct environment-variable reads outside the config module ----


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
    """Flag any access resolving to os.getenv/os.environ/os.getenvb/
    os.environb, regardless of how it's reached: `os.getenv(...)`,
    `import os as _os; _os.environ[...]`, `from os import getenv; getenv(...)`,
    `from os import environ; environ["X"]`, etc.
    """
    violations = []
    for file in files:
        if _is_config_module(file):
            continue
        tree = _safe_parse(file)
        if tree is None:
            continue
        bindings = _collect_import_bindings(tree)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Attribute, ast.Name)):
                continue
            attr = _resolves_to(node, bindings, "os", ENV_READ_ATTRS)
            if attr is not None:
                violations.append(
                    Violation(
                        file,
                        node.lineno,
                        "direct-env-read",
                        f"direct access to os.{attr}; read env vars via the config module instead",
                    )
                )
    return violations


# --- rule 3: hardcoded absolute-path literals -------------------------------

# A path segment made only of word characters, dots, and hyphens. Real
# filesystem path components look like this; regex metacharacters
# (^ $ ( ) [ ] { } | * + ? \) or whitespace inside a segment mean the string
# is far more likely a regex pattern or something else than a literal path.
_PATH_LIKE_SEGMENT = re.compile(r"^[\w.\-]*$")


def _looks_like_absolute_path(value: str) -> bool:
    """A string constant is treated as a hardcoded absolute path when it
    starts with exactly one '/' and every '/'-separated segment looks like
    a plausible path component. This deliberately does NOT flag:
      - a bare '/' (or '///') used as a join separator - no non-empty segment
      - a scheme-relative URL like '//cdn.example.com/lib.js' - starts with '//'
      - a URL with a scheme like 'https://example.com/path' - doesn't start with '/'
      - a MIME type like 'application/json' - doesn't start with '/'
      - a regex pattern like '/^[0-9]+$/' - its segment contains regex
        metacharacters, which _PATH_LIKE_SEGMENT rejects
    """
    if not value.startswith("/") or value.startswith("//"):
        return False
    segments = value.split("/")[1:]
    if not any(segments):
        return False
    return all(_PATH_LIKE_SEGMENT.match(seg) for seg in segments)


def check_absolute_path_literals(files: list[Path]) -> list[Violation]:
    """Flag string constants that look like absolute paths, including
    inside f-strings: `ast.walk` already descends into `ast.JoinedStr.values`
    and yields their literal `ast.Constant` fragments like any other node,
    so `f"/var/data/{name}"` is caught via the same Constant check as a
    plain string literal.
    """
    violations = []
    for file in files:
        tree = _safe_parse(file)
        if tree is None:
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


# --- rule 4: web frameworks, layered rather than a blanket ban ------------
#
# Imports of web frameworks (and the MCP SDK / starlette / uvicorn) are
# allowed only under gmx_agent/mcp/ and gmx_agent/api/. They remain
# forbidden in core/, skills/, backends/, and everywhere else.
#
# Dependencies stay forbidden in the zero-extra runtime
# (`project.dependencies` and every non-layered table). They are allowed
# in `project.optional-dependencies` extras named `mcp` or `api`.


def _is_web_framework_allowed_package(path: Path) -> bool:
    parts = path.parts
    return any(
        parts[i] == "gmx_agent"
        and i + 1 < len(parts)
        and parts[i + 1] in ALLOWED_WEB_FRAMEWORK_PACKAGES
        for i in range(len(parts) - 1)
    )


def _matches_forbidden_framework(dep: str, frameworks: tuple[str, ...]) -> str | None:
    dep_lower = dep.lower()
    for framework in frameworks:
        if dep_lower.startswith(framework):
            return framework
    return None


def check_web_framework_imports(files: list[Path]) -> list[Violation]:
    """Flag `import gradio`/`from fastapi import X`-style static imports,
    and `importlib.import_module("streamlit")`-style dynamic imports
    (however `importlib`/`import_module` itself was imported or aliased).
    Allowed only under `gmx_agent/mcp/` and `gmx_agent/api/`.
    """
    violations = []
    for file in files:
        if _is_web_framework_allowed_package(file):
            continue
        tree = _safe_parse(file)
        if tree is None:
            continue
        bindings = _collect_import_bindings(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name.split(".")[0]
                    if name.lower() in FORBIDDEN_IN_CORE_FRAMEWORKS:
                        violations.append(
                            Violation(
                                file,
                                node.lineno,
                                "web-framework",
                                f"forbidden web framework import '{name}'",
                            )
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                name = node.module.split(".")[0]
                if name.lower() in FORBIDDEN_IN_CORE_FRAMEWORKS:
                    violations.append(
                        Violation(
                            file,
                            node.lineno,
                            "web-framework",
                            f"forbidden web framework import '{name}'",
                        )
                    )
            elif isinstance(node, ast.Call):
                attr = _resolves_to(node.func, bindings, "importlib", {"import_module"})
                if attr is None:
                    continue
                arg = node.args[0] if node.args else None
                if arg is None:
                    arg = next((kw.value for kw in node.keywords if kw.arg == "name"), None)
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    name = arg.value.split(".")[0]
                    if name.lower() in FORBIDDEN_IN_CORE_FRAMEWORKS:
                        violations.append(
                            Violation(
                                file,
                                node.lineno,
                                "web-framework",
                                f"forbidden dynamic import of '{arg.value}'",
                            )
                        )
    return violations


@dataclass(frozen=True)
class DependencyTable:
    """One place a project can declare dependencies. `path` navigates the
    parsed TOML dict; `kind` says how to read dependency name strings out
    of whatever lives at that path. Adding support for another tool's
    dependency table is a one-line addition to DEPENDENCY_TABLES below.
    """

    path: tuple[str, ...]
    kind: str  # "list" | "dict-of-lists" | "table-keys"


DEPENDENCY_TABLES: tuple[DependencyTable, ...] = (
    DependencyTable(("project", "dependencies"), "list"),
    DependencyTable(("dependency-groups",), "dict-of-lists"),
    DependencyTable(("tool", "uv", "dev-dependencies"), "list"),
    DependencyTable(("tool", "poetry", "dependencies"), "table-keys"),
)


def _get_nested(data: dict[str, Any], path: tuple[str, ...]) -> object | None:
    node: object = data
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _extract_dependency_names(data: dict[str, Any], table: DependencyTable) -> list[str]:
    node = _get_nested(data, table.path)
    if node is None:
        return []
    if table.kind == "list":
        return [str(d) for d in node] if isinstance(node, list) else []
    if table.kind == "dict-of-lists":
        names: list[str] = []
        if isinstance(node, dict):
            for deps in node.values():
                if isinstance(deps, list):
                    names.extend(str(d) for d in deps)
        return names
    if table.kind == "table-keys":
        # Poetry-style tables map package name -> version constraint
        # directly, e.g. {"fastapi": "^0.111"}; the key IS the dependency.
        return [str(k) for k in node] if isinstance(node, dict) else []
    return []


def _find_line_for_dependency(file: Path, dep_string: str) -> int:
    for lineno, line in enumerate(file.read_text().splitlines(), start=1):
        if dep_string in line:
            return lineno
    return 1


def _flag_forbidden_dependency(
    file: Path, dep: str, frameworks: tuple[str, ...]
) -> Violation | None:
    matched = _matches_forbidden_framework(dep, frameworks)
    if matched is None:
        return None
    return Violation(
        file,
        _find_line_for_dependency(file, dep),
        "web-framework",
        f"forbidden web framework dependency '{dep}'",
    )


def check_web_framework_dependencies(toml_files: list[Path]) -> list[Violation]:
    violations = []
    for file in toml_files:
        try:
            data = tomllib.loads(file.read_text())
        except tomllib.TOMLDecodeError:
            continue
        for table in DEPENDENCY_TABLES:
            for dep in _extract_dependency_names(data, table):
                flagged = _flag_forbidden_dependency(file, dep, FORBIDDEN_IN_CORE_FRAMEWORKS)
                if flagged is not None:
                    violations.append(flagged)
        optional = _get_nested(data, ("project", "optional-dependencies"))
        if isinstance(optional, dict):
            for extra, deps in optional.items():
                if extra in ALLOWED_WEB_FRAMEWORK_EXTRAS:
                    continue
                if not isinstance(deps, list):
                    continue
                for dep in deps:
                    flagged = _flag_forbidden_dependency(
                        file, str(dep), FORBIDDEN_IN_CORE_FRAMEWORKS
                    )
                    if flagged is not None:
                        violations.append(flagged)
    return violations


def _is_core_package_file(path: Path) -> bool:
    parts = path.parts
    return any(
        parts[i] == "gmx_agent" and i + 1 < len(parts) and parts[i + 1] == "core"
        for i in range(len(parts) - 1)
    )


def _import_targets_cli(module: str | None) -> bool:
    if module is None:
        return False
    return module == "gmx_agent.cli" or module.startswith("gmx_agent.cli.")


def _import_targets_mcp_package(module: str | None) -> bool:
    if module is None:
        return False
    return module == "gmx_agent.mcp" or module.startswith("gmx_agent.mcp.")


def _is_domain_package_file(path: Path) -> bool:
    parts = path.parts
    return any(
        parts[i] == "gmx_agent"
        and i + 1 < len(parts)
        and parts[i + 1] in {"core", "skills", "backends"}
        for i in range(len(parts) - 1)
    )


def check_domain_does_not_import_mcp(files: list[Path]) -> list[Violation]:
    """`core/`, `skills/`, and `backends/` must not import `gmx_agent.mcp`."""
    violations = []
    for file in files:
        if not _is_domain_package_file(file):
            continue
        tree = _safe_parse(file)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _import_targets_mcp_package(alias.name):
                        violations.append(
                            Violation(
                                file,
                                node.lineno,
                                "domain-imports-mcp",
                                f"domain layer must not import {alias.name!r}",
                            )
                        )
            elif isinstance(node, ast.ImportFrom) and _import_targets_mcp_package(node.module):
                violations.append(
                    Violation(
                        file,
                        node.lineno,
                        "domain-imports-mcp",
                        f"domain layer must not import {node.module!r}",
                    )
                )
    return violations


def check_core_does_not_import_cli(files: list[Path]) -> list[Violation]:
    """`gmx_agent.core` is the domain layer: it must not import `gmx_agent.cli`."""
    violations = []
    for file in files:
        if not _is_core_package_file(file):
            continue
        tree = _safe_parse(file)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _import_targets_cli(alias.name):
                        violations.append(
                            Violation(
                                file,
                                node.lineno,
                                "core-imports-cli",
                                f"core/ must not import {alias.name!r}",
                            )
                        )
            elif isinstance(node, ast.ImportFrom) and _import_targets_cli(node.module):
                violations.append(
                    Violation(
                        file,
                        node.lineno,
                        "core-imports-cli",
                        f"core/ must not import {node.module!r}",
                    )
                )
    return violations


def _import_targets_llm(module: str | None) -> bool:
    if module is None:
        return False
    return module == "gmx_agent.llm" or module.startswith("gmx_agent.llm.")


def check_core_imports_llm(files: list[Path]) -> list[Violation]:
    """`core/`, `skills/`, and `backends/` must not import `gmx_agent.llm`.

    Language models are optional orchestration. Function-local imports are
    still flagged: a static AST walk sees `ImportFrom` inside `FunctionDef`.
    """
    violations = []
    for file in files:
        if not _is_domain_package_file(file):
            continue
        tree = _safe_parse(file)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _import_targets_llm(alias.name):
                        violations.append(
                            Violation(
                                file,
                                node.lineno,
                                "domain-imports-llm",
                                f"domain layer must not import {alias.name!r}",
                            )
                        )
            elif isinstance(node, ast.ImportFrom) and _import_targets_llm(node.module):
                violations.append(
                    Violation(
                        file,
                        node.lineno,
                        "domain-imports-llm",
                        f"domain layer must not import {node.module!r}",
                    )
                )
    return violations


def run_checks(paths: list[Path]) -> list[Violation]:
    files = _iter_python_files(paths)
    toml_files = _iter_toml_files(paths)
    violations: list[Violation] = []
    violations.extend(check_syntax_errors(files))
    violations.extend(check_shell_true(files))
    violations.extend(check_env_var_reads(files))
    violations.extend(check_absolute_path_literals(files))
    violations.extend(check_web_framework_imports(files))
    violations.extend(check_web_framework_dependencies(toml_files))
    violations.extend(check_core_does_not_import_cli(files))
    violations.extend(check_domain_does_not_import_mcp(files))
    violations.extend(check_core_imports_llm(files))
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
