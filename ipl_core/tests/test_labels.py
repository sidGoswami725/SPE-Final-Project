"""Tests for the PROVISIONAL replay label function (ipl_core/labels.py)."""

import pytest

from builders import at, ball, innings, match
from ipl_core.labels import delivery_label
from ipl_core.parse import parse_match


@pytest.mark.parametrize("match_id, innings_no, number, labels", [
    ("1082591", 1, "0.1", ["0"]),
    ("1082591", 1, "0.3", ["4"]),
    ("1082591", 1, "0.5", ["2wd", "0"]),        # wide (2 runs) then the re-bowled ball
    ("1082591", 1, "0.6", ["1lb"]),
    ("1304080", 2, "8.3", ["nb+4b", "wd", "wd", "1"]),
    ("1359480", 2, "19.1", ["wd", "nb+1lb", "2"]),
    ("729309", 2, "4.2", ["2wd+5p", "0"]),
    ("335988", 2, "11.4", ["5p"]),
    ("1473469", 2, "5.3", ["nb", "rh"]),        # retired hurt: not a wicket
    ("1473453", 2, "18.5", ["W+1"]),            # 1 run, and the non-striker retired out (a wicket)
])
def test_labels_on_real_deliveries(fixture_match, match_id, innings_no, number, labels):
    assert [delivery_label(d) for d in at(fixture_match(match_id), innings_no, number)] == labels


def label_of(**kwargs):
    first = innings("Team A", [[ball(1)] * 6])
    second = innings("Team B", [[ball(**kwargs)]], target={"overs": 20, "runs": 7})
    return delivery_label(parse_match(match([first, second]), match_id="x").innings[1].deliveries[0])


@pytest.mark.parametrize("kwargs, label", [
    ({"runs": 1, "wickets": [("run out", "Bat 1")]}, "W+1"),
    ({"extras": {"wides": 1}, "wickets": [("stumped", "Bat 1")]}, "W+wd"),
    ({"runs": 4, "extras": {"noballs": 1}}, "nb+4"),
    ({"extras": {"wides": 5}}, "5wd"),
    ({"extras": {"byes": 4}}, "4b"),
    ({"runs": 0, "wickets": [("run out", "Bat 1"), ("run out", "Bat 2")]}, "2W"),
    ({"runs": 1, "wickets": [("retired hurt", "Bat 1")]}, "1+rh"),
    ({"runs": 6}, "6"),
])
def test_label_grammar(kwargs, label):
    assert label_of(**kwargs) == label
