"""Contract metrics (ipl_core.metrics), checked against hand-computed values."""

import math

import pytest

from ipl_core.metrics import base_rate, calibration, evaluate, expected_calibration_error, per_match

# match A: 3 states, won; match B: 1 state, lost
LABELS = [1, 1, 1, 0]
PROBS = [0.5, 0.8, 0.9, 0.2]
GROUPS = ["A", "A", "A", "B"]


def ll(y, p):
    return -math.log(p) if y else -math.log(1 - p)


def test_per_match_means():
    m = per_match(LABELS, PROBS, GROUPS)
    assert m["A"]["n_states"] == 3 and m["B"]["n_states"] == 1
    assert m["A"]["log_loss"] == pytest.approx((ll(1, .5) + ll(1, .8) + ll(1, .9)) / 3)
    assert m["A"]["brier"] == pytest.approx((.25 + .04 + .01) / 3)
    assert m["A"]["accuracy"] == 1.0                      # p = 0.5 counts as predicting a win
    assert m["B"]["log_loss"] == pytest.approx(ll(0, .2)) and m["B"]["accuracy"] == 1.0


def test_match_weighted_is_the_plain_mean_over_matches_and_state_weighted_pools_states():
    r = evaluate(LABELS, PROBS, GROUPS)
    a_ll = (ll(1, .5) + ll(1, .8) + ll(1, .9)) / 3
    assert r["match_weighted"]["log_loss"] == pytest.approx((a_ll + ll(0, .2)) / 2)
    assert r["state_weighted"]["log_loss"] == pytest.approx((3 * a_ll + ll(0, .2)) / 4)
    assert r["match_weighted"]["brier"] == pytest.approx(((.25 + .04 + .01) / 3 + .04) / 2)
    assert r["state_weighted"]["brier"] == pytest.approx((.25 + .04 + .01 + .04) / 4)
    assert (r["n_matches"], r["n_states"]) == (2, 4)


def test_log_loss_is_clipped_and_accuracy_uses_threshold_half():
    r = evaluate([1, 0], [0.0, 0.49], ["A", "B"])
    assert math.isfinite(r["state_weighted"]["log_loss"])
    assert r["state_weighted"]["log_loss"] == pytest.approx((-math.log(1e-15) + ll(0, .49)) / 2)
    assert r["state_weighted"]["accuracy"] == 0.5


def test_calibration_bins_are_equal_width_and_one_goes_in_the_last_bin():
    bins = calibration([0.0, 0.05, 0.1, 0.95, 1.0], [0, 0, 1, 1, 1])
    assert len(bins) == 10 and bins[0]["bin"] == "0.0-0.1" and bins[9]["bin"] == "0.9-1.0"
    assert (bins[0]["count"], bins[1]["count"], bins[9]["count"]) == (2, 1, 2)
    assert bins[0]["mean_predicted"] == pytest.approx(0.025) and bins[0]["observed"] == 0
    assert bins[5]["count"] == 0 and bins[5]["mean_predicted"] is None


def test_expected_calibration_error_state_and_match_weighted():
    r = evaluate(LABELS, PROBS, GROUPS)
    # state bins: 0.2 -> [0.2-0.3] obs 0; 0.5 -> obs 1; 0.8 -> obs 1; 0.9 -> obs 1
    expected_state = (abs(0 - .2) + abs(1 - .5) + abs(1 - .8) + abs(1 - .9)) / 4
    assert r["ece"]["state_weighted"] == pytest.approx(expected_state)
    # match weights: A's states 1/3 each, B's state 1; total weight 2
    expected_match = ((1 / 3) * (.5 + .2 + .1) + 1 * .2) / 2
    assert r["ece"]["match_weighted"] == pytest.approx(expected_match)
    assert r["calibration"][2] == {"bin": "0.2-0.3", "count": 1, "mean_predicted": 0.2, "observed": 0.0}


def test_perfect_calibration_has_zero_error():
    bins = calibration([0.25] * 4, [1, 0, 0, 0])
    assert expected_calibration_error(bins) == pytest.approx(0.0)


@pytest.mark.parametrize("labels, probs, groups", [
    ([], [], []), ([1], [0.5, 0.5], ["A"]), ([2], [0.5], ["A"]), ([1], [1.5], ["A"]), ([1], [float("nan")], ["A"]),
])
def test_invalid_input_is_refused(labels, probs, groups):
    with pytest.raises(ValueError):
        evaluate(labels, probs, groups)


def test_base_rate_counts_each_match_once():
    assert base_rate({"m1": 1, "m2": 0, "m3": 1, "m4": 1}) == 0.75
    with pytest.raises(ValueError):
        base_rate({})
