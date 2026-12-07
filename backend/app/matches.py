"""The replayable matches: every Cricsheet file in the data directory, parsed once at startup with ipl_core.

A match is served only if ipl_core marks it usable (`Match.excluded_reason is None`: no ties, no-results,
DLS or reduced-overs matches, complete data) and its season is in the store's splits. Historical Replay
uses the default (train, validation and test): the 2026 season is never served there. Simulated Live
(`app.simulation`) loads a separate store of the 2026 split only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from ipl_core.match import Match
from ipl_core.parse import load_match
from ipl_core.splits import TEST, TRAIN, VALIDATION, split_for_season

log = logging.getLogger("ipl_backend")

SERVED_SPLITS = (TRAIN, VALIDATION, TEST)


@dataclass
class MatchStore:
    matches: dict[str, Match] = field(default_factory=dict)   # match_id -> Match, newest first
    skipped: dict[str, str] = field(default_factory=dict)     # file name -> why it is not served

    @classmethod
    def load(cls, directory: Path, splits: tuple[str, ...] = SERVED_SPLITS) -> MatchStore:
        """Parse every `*.json` file in `directory` and keep the usable matches of `splits`.

        Raises FileNotFoundError if the directory is missing.
        """
        directory = Path(directory)
        if not directory.is_dir():
            raise FileNotFoundError(f"replay data directory not found: {directory}")
        served, skipped = [], {}
        for path in sorted(directory.glob("*.json")):
            try:
                match = load_match(path)
            except Exception as exc:   # unreadable, invalid JSON or not Cricsheet 1.x: skip, never crash startup
                skipped[path.name] = f"unreadable: {exc}"
                log.warning("skipping %s: %s", path.name, exc)
                continue
            reason = _not_served_reason(match, splits)
            if reason:
                skipped[path.name] = reason
            else:
                served.append(match)
        served.sort(key=lambda m: (m.date, int(m.match_id) if m.match_id.isdigit() else 0), reverse=True)
        return cls(matches={m.match_id: m for m in served}, skipped=skipped)

    def get(self, match_id: str) -> Match | None:
        return self.matches.get(match_id)

    def search(self, season: int | None = None, team: str | None = None) -> list[Match]:
        found = self.matches.values()
        if season is not None:
            found = [m for m in found if m.season == season]
        if team is not None:
            wanted = team.casefold()
            found = [m for m in found if any(t.casefold() == wanted for t in m.teams)]
        return list(found)


def _not_served_reason(match: Match, splits: tuple[str, ...]) -> str | None:
    if match.excluded_reason is not None:
        return f"excluded: {match.excluded_reason}"
    try:
        split = split_for_season(match.season)
    except ValueError:
        return f"season {match.season} is outside the frozen splits"
    if split not in splits:
        return f"season {match.season} is in the {split} split"
    return None
