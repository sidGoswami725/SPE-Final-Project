import inspect_data


def ball(extras=None, wickets=None):
    d = {"batter": "A", "bowler": "B", "runs": {"batter": 0, "extras": 0, "total": 0}}
    if extras:
        d["extras"] = extras
        d["runs"]["extras"] = d["runs"]["total"] = sum(extras.values())
    if wickets:
        d["wickets"] = wickets
    return d


def test_ball_in_over_illegal_deliveries_share_next_legal_number():
    # Same shape as Cricsheet 1082591 innings 1 over 0: a wide between balls 4 and 5.
    over = [ball(), ball(), ball(), ball(), ball({"wides": 2}), ball(), ball({"legbyes": 1})]
    rows = inspect_data.derive_ball_numbers({"overs": [{"over": 0, "deliveries": over}]})
    assert [(o, b) for o, b, _, _ in rows] == [(0, 1), (0, 2), (0, 3), (0, 4), (0, 5), (0, 5), (0, 6)]
    # legal_ball_number: None for the wide; byes/leg-byes are legal
    assert [n for _, _, n, _ in rows] == [1, 2, 3, 4, None, 5, 6]


def test_ball_numbers_continue_across_overs_and_allow_miscounted_overs():
    seven_ball_over = [ball() for _ in range(7)]  # umpire miscount, as in Cricsheet 335994
    next_over = [ball({"noballs": 1}), ball()]
    rows = inspect_data.derive_ball_numbers({"overs": [{"over": 0, "deliveries": seven_ball_over},
                                                       {"over": 1, "deliveries": next_over}]})
    assert [(o, b) for o, b, _, _ in rows][6:] == [(0, 7), (1, 1), (1, 1)]
    assert [n for _, _, n, _ in rows][6:] == [7, None, 8]


def test_wicket_counting_follows_contract():
    assert inspect_data.wickets_counted(ball(wickets=[{"kind": "retired hurt"}])) == 0
    assert inspect_data.wickets_counted(ball(wickets=[{"kind": "retired out"}])) == 1
    assert inspect_data.wickets_counted(ball(wickets=[{"kind": "run out"}])) == 1


def test_legality_and_parse_checks():
    assert inspect_data.is_legal(ball({"byes": 4}))
    assert not inspect_data.is_legal(ball({"noballs": 1, "byes": 4}))
    assert inspect_data.delivery_parse_problems(ball({"penalty": 5, "wides": 2})) == []
    broken = ball()
    broken["runs"]["total"] = 3
    assert inspect_data.delivery_parse_problems(broken) == ["runs.batter + runs.extras != runs.total"]
