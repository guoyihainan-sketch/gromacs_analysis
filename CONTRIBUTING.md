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

**Do not recreate `end2end`.** It is a shipped skill (`src/gmx_agent/skills/end2end/`,
registered, in `gmxa skills list`). Treat the published `end2end` as a **reference
implementation** and copy the pattern into a **new** directory whose name is not
already taken.

`end2end` is the smallest in-skill MDAnalysis example: per-frame distance between
the first and last atom in a selection. It does not add a `Backend.compute_*`
method. Prefer that shape unless you need a new backend capability.

### Step 1 — Read the published `end2end`, then create *your* directory

Read these three files as they exist in the repo — do not overwrite them:

```
src/gmx_agent/skills/end2end/
├── __init__.py
├── skill.py
└── SKILL.md
```

Create **one new directory** under `src/gmx_agent/skills/<your_skill>/` with the
same three filenames. YAML frontmatter in `SKILL.md` **must** match the Python
class attributes exactly (validated at every CLI startup).

**Discovery is automatic.** `skills/discovery.py` imports every subpackage's
`skill.py` at startup — you do not edit `registry.py`, `discovery.py`, or
`cli/main.py`.

### Step 2 — Implement `Params`, hooks, and `run()` (or `_compute`)

Copy the contract from `end2end/skill.py` (or from `TrajectorySkill` in
`skills/base.py`, which `end2end` already uses). Required class attributes:

- `name`, `description`, `produces`, `Params`
- `supports_frame_parallel = True` or `False` — **required**. The `Skill` base
  default is a sentinel; `register()` raises `InternalError` if you omit it.
- `calls_backend = False` if `run()` does not call `ctx.backend.compute_*`

#### When to override which hooks

| Hook | Override when |
|---|---|
| `describe_inputs()` | Your skill reads trajectory/topology files — needed for step fingerprints and `--resume`. |
| `pbc_check_inputs()` | Return `PbcCheckInputs(topology, trajectory, selection)` if **you** load trajectory data — `selection` being the group you actually analyse, so the centre-of-mass heuristic follows the same atoms and the span heuristic can fall back to their bounding box on a topology without usable bonds. Analysing the whole system is fine: pass `WHOLE_SYSTEM_SELECTION` and the span check groups atoms per molecule — but a whole-system selection has no bounding-box fallback, and whenever coverage is **< 1.0** the check is reported as limited (not only when molecules fail the identification gate). Give your `Params` a `selection` field and pass it if your skill can name one; a whole-system skill cannot, and its users have no way to ask for the fuller check short of supplying a `.tpr`. Return default `None` only when the skill **never** loads a trajectory and exclusively consumes upstream artifacts (then `requires` must be non-empty). |
| `calls_backend = False` | Your `run()` does not call `ctx.backend.compute_*` (direct MDAnalysis / NumPy, like `pca`, `fel`, and `end2end`). |
| `supports_frame_parallel = False` | MDAnalysis cannot safely split your analysis across frames (`rmsf`, `pca`, `fel`, `end2end`). |

**Do not** call `ctx.backend.check_pbc()` inside `run()` — the orchestrator
calls it once per unique `(topology, trajectory, selection)` before the layer
loop via `pbc_check_inputs()`, then injects the warnings into every step that
shares that key. `gmxa run rmsd rmsf gyrate` on the same files walks the
trajectory for the PBC heuristic once, not once per skill.

**`produces`** lists **artifact kind names** (`timeseries`, `table`, `plot`, `pca_projection`, …), not metric names. See existing skills under `src/gmx_agent/skills/`.

If your analysis needs a **new backend capability**, you must extend `backends/base.py` and `backends/mdanalysis_backend.py` — that is a framework change and out of scope for the “zero framework edits” drill. Prefer reusing an existing `Backend.compute_*` (see `rmsf`) or direct MDAnalysis inside the skill when possible.

Reference implementations:

- Backend-backed: `src/gmx_agent/skills/rmsf/`
- Direct MDAnalysis (smallest): `src/gmx_agent/skills/end2end/`
- Direct MDAnalysis (PCA): `src/gmx_agent/skills/pca/`
- Upstream-artifact consumer: `src/gmx_agent/skills/fel/`

### Step 3 — Add tests and confirm *your* skill appears

Add **two test modules** (mirror `tests/unit/test_skill_end2end.py` and
`tests/unit/test_cli_run_end2end.py`):

- Unit: call `YourSkill().run()` with a constructed `SkillContext` (copy the
  `ctx` fixture from `tests/unit/test_skill_rmsf.py`). Assert `SkillStatus.OK`,
  metric units, artifact kind, and at least one hand-checked literal from an
  independent MDAnalysis script (not copied from the skill module).
- CLI: `CliRunner` invoke `["run", "<your_skill>", "--demo"]` (or your flags),
  `exit_code == 0`, a metric name you own, no `Traceback`.

Iterate on targeted tests:

```bash
uv run pytest tests/unit/test_skill_<your_skill>.py tests/unit/test_cli_run_<your_skill>.py -q --no-cov
```

Confirm CLI integration for **the skill you added**, not `end2end` (that name
is already registered before you write a line):

```bash
uv run gmxa skills list | grep <your_skill>
uv run gmxa run <your_skill> --demo
```

`end2end` on the AdK demo fixture currently reports (regression anchors, not
a template to copy into your assertions):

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
| `tests/validation/` | Real-trajectory checks (future) | (none yet; use `@pytest.mark.requires_data`) |
| `tests/fixtures/` | Fake third-party skills, boundary-guard fixtures | `fake_third_party_skill/` |

**Markers:** `@pytest.mark.requires_data` needs files under `tests/data/` and is **deselected by default** in `pyproject.toml` `addopts`.

**Coverage:** `pytest` measures **branch** coverage of `gmx_agent` (`[tool.coverage.run] branch = true`). Last measured: **92.43%**. `fail_under = 91` is a floor (CI fails below it), not a “measured minus one point” ratchet.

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
