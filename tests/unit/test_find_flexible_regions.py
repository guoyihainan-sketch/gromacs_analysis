"""find_flexible_regions seam: pure function, independent of MDAnalysis or
any backend -- ported from the legacy project's percentile-threshold +
contiguous-run judgement rule (see skill.py's docstring for the exact
source location). Expected outputs below are hand-computed, not re-derived
by re-running the function's own arithmetic.
"""

from __future__ import annotations

from gmx_agent.skills.rmsf.skill import find_flexible_regions


def test_no_residues_returns_no_regions() -> None:
    assert find_flexible_regions([], [], threshold_percentile=75.0) == []


def test_uniform_values_flag_every_residue_since_threshold_is_inclusive() -> None:
    # The threshold is itself one of the observed values (a literal
    # percentile of the sample), so when every value is identical, every
    # residue is >= the threshold -- this is the ">=" judgement rule
    # working as designed, not a bug.
    resids = [1, 2, 3, 4]
    values = [0.1, 0.1, 0.1, 0.1]

    assert find_flexible_regions(resids, values, threshold_percentile=75.0) == [(1, 4)]


def test_single_contiguous_flexible_region_is_identified() -> None:
    # 8 residues, values rising then falling: the top quartile (>=75th
    # percentile) are residues 4-6, a single contiguous run.
    resids = [1, 2, 3, 4, 5, 6, 7, 8]
    values = [0.1, 0.1, 0.1, 0.9, 1.0, 0.9, 0.1, 0.1]

    regions = find_flexible_regions(resids, values, threshold_percentile=75.0)

    assert regions == [(4, 6)]


def test_two_separate_flexible_regions_are_both_identified() -> None:
    # 8 residues, 6 low + 2 high (a 25%/75% split): a 90th-percentile
    # threshold lands exactly on the high values, isolating them as two
    # single-residue regions at opposite ends.
    resids = [1, 2, 3, 4, 5, 6, 7, 8]
    values = [0.9, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.9]

    regions = find_flexible_regions(resids, values, threshold_percentile=90.0)

    assert regions == [(1, 1), (8, 8)]


def test_flexible_region_extending_to_the_last_residue_is_closed() -> None:
    resids = [1, 2, 3, 4]
    values = [0.1, 0.1, 0.9, 1.0]

    regions = find_flexible_regions(resids, values, threshold_percentile=70.0)

    assert regions == [(3, 4)]


def test_all_residues_at_or_above_threshold_returns_a_single_full_region() -> None:
    resids = [10, 11, 12]
    values = [1.0, 1.0, 1.0]

    regions = find_flexible_regions(resids, values, threshold_percentile=0.0)

    assert regions == [(10, 12)]


def test_out_of_range_percentile_is_clamped_not_raised() -> None:
    resids = [1, 2, 3]
    values = [0.1, 0.5, 1.0]

    # both extremes must not raise, and stay sane (0th percentile -> lowest
    # value is the threshold, so every residue qualifies; 150 clamps to 100).
    assert find_flexible_regions(resids, values, threshold_percentile=-10.0) == [(1, 3)]
    assert find_flexible_regions(resids, values, threshold_percentile=150.0) == [(3, 3)]
