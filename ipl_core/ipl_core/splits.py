"""Frozen chronological match-level splits (docs/contracts.md section 1, "Data splits").

A match belongs to one split, decided by its season (the year of its first date). All states of a match
are in the same split; rows are never split individually.
"""

from __future__ import annotations

TRAIN, VALIDATION, TEST, HOLDOUT = "train", "validation", "test", "holdout"
SPLITS = (TRAIN, VALIDATION, TEST, HOLDOUT)

# Inclusive season ranges. The training split starts with the first IPL season.
SPLIT_SEASONS = {
    TRAIN: (2008, 2022),
    VALIDATION: (2023, 2023),
    TEST: (2024, 2025),
    HOLDOUT: (2026, 2026),   # extra hold-out, kept apart from primary evaluation
}


def split_for_season(season: int) -> str:
    """The split of a match from `season`. A season outside the frozen boundaries is an error, never guessed."""
    for name, (first, last) in SPLIT_SEASONS.items():
        if first <= season <= last:
            return name
    raise ValueError(f"season {season} is outside the frozen splits {SPLIT_SEASONS}")
