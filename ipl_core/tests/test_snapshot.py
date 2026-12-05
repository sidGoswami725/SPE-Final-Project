"""Parse every match of the recorded Cricsheet snapshot and check it against the M1 inspection.

Runs only where the snapshot archive exists (the training machine); skipped elsewhere, e.g. in CI.
Expected numbers come from ml/reports/data-inspection.md, produced by an independent reading of the raw
JSON (ml/inspect_data.py).
"""

import hashlib
import json
import re
import zipfile
from collections import Counter

import pytest

from builders import REPO_ROOT
from ipl_core.match import FULL_INNINGS_BALLS
from ipl_core.names import TEAM_ALIASES, VENUE_ALIASES
from ipl_core.parse import parse_match

pytestmark = pytest.mark.snapshot

MANIFEST = REPO_ROOT / "data" / "manifest.yaml"


def _manifest_value(key: str) -> str:
    # Read two scalar values without a YAML dependency in ipl_core's tests.
    return re.search(rf"^\s+{key}: (\S+)$", MANIFEST.read_text(), re.MULTILINE).group(1)


@pytest.fixture(scope="module")
def matches():
    if not MANIFEST.exists():
        pytest.skip("no data/manifest.yaml")
    archive = REPO_ROOT / _manifest_value("path")
    if not archive.exists():
        pytest.skip(f"snapshot archive {archive.name} not present (run ml/download_data.py)")
    assert "sha256:" + hashlib.sha256(archive.read_bytes()).hexdigest() == _manifest_value("checksum")
    with zipfile.ZipFile(archive) as zf:
        names = sorted(n for n in zf.namelist() if n.endswith(".json"))
        return [parse_match(json.loads(zf.read(n)), match_id=n[:-5]) for n in names]


def split(season):
    return "train" if season <= 2022 else {2023: "validation", 2024: "test", 2025: "test", 2026: "holdout"}[season]


def test_every_match_parses_without_problems(matches):
    assert len(matches) == 1243
    assert [m.match_id for m in matches if m.problems] == []


def test_exclusions_match_m1_inspection(matches):
    assert Counter(m.excluded_reason for m in matches) == {
        None: 1185, "dls_or_revised_target": 23, "tie": 16, "reduced_overs": 10, "no_result": 9}
    assert sum(len(m.excluded_reasons) > 1 for m in matches) == 30
    usable = [m for m in matches if m.excluded_reason is None]
    assert Counter(split(m.season) for m in usable) == {"train": 906, "validation": 71, "test": 138, "holdout": 70}


def test_ball_numbering_agrees_with_actual_delivery_everywhere(matches):
    n = 0
    for m in matches:
        for inn in m.innings + m.super_overs:
            for d in inn.deliveries:
                assert d.actual_delivery == f"{d.over}.{d.ball_in_over}", (m.match_id, d.seq)
                n += 1
    assert n == 295_732


def test_usable_chases_end_as_the_contract_expects(matches):
    absent_hurt_endings = set()
    for m in (m for m in matches if m.excluded_reason is None):
        first, chase = m.innings
        assert m.target == first.runs + 1
        if chase.runs >= m.target:
            assert m.winner == chase.batting_team
            continue
        assert m.winner == first.batting_team
        if chase.wickets_fallen < 10 and chase.legal_balls < FULL_INNINGS_BALLS:
            assert chase.absent_hurt and chase.wickets_fallen == chase.all_out_at
            # the innings ends on the delivery that brings dismissals to all_out_at
            assert chase.deliveries[-1].is_wicket
            absent_hurt_endings.add(m.match_id)
    assert absent_hurt_endings == {"392197", "392202", "419114", "598066", "729293", "1175358"}


def test_miscounted_overs_are_kept_and_reported(matches):
    usable = {m.match_id: m for m in matches if m.excluded_reason is None}
    miscounted_chases = {mid for mid, m in usable.items() if m.innings[1].miscounted_overs}
    assert miscounted_chases == {"335994", "336015", "392198", "1136564"}
    over_120 = [(m.match_id, i.number) for m in matches for i in m.innings if i.legal_balls > FULL_INNINGS_BALLS]
    assert over_120 == [("419155", 1)]


def test_names_are_standardised(matches):
    teams = {t for m in matches for t in m.teams}
    venues = {m.venue for m in matches}
    assert not teams & TEAM_ALIASES.keys() and not venues & VENUE_ALIASES.keys()
    assert len(teams) == 15
    assert {"Deccan Chargers", "Sunrisers Hyderabad", "Gujarat Lions", "Gujarat Titans"} <= teams
    assert "Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh" in venues
    assert len(venues) == 41 - len(VENUE_ALIASES)


ABSENT_HURT_CHASES = ["392197", "392202", "419114", "598066", "729293", "1175358"]


def test_chase_rules_on_every_usable_chase(matches):
    from ipl_core.chase import CHASE_WON, chase_progress

    outcomes = Counter()
    for m in (m for m in matches if m.excluded_reason is None):
        result = chase_progress(m)
        last = result.points[-1]
        assert result.warnings == () and result.deliveries_after_decided == 0, m.match_id
        assert last.index == len(m.innings[1].deliveries)
        assert (last.outcome == CHASE_WON) == (m.winner == m.chasing_team), m.match_id
        assert all(not p.is_terminal for p in result.points[:-1])
        outcomes[last.outcome] += 1
    assert outcomes == {"chase_won": 646, "chase_lost": 539}


def test_absent_hurt_affects_only_the_final_point_in_real_chases():
    from ipl_core.chase import chase_progress

    archive = REPO_ROOT / _manifest_value("path")
    if not archive.exists():
        pytest.skip("snapshot archive not present")
    with zipfile.ZipFile(archive) as zf:
        for match_id in ABSENT_HURT_CHASES:
            data = json.loads(zf.read(f"{match_id}.json"))
            full = chase_progress(parse_match(data, match_id)).points
            del data["innings"][1]["absent_hurt"]
            stripped = chase_progress(parse_match(data, match_id)).points
            assert full[:-1] == stripped[:-1], match_id
            assert full[-1].declared_unavailable == 1 and full[-1].wickets_remaining == 0
            assert stripped[-1].declared_unavailable == 0 and stripped[-1].wickets_remaining == 1
