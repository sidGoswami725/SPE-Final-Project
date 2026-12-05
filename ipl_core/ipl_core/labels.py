"""PROVISIONAL: short delivery labels for the replay timeline's `event` field (contract section 4).

Proposed in ml/reports/m2-contract-amendments.md (A9). The format and signature are not final until they
have been agreed with the backend developer.

Grammar: tokens joined by "+", in this order, each present only when it applies:

    W | <n>W      dismissals that count as wickets ("W", or "2W" for two on one delivery)
    wd | <n>wd    wides, with Cricsheet's wides total ("wd" = 1, "5wd" = a wide that ran to the boundary)
    nb | <n>nb    no-balls
    <n>           runs off the bat (shown when > 0, or as "0" when there is no other token)
    <n>b          byes
    <n>lb         leg-byes
    <n>p          penalty runs
    rh            a non-dismissal wicket entry (retired hurt / retired not out)

Examples: "0", "4", "W", "W+1", "wd", "5wd", "nb+4", "nb+4b", "nb+1lb", "1lb", "2wd+5p", "5p", "W+wd", "rh".
"""

from __future__ import annotations

from ipl_core.match import Delivery


def delivery_label(delivery: Delivery) -> str:
    tokens = []
    if delivery.dismissals:
        tokens.append("W" if delivery.dismissals == 1 else f"{delivery.dismissals}W")
    for kind, short in (("wides", "wd"), ("noballs", "nb")):
        runs = delivery.extras.get(kind)
        if runs:
            tokens.append(short if runs == 1 else f"{runs}{short}")
    if delivery.runs_batter:
        tokens.append(str(delivery.runs_batter))
    for kind, suffix in (("byes", "b"), ("legbyes", "lb"), ("penalty", "p")):
        runs = delivery.extras.get(kind)
        if runs:
            tokens.append(f"{runs}{suffix}")
    if any(not w.is_dismissal for w in delivery.wickets):
        tokens.append("rh")
    return "+".join(tokens) or "0"
