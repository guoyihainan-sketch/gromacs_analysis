"""Shared synthetic-trajectory fixtures.

The rigid-rotation system exists so alignment bugs can be caught by physics
rather than by recomputing what production code computes: a body whose
internal conformation never changes has zero internal variance and zero
per-residue fluctuation, whatever its orientation in the box.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import MDAnalysis as mda  # noqa: N813
import numpy as np
import pytest

from gmx_agent.config.settings import Settings, _env_var_name

SOLVATED_N_FRAMES = 4
SOLVATED_N_PROTEIN_RESIDUES = 40
SOLVATED_N_WATER_MOLECULES = 500
# A backbone-like residue, so residues are the multi-atom things they are in
# every real topology. The per-molecule PBC criterion reads both residue and
# molecule membership, and one atom per residue makes the two indistinguishable.
PROTEIN_ATOM_NAMES = ("N", "CA", "C", "O")
PROTEIN_ATOM_TYPES = ("N", "C", "C", "O")
PROTEIN_ATOM_MASSES = (14.007, 12.011, 12.011, 15.999)
PROTEIN_ATOMS_PER_RESIDUE = len(PROTEIN_ATOM_NAMES)
PROTEIN_GEOMETRY_ANGSTROM = np.array(
    [[0.0, 0.0, 0.0], [1.46, 0.0, 0.0], [2.4, 1.0, 0.0], [2.2, 2.2, 0.0]], dtype=np.float64
)
# Rigid TIP3P-like geometry: an oxygen and two hydrogens roughly 1 A away, so
# a water molecule is a real multi-atom fragment rather than a lone bead.
WATER_GEOMETRY_ANGSTROM = np.array(
    [[0.0, 0.0, 0.0], [0.96, 0.0, 0.0], [-0.24, 0.93, 0.0]], dtype=np.float64
)
# Massless off-atom sites, as TIP4P (one) and TIP5P (two) carry. They are
# bonded to nothing, so they look exactly like missing connectivity unless the
# coverage metric excludes what cannot be bonded in the first place.
VIRTUAL_SITE_GEOMETRY_ANGSTROM = np.array(
    [[0.15, 0.12, 0.0], [-0.15, -0.12, 0.5]], dtype=np.float64
)
# Stand-in for the one HETATM ligand a real .pdb bothers to write CONECT for.
PARTIAL_CONNECTIVITY_MOLECULES = 2
# An unbonded ligand large enough to break, among unbonded monatomic ions that
# cannot. Both are invisible to fragment grouping; only the ligand is a
# multi-atom residue.
LIGAND_ATOMS = 20
LIGAND_N_IONS = 40
# An atom name MDAnalysis cannot map to an element, so it guesses mass 0 --
# which is what an unparameterised ligand looks like on the way back in from
# a .pdb, and is indistinguishable from a virtual site on mass alone.
LIGAND_MASSLESS_NAME = "LG"
SOLVATED_BOX_EDGE_ANGSTROM = 80.0
SOLVATED_PROTEIN_RADIUS_ANGSTROM = 10.0
SOLVATED_WATER_JITTER_ANGSTROM = 0.2
# How far from each wall the two halves of a molecule broken across the x
# boundary sit; their separation is then close to the full box edge.
SOLVATED_BROKEN_MARGIN_ANGSTROM = 2.0

RIGID_N_FRAMES = 30
RIGID_N_RESIDUES = 12
RIGID_ROTATION_DEGREES = 90.0
RIGID_HELIX_RADIUS_ANGSTROM = 8.0
RIGID_HELIX_RISE_ANGSTROM = 1.5
RIGID_HELIX_TURN_RADIANS = 0.6
RIGID_BOX_EDGE_ANGSTROM = 80.0


def _rigid_reference_positions(n_residues: int) -> np.ndarray:
    indices = np.arange(n_residues, dtype=np.float64)
    angles = RIGID_HELIX_TURN_RADIANS * indices
    positions = np.column_stack(
        (
            RIGID_HELIX_RADIUS_ANGSTROM * np.cos(angles),
            RIGID_HELIX_RADIUS_ANGSTROM * np.sin(angles),
            RIGID_HELIX_RISE_ANGSTROM * indices,
        )
    )
    return positions - positions.mean(axis=0)


def _rotation_about_z(radians: float) -> np.ndarray:
    cos_value = np.cos(radians)
    sin_value = np.sin(radians)
    return np.array([[cos_value, -sin_value, 0.0], [sin_value, cos_value, 0.0], [0.0, 0.0, 1.0]])


def _build_rigid_rotation_system(
    directory: Path,
    *,
    n_frames: int,
    n_residues: int,
    rotation_degrees: float,
) -> tuple[Path, Path]:
    reference = _rigid_reference_positions(n_residues)
    universe = mda.Universe.empty(
        n_atoms=n_residues,
        n_residues=n_residues,
        atom_resindex=np.arange(n_residues),
        trajectory=True,
    )
    universe.add_TopologyAttr("name", ["CA"] * n_residues)
    universe.add_TopologyAttr("type", ["C"] * n_residues)
    universe.add_TopologyAttr("resname", ["ALA"] * n_residues)
    universe.add_TopologyAttr("resid", list(range(1, n_residues + 1)))
    universe.add_TopologyAttr("segid", ["A"])
    universe.add_TopologyAttr("mass", [12.011] * n_residues)
    box = [RIGID_BOX_EDGE_ANGSTROM] * 3 + [90.0] * 3
    universe.atoms.positions = reference
    universe.dimensions = box

    topology = directory / "rigid.pdb"
    universe.atoms.write(str(topology))

    trajectory = directory / "rigid.dcd"
    total_radians = np.deg2rad(rotation_degrees)
    last_frame = max(1, n_frames - 1)
    with mda.Writer(str(trajectory), n_atoms=n_residues) as writer:
        for frame_index in range(n_frames):
            rotation = _rotation_about_z(total_radians * frame_index / last_frame)
            universe.atoms.positions = reference @ rotation.T
            universe.dimensions = box
            writer.write(universe.atoms)
    return topology, trajectory


def _solvated_protein_positions(n_residues: int, *, broken: bool) -> np.ndarray:
    rng = np.random.default_rng(1)
    centre = SOLVATED_BOX_EDGE_ANGSTROM / 2.0
    if not broken:
        offsets = rng.normal(scale=SOLVATED_PROTEIN_RADIUS_ANGSTROM / 3.0, size=(n_residues, 3))
        return centre + np.clip(
            offsets, -SOLVATED_PROTEIN_RADIUS_ANGSTROM, SOLVATED_PROTEIN_RADIUS_ANGSTROM
        )

    positions = np.full((n_residues, 3), centre)
    positions[:, 1:] += rng.normal(
        scale=SOLVATED_PROTEIN_RADIUS_ANGSTROM / 3.0, size=(n_residues, 2)
    )
    half = n_residues // 2
    positions[:half, 0] = SOLVATED_BROKEN_MARGIN_ANGSTROM
    positions[half:, 0] = SOLVATED_BOX_EDGE_ANGSTROM - SOLVATED_BROKEN_MARGIN_ANGSTROM
    return positions


def _solvated_bonds(
    n_protein_atoms: int, n_water: int, water_particles: int, connectivity: str
) -> list[tuple[int, int]]:
    """Bonds for the three connectivity qualities a real topology can have.

    `"partial"` is what an ordinary `.pdb` gives back: CONECT is conventionally
    written for a HETATM ligand and nothing else, so a handful of atoms are
    bonded and everything that matters -- the solute that breaks across the
    boundary -- is left as a pile of unbonded atoms. Ions and ligand are never
    bonded in any mode, which is what makes them invisible to fragments.
    """
    if connectivity == "none":
        return []
    bonded_water = PARTIAL_CONNECTIVITY_MOLECULES if connectivity == "partial" else n_water
    bonded_atoms = min(water_particles, WATER_GEOMETRY_ANGSTROM.shape[0])
    water_starts = [
        n_protein_atoms + water_particles * molecule
        for molecule in range(min(bonded_water, n_water))
    ]
    water_bonds = [
        (start, start + offset) for start in water_starts for offset in range(1, bonded_atoms)
    ]
    if connectivity == "partial":
        return water_bonds
    return [(index, index + 1) for index in range(n_protein_atoms - 1)] + water_bonds


def _ligand_positions(n_atoms: int, n_ligand_residues: int, *, broken: bool) -> np.ndarray:
    """A ligand split across x, either within one residue or between two.

    One residue puts the break inside a residue, where residue grouping sees
    it. Two residues leave each one compact and put the break between them,
    where nothing but complete connectivity can see it.
    """
    centre = SOLVATED_BOX_EDGE_ANGSTROM / 2.0
    positions = np.full((n_atoms, 3), centre)
    if not broken:
        positions[:, 0] += np.linspace(0.0, 3.0, n_atoms)
        return positions
    per_residue = n_atoms // max(n_ligand_residues, 1)
    walls = (
        SOLVATED_BROKEN_MARGIN_ANGSTROM,
        SOLVATED_BOX_EDGE_ANGSTROM - SOLVATED_BROKEN_MARGIN_ANGSTROM,
    )
    if n_ligand_residues > 1:
        for residue in range(n_ligand_residues):
            block = slice(residue * per_residue, (residue + 1) * per_residue)
            positions[block, 0] = walls[residue % 2]
        return positions
    positions[: n_atoms // 2, 0] = walls[0]
    positions[n_atoms // 2 :, 0] = walls[1]
    return positions


def _build_solvated_system(
    directory: Path,
    *,
    n_frames: int,
    n_residues: int,
    n_water: int,
    broken_protein: bool,
    connectivity: str,
    water_atoms: int,
    virtual_sites: int,
    unbonded_ions: bool,
    ligand_residues: int,
    ligand_name: str,
    broken_ligand: bool,
) -> tuple[Path, Path]:
    rng = np.random.default_rng(2)
    water_particles = water_atoms + virtual_sites
    water_geometry = np.vstack(
        (WATER_GEOMETRY_ANGSTROM[:water_atoms], VIRTUAL_SITE_GEOMETRY_ANGSTROM[:virtual_sites])
    )
    n_ions = LIGAND_N_IONS if unbonded_ions else 0
    n_ligand = LIGAND_ATOMS if ligand_residues else 0
    ligand_residue_size = n_ligand // ligand_residues if ligand_residues else 0

    n_protein_atoms = n_residues * PROTEIN_ATOMS_PER_RESIDUE
    n_atoms = n_protein_atoms + water_particles * n_water + n_ions + n_ligand

    universe = mda.Universe.empty(
        n_atoms=n_atoms,
        n_residues=n_residues + n_water + n_ions + ligand_residues,
        atom_resindex=np.concatenate(
            (
                np.repeat(np.arange(n_residues), PROTEIN_ATOMS_PER_RESIDUE),
                np.repeat(np.arange(n_water) + n_residues, water_particles),
                np.arange(n_ions) + n_residues + n_water,
                np.repeat(
                    np.arange(ligand_residues) + n_residues + n_water + n_ions, ligand_residue_size
                ),
            )
        ).astype(int),
        trajectory=True,
    )
    virtual_names = [f"MW{index + 1}" for index in range(virtual_sites)]
    water_names = ["OW", "HW1", "HW2"][:water_atoms] + virtual_names
    water_types = ["O", "H", "H"][:water_atoms] + ["M"] * virtual_sites
    water_masses = [15.999, 1.008, 1.008][:water_atoms] + [0.0] * virtual_sites
    universe.add_TopologyAttr(
        "name",
        list(PROTEIN_ATOM_NAMES) * n_residues
        + water_names * n_water
        + ["NA"] * n_ions
        + [ligand_name] * n_ligand,
    )
    universe.add_TopologyAttr(
        "type",
        list(PROTEIN_ATOM_TYPES) * n_residues
        + water_types * n_water
        + ["NA"] * n_ions
        + [ligand_name] * n_ligand,
    )
    universe.add_TopologyAttr(
        "resname",
        ["ALA"] * n_residues + ["SOL"] * n_water + ["NA"] * n_ions + ["LIG"] * ligand_residues,
    )
    universe.add_TopologyAttr(
        "resid", list(range(1, n_residues + n_water + n_ions + ligand_residues + 1))
    )
    universe.add_TopologyAttr("segid", ["A"])
    universe.add_TopologyAttr(
        "mass",
        list(PROTEIN_ATOM_MASSES) * n_residues
        + water_masses * n_water
        + [22.99] * n_ions
        + [12.011] * n_ligand,
    )
    bonds = _solvated_bonds(n_protein_atoms, n_water, water_particles, connectivity)
    if bonds:
        # Written out as PDB CONECT records and read back by the PDB parser.
        universe.add_TopologyAttr("bonds", bonds)
    box = [SOLVATED_BOX_EDGE_ANGSTROM] * 3 + [90.0] * 3
    universe.dimensions = box

    residue_centres = _solvated_protein_positions(n_residues, broken=broken_protein)
    protein = (residue_centres[:, None, :] + PROTEIN_GEOMETRY_ANGSTROM[None, :, :]).reshape(-1, 3)
    water_centres = rng.uniform(0.0, SOLVATED_BOX_EDGE_ANGSTROM, size=(n_water, 3))
    ions = rng.uniform(0.0, SOLVATED_BOX_EDGE_ANGSTROM, size=(n_ions, 3))
    ligand = _ligand_positions(n_ligand, ligand_residues, broken=broken_ligand)

    def frame_positions(centres: np.ndarray) -> np.ndarray:
        water = (centres[:, None, :] + water_geometry[None, :, :]).reshape(-1, 3)
        return np.vstack((protein, water, ions, ligand))

    universe.atoms.positions = frame_positions(water_centres)

    topology = directory / "solvated.pdb"
    universe.atoms.write(str(topology))

    trajectory = directory / "solvated.dcd"
    with mda.Writer(str(trajectory), n_atoms=n_atoms) as writer:
        for _frame_index in range(n_frames):
            jitter = rng.uniform(
                -SOLVATED_WATER_JITTER_ANGSTROM,
                SOLVATED_WATER_JITTER_ANGSTROM,
                size=water_centres.shape,
            )
            universe.atoms.positions = frame_positions(water_centres + jitter)
            universe.dimensions = box
            writer.write(universe.atoms)
    return topology, trajectory


@pytest.fixture
def solvated_system(tmp_path: Path) -> Callable[..., tuple[Path, Path]]:
    """Factory for a protein-in-water box.

    The protein spans a small fraction of the box; the solvent, by
    construction, fills it. ``broken_protein=True`` splits the protein across
    the x boundary so its span really does approach the box edge.

    ``connectivity`` picks the bond quality of the written topology:
    ``"full"`` (a .psf/.tpr), ``"none"`` (a bare .gro or a CONECT-less .pdb),
    or ``"partial"`` (an ordinary .pdb, CONECT for a HETATM ligand only).

    ``water_atoms``/``virtual_sites`` pick the water model: 3/0 is TIP3P, 3/2
    is TIP5P, and 1/0 is a coarse-grained one-bead solvent.

    ``unbonded_ions`` adds monatomic counterions, unbonded for the honest
    reason that they are single atoms. ``ligand_residues`` adds an unbonded
    ligand over that many residues, which is how a broken molecule hides
    inside otherwise sound connectivity; ``ligand_name`` chooses whether its
    atoms carry an element MDAnalysis can guess a mass from
    (``LIGAND_MASSLESS_NAME`` does not, as a real ligand's atom names often
    do not).
    """

    def build(
        *,
        n_frames: int = SOLVATED_N_FRAMES,
        n_residues: int = SOLVATED_N_PROTEIN_RESIDUES,
        n_water: int = SOLVATED_N_WATER_MOLECULES,
        broken_protein: bool = False,
        connectivity: str = "full",
        water_atoms: int = 3,
        virtual_sites: int = 0,
        unbonded_ions: bool = False,
        ligand_residues: int = 0,
        ligand_name: str = "C",
        broken_ligand: bool = False,
    ) -> tuple[Path, Path]:
        name = "-".join(
            (
                "solvated",
                "broken" if broken_protein else "clean",
                connectivity,
                f"w{water_atoms}v{virtual_sites}",
                f"ion{int(unbonded_ions)}",
                f"lig{ligand_residues}{ligand_name}{int(broken_ligand)}",
            )
        )
        directory = tmp_path / name
        directory.mkdir(exist_ok=True)
        return _build_solvated_system(
            directory,
            n_frames=n_frames,
            n_residues=n_residues,
            n_water=n_water,
            broken_protein=broken_protein,
            connectivity=connectivity,
            water_atoms=water_atoms,
            virtual_sites=virtual_sites,
            unbonded_ions=unbonded_ions,
            ligand_residues=ligand_residues,
            ligand_name=ligand_name,
            broken_ligand=broken_ligand,
        )

    return build


@pytest.fixture(autouse=True)
def isolate_gmxa_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop every Settings-backed ``GMXA_*`` inherited from the developer shell.

    Tests that need an override call ``monkeypatch.setenv`` in the test body
    (after this fixture). File layers (cwd / ``Path.home``) are a separate
    fixture: a suite-wide ``chdir`` breaks process-pool tests.
    """
    for field_name in Settings.model_fields:
        monkeypatch.delenv(_env_var_name(field_name), raising=False)


@pytest.fixture
def isolate_config_file_layers(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Point project and user TOML layers at an empty tmp home and cwd."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: home)


def pytest_sessionstart(session: pytest.Session) -> None:
    try:
        import MDAnalysisTests  # noqa: F401
    except ImportError:
        pytest.exit(
            "MDAnalysisTests is a required test dependency "
            "(pyproject [dependency-groups] test). Run `uv sync --all-extras`.",
            returncode=2,
        )


@pytest.fixture
def rigid_rotation_system(tmp_path: Path) -> Callable[..., tuple[Path, Path]]:
    """Factory for a trajectory that rotates as a rigid body and nothing else.

    Returns ``(topology, trajectory)``; the selection ``protein and name CA``
    matches every atom.
    """

    def build(
        *,
        n_frames: int = RIGID_N_FRAMES,
        n_residues: int = RIGID_N_RESIDUES,
        rotation_degrees: float = RIGID_ROTATION_DEGREES,
    ) -> tuple[Path, Path]:
        directory = tmp_path / "rigid-system"
        directory.mkdir(exist_ok=True)
        return _build_rigid_rotation_system(
            directory,
            n_frames=n_frames,
            n_residues=n_residues,
            rotation_degrees=rotation_degrees,
        )

    return build
