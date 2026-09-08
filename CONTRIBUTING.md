# Contributing

Thanks for extending **gmx-agent**. This guide focuses on the most common contribution — **adding a new analysis skill** — and on how tests and CI are laid out so you can verify changes locally.

Design background: [ARCHITECTURE.md](ARCHITECTURE.md). Product scope: [docs/PRD.md](docs/PRD.md).

---

## Prerequisites

- Python **3.11** (see `.python-version`)
- [`uv`](https://docs.astral.sh/uv/) for installs and commands
- Clone this repo and run from its root:

```bash
uv sync --all-extras
```

No GROMACS or Ollama is required for default tests; `--demo` skills use the `MDAnalysisTests` bundled AdK trajectory.

---

## How to add a new analysis skill (three steps)

The walkthrough below adds **`end2end`**: per-frame distance between the first and last atom in an MDAnalysis selection (a minimal “end-to-end distance” metric). It uses **MDAnalysis directly inside the skill** (same pattern as `pca`), so you do not need a new `Backend.compute_*` method — and you should not edit any existing framework file.

### Step 1 — Create the skill directory and manifest

Create **one new directory** under `src/gmx_agent/skills/` with **three files**:

```
src/gmx_agent/skills/end2end/
├── __init__.py
├── skill.py
└── SKILL.md
```

**`src/gmx_agent/skills/end2end/__init__.py`**

```python
from gmx_agent.skills.end2end.skill import End2EndParams, End2EndSkill

__all__ = ["End2EndParams", "End2EndSkill"]
```

**`src/gmx_agent/skills/end2end/SKILL.md`** — YAML frontmatter **must** match the Python class attributes exactly (validated at every CLI startup):

```markdown
---
name: end2end
summary: End-to-end distance between first and last atom in the selection
requires: []
produces: [timeseries]
validation: integration-tested
---

# end2end

Computes the distance between the first and last atom in an MDAnalysis
selection for every frame (default: alpha carbons).
```

**Discovery is automatic.** `skills/discovery.py` imports every subpackage's `skill.py` at startup — you do not edit `registry.py`, `discovery.py`, or `cli/main.py`.

### Step 2 — Implement `Params`, hooks, and `run()`

**`src/gmx_agent/skills/end2end/skill.py`** — minimal contract:

```python
from __future__ import annotations

import statistics
import time
from pathlib import Path
from typing import ClassVar

import MDAnalysis as mda  # noqa: N813
import numpy as np
from pydantic import BaseModel, Field

from gmx_agent.core.artifact import InputFile, describe_input_file, write_json_artifact
from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import (
    Metric,
    MetricKind,
    PbcCheckInputs,
    Skill,
    SkillContext,
    SkillResult,
    SkillStatus,
)
from gmx_agent.core.units import angstrom_to_nm
from gmx_agent.skills.registry import register


class End2EndParams(BaseModel):
    trajectory: Path | None = Field(
        default=None,
        description="Trajectory path (e.g. .dcd). Required unless --demo is set.",
    )
    topology: Path | None = Field(
        default=None,
        description="Topology path (e.g. .psf). Required unless --demo is set.",
    )
    demo: bool = Field(
        default=False,
        description="Run against the bundled MDAnalysis AdK test trajectory.",
    )
    selection: str = Field(
        default="protein and name CA",
        description="MDAnalysis selection; first and last atom are the endpoints.",
    )


def _resolve_demo_files() -> tuple[Path, Path]:
    try:
        from MDAnalysis.tests.datafiles import DCD, PSF
    except ImportError as exc:
        raise UserInputError(
            "The --demo dataset requires MDAnalysisTests. Run "
            "`uv sync --all-extras`, or pass --trajectory and --topology."
        ) from exc
    return Path(PSF), Path(DCD)


def _resolve_input_paths(params: End2EndParams) -> tuple[Path, Path]:
    if params.demo:
        return _resolve_demo_files()
    if params.trajectory is None or params.topology is None:
        raise UserInputError("Both --trajectory and --topology are required unless --demo is set.")
    for label, path in (("topology", params.topology), ("trajectory", params.trajectory)):
        if not path.exists():
            raise UserInputError(f"{label} file not found: {path}")
    return params.topology, params.trajectory


@register
class End2EndSkill(Skill[End2EndParams]):
    name = "end2end"
    description = "End-to-end distance between first and last selected atom."
    requires: ClassVar[tuple[str, ...]] = ()
    produces = ("timeseries",)
    Params = End2EndParams
    required_capabilities = frozenset()
    calls_backend: ClassVar[bool] = False  # uses MDAnalysis directly, like pca
    supports_frame_parallel: ClassVar[bool] = False

    def describe_inputs(
        self, params: End2EndParams, *, strict_hash: bool = False
    ) -> list[InputFile]:
        topology, trajectory = _resolve_input_paths(params)
        return [
            describe_input_file(topology, strict_hash=strict_hash),
            describe_input_file(trajectory, strict_hash=strict_hash),
        ]

    def pbc_check_inputs(self, params: End2EndParams) -> PbcCheckInputs:
        topology, trajectory = _resolve_input_paths(params)
        return PbcCheckInputs(topology=topology, trajectory=trajectory, selection=params.selection)

    def run(self, ctx: SkillContext, params: End2EndParams) -> SkillResult:
        start = time.monotonic()
        topology, trajectory = _resolve_input_paths(params)
        universe = mda.Universe(str(topology), str(trajectory))
        atoms = universe.select_atoms(params.selection)
        if len(atoms) < 2:
            raise UserInputError(f"Selection '{params.selection}' matched fewer than two atoms.")
        first, last = atoms[0], atoms[-1]
        distances_nm: list[float] = []
        for _ts in universe.trajectory:
            delta = first.position - last.position
            distances_nm.append(angstrom_to_nm(float(np.linalg.norm(delta))))

        artifact = write_json_artifact(
            ctx.run_dir,
            kind="timeseries",
            producer=self.name,
            relative_path=Path("artifacts") / self.name / "end2end_timeseries.json",
            payload={"distance_nm": distances_nm},
            units="nm",
        )
        ctx.artifacts.add(artifact)
        return SkillResult(
            skill=self.name,
            status=SkillStatus.OK,
            metrics={
                "distance_mean": Metric(statistics.fmean(distances_nm), unit="nm"),
                "distance_max": Metric(max(distances_nm), unit="nm"),
                "distance_min": Metric(min(distances_nm), unit="nm"),
                "n_frames": Metric(float(len(distances_nm)), kind=MetricKind.COUNT),
            },
            duration_s=time.monotonic() - start,
            backend_used=ctx.backend.name,
            artifacts=[artifact],
            input_files=self.describe_inputs(params, strict_hash=ctx.strict_hash),
        )
```

#### When to override which hooks

| Hook | Override when |
|---|---|
| `describe_inputs()` | Your skill reads trajectory/topology files — needed for step fingerprints and `--resume`. |
| `pbc_check_inputs()` | Return `PbcCheckInputs(topology, trajectory, selection)` if **you** load trajectory data — `selection` being the group you actually analyse, so the centre-of-mass heuristic follows the same atoms and the span heuristic can fall back to their bounding box on a topology without usable bonds. Analysing the whole system is fine: pass `WHOLE_SYSTEM_SELECTION` and the span check groups atoms per molecule — but a whole-system selection has no bounding-box fallback, and whenever coverage is **< 1.0** the check is reported as limited (not only when molecules fail the identification gate). Give your `Params` a `selection` field and pass it if your skill can name one; a whole-system skill cannot, and its users have no way to ask for the fuller check short of supplying a `.tpr`. Return default `None` only when the skill **never** loads a trajectory and exclusively consumes upstream artifacts (then `requires` must be non-empty). |
| `calls_backend = False` | Your `run()` does not call `ctx.backend.compute_*` (direct MDAnalysis / NumPy, like `pca` and `fel`). |
| `supports_frame_parallel = False` | MDAnalysis cannot safely split your analysis across frames (`rmsf`, `pca`, `fel`). |

**Do not** call `ctx.backend.check_pbc()` inside `run()` — the orchestrator calls it once before every `run()` via `pbc_check_inputs()`.

**`produces`** lists **artifact kind names** (`timeseries`, `table`, `plot`, `pca_projection`, …), not metric names. See existing skills under `src/gmx_agent/skills/`.

If your analysis needs a **new backend capability**, you must extend `backends/base.py` and `backends/mdanalysis_backend.py` — that is a framework change and out of scope for the “zero framework edits” drill (ticket 31). Prefer reusing an existing `Backend.compute_*` (see `rmsf`) or direct MDAnalysis inside the skill when possible.

Reference implementations:

- Backend-backed: `src/gmx_agent/skills/rmsf/`
- Direct MDAnalysis: `src/gmx_agent/skills/pca/`
- Upstream-artifact consumer: `src/gmx_agent/skills/fel/`

### Step 3 — Add tests and run locally

Add **two test modules** (mirror existing skills):

**`tests/unit/test_skill_end2end.py`** — call `End2EndSkill().run()` with a constructed `SkillContext` (copy the `ctx` fixture from `tests/unit/test_skill_rmsf.py`). Assert `SkillStatus.OK`, metric units, artifact kind, and at least one hand-checked literal from an independent MDAnalysis script (not copied from this module).

**`tests/unit/test_cli_run_end2end.py`**

```python
from typer.testing import CliRunner

from gmx_agent.cli.main import app

runner = CliRunner()


def test_run_end2end_demo_exits_zero() -> None:
    result = runner.invoke(app, ["run", "end2end", "--demo"])
    assert result.exit_code == 0
    assert "distance_mean" in result.stdout
    assert "Traceback" not in result.output
```

Iterate on targeted tests:

```bash
uv run pytest tests/unit/test_skill_end2end.py tests/unit/test_cli_run_end2end.py -q --no-cov
```

Confirm CLI integration:

```bash
uv run gmxa skills list | grep end2end
uv run gmxa run end2end --demo
```

Expected demo output shape (values are regression anchors on the AdK fixture):

```
end2end (mdanalysis backend, …)
  distance_mean: 0.979602 nm
  distance_max: 1.133106 nm
  distance_min: 0.838506 nm
  n_frames: 98
run directory: runs/…
```

Optional: third-party pip packages register via the `gmx_agent.skills` entry point — see `tests/fixtures/fake_third_party_skill/` and `tests/unit/test_skills_discovery.py`.

---

## Test layout

| Directory | Purpose | Examples |
|---|---|---|
| `tests/unit/` | Fast, isolated seams — constructed `SkillContext`, pure functions, `CliRunner` | `test_dag.py`, `test_skill_rmsf.py`, `test_errors.py` |
| `tests/integration/` | Full CLI subprocess paths, run-directory contracts | `test_cli_run_fel.py`, `test_cache_and_resume.py`, `test_cli_plan.py` |
| `tests/validation/` | Real-trajectory checks (future) | `test_placeholder.py` — `@pytest.mark.requires_data` |
| `tests/fixtures/` | Fake third-party skills, boundary-guard fixtures | `fake_third_party_skill/` |

**Markers:** `@pytest.mark.requires_data` needs files under `tests/data/` and is **deselected by default** in `pyproject.toml` `addopts`.

**Coverage:** `pytest` measures **branch** coverage of `gmx_agent` (`[tool.coverage.run] branch = true`). The gate is `fail_under = 91` (measured 92.61% minus one point).

---

## Verify locally (CI six steps)

Run **in order** from the repo root before opening a PR:

```bash
uv sync --all-extras
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests scripts
uv run python scripts/boundary_guard.py src tests scripts pyproject.toml
uv run pytest scripts/tests -q --no-cov
uv run pytest
```

Notes:

1. **`uv run mypy` with no path arguments** — `uv run mypy .` hits duplicate fixture module names and fails spuriously.
2. **Boundary guard** — blocks `shell=True`, `os.environ` reads outside `gmx_agent/config/`, hardcoded absolute paths, and web frameworks in dependencies.
3. **Guard self-tests** (`scripts/tests`) use `--no-cov`.
4. **Default pytest** skips `requires_data`; CI does not install GROMACS or download external trajectories.

GitHub Actions (`.github/workflows/ci.yml`) runs the same six steps on Python 3.11 and 3.12.

---

## Code conventions

- Match surrounding style; `ruff format` / `ruff check` are authoritative.
- `src/` is **`mypy --strict`**.
- Business code must not read `os.environ` outside `src/gmx_agent/config/`.
- Route exceptions through `classify()` at boundaries — see [ARCHITECTURE.md § Error taxonomy](ARCHITECTURE.md#8-error-taxonomy).
- Default parameter values belong in Pydantic `Field(description=...)` with provenance when non-obvious.

Agent-oriented conventions: [AGENTS.md](AGENTS.md).

---

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE) governing this project.
