"""M1 data inspection of the Cricsheet IPL snapshot named in data/manifest.yaml.

Usage (from the repository root, after `python ml/download_data.py`):

    python ml/inspect_data.py

Reads every match directly from the checksummed archive (not the extracted copy), applies the
docs/contracts.md revision 5 rules *as written*, and writes:

    ml/reports/data-inspection.md          concise generated report (tracked)
    ml/outputs/inspection/matches.csv      one row per match (gitignored)
    ml/outputs/inspection/details.json     full lists behind the report tables (gitignored)

This is a deliberately small, independent reading of the raw JSON. It is not the ipl_core parser; it
exists to inform M2/M3 and to cross-check them later.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from snapshot import load_manifest, read_matches

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "data" / "manifest.yaml"
REPORT_PATH = REPO_ROOT / "ml" / "reports" / "data-inspection.md"
DETAILS_DIR = REPO_ROOT / "ml" / "outputs" / "inspection"

FULL_OVERS = 20
FULL_BALLS = 120
ILLEGAL_EXTRAS = {"wides", "noballs"}
NOT_A_WICKET = {"retired hurt", "retired not out"}  # contract rev 5, "Cricket rules"
# Contract rev 5 "Data splits", by season (= year of the match date).
SPLITS = [("train", lambda y: y <= 2022), ("validation", lambda y: y == 2023),
          ("test", lambda y: y in (2024, 2025)), ("holdout", lambda y: y == 2026)]
REASONS = ["no_result", "tie", "dls_or_revised_target", "reduced_overs", "incomplete_data"]


def split_of(season: int) -> str:
    return next((name for name, rule in SPLITS if rule(season)), "unassigned")


# --------------------------------------------------------------------------------------------------
# Per-delivery helpers (contract rev 5 definitions)
# --------------------------------------------------------------------------------------------------

def is_legal(delivery: dict) -> bool:
    return not ILLEGAL_EXTRAS & delivery.get("extras", {}).keys()


def wickets_counted(delivery: dict) -> int:
    return sum(1 for w in delivery.get("wickets", []) if w["kind"] not in NOT_A_WICKET)


def delivery_parse_problems(d: dict) -> list[str]:
    """Structural checks a parser relies on. Empty list = parseable."""
    problems = []
    for key in ("batter", "bowler", "runs"):
        if key not in d:
            problems.append(f"missing {key}")
    runs = d.get("runs", {})
    if {"batter", "extras", "total"} - runs.keys():
        problems.append("incomplete runs")
    elif runs["batter"] + runs["extras"] != runs["total"]:
        problems.append("runs.batter + runs.extras != runs.total")
    elif sum(d.get("extras", {}).values()) != runs["extras"]:
        problems.append("extras breakdown != runs.extras")
    return problems


def derive_ball_numbers(innings: dict) -> list[tuple[int, int, int | None, str]]:
    """Derive (over, ball_in_over, legal_ball_number, actual_delivery) from delivery order only.

    ball_in_over = legal balls already bowled in this over + 1, so an illegal delivery shares the
    number of the next legal ball. legal_ball_number = running count of legal balls in the innings
    (None for wides/no-balls). Overs are numbered by their position in the innings (0-based).
    """
    rows, legal_in_innings = [], 0
    for over_index, over in enumerate(innings["overs"]):
        legal_in_over = 0
        for d in over["deliveries"]:
            ball_in_over = legal_in_over + 1
            if is_legal(d):
                legal_in_over += 1
                legal_in_innings += 1
                number = legal_in_innings
            else:
                number = None
            rows.append((over_index, ball_in_over, number, d.get("actual_delivery")))
    return rows


# --------------------------------------------------------------------------------------------------
# Per-match analysis
# --------------------------------------------------------------------------------------------------

def analyse(match_id: str, m: dict) -> dict:
    info, outcome = m["info"], m["info"]["outcome"]
    regular = [inn for inn in m["innings"] if not inn.get("super_over")]
    date = info["dates"][0]
    season = int(date[:4])

    problems = [f"innings {i + 1}: {p}" for i, inn in enumerate(regular)
                for over in inn.get("overs", []) for d in over["deliveries"] for p in delivery_parse_problems(d)]
    target = regular[1].get("target", {}) if len(regular) >= 2 else {}

    reasons = []  # every rule that matches, in the contract's table order
    if outcome.get("result") == "no result":
        reasons.append("no_result")
    if outcome.get("result") == "tie":
        reasons.append("tie")
    if "method" in outcome:
        reasons.append("dls_or_revised_target")
    if info.get("overs", FULL_OVERS) < FULL_OVERS or target.get("overs", FULL_OVERS) < FULL_OVERS:
        reasons.append("reduced_overs")
    if len(regular) < 2 or problems:
        reasons.append("incomplete_data")

    row = {
        "match_id": match_id, "date": date, "season": season, "season_label": str(info["season"]),
        "split": split_of(season), "teams": " v ".join(info["teams"]), "venue": info["venue"],
        "city": info.get("city"), "n_dates": len(info["dates"]),
        "n_innings": len(m["innings"]), "n_super_over_innings": len(m["innings"]) - len(regular),
        "result": outcome.get("result") or "win", "method": outcome.get("method"),
        "winner": outcome.get("winner"), "eliminator": outcome.get("eliminator"),
        "reasons": reasons, "excluded_reason": reasons[0] if reasons else None,
        "parse_problems": problems,
        "target_runs": target.get("runs"), "target_overs": target.get("overs"),
    }
    if len(regular) >= 2:
        row.update(analyse_chase(regular, row))
    return row


def analyse_chase(regular: list[dict], row: dict) -> dict:
    first, chase = regular
    first_total = sum(d["runs"]["total"] for o in first["overs"] for d in o["deliveries"])
    target = chase.get("target", {}).get("runs", first_total + 1)

    runs = wickets = legal = 0
    deliveries = after_decided = 0
    decided_at = None
    short_or_long_overs = []
    for over_index, over in enumerate(chase["overs"]):
        legal_in_over = 0
        for d in over["deliveries"]:
            if decided_at is not None:
                after_decided += 1
            deliveries += 1
            runs += d["runs"]["total"]
            wickets += wickets_counted(d)
            if is_legal(d):
                legal += 1
                legal_in_over += 1
            if decided_at is None and (runs >= target or wickets >= 10 or legal >= FULL_BALLS):
                decided_at = deliveries
        is_last_over = over_index == len(chase["overs"]) - 1
        if legal_in_over > 6 or (legal_in_over < 6 and not is_last_over):
            short_or_long_overs.append(f"over {over_index}: {legal_in_over} legal balls")

    if runs >= target:
        end = "target_reached"
    elif wickets >= 10:
        end = "all_out"
    elif legal >= FULL_BALLS:
        end = "balls_exhausted"
    else:
        end = "undecided_by_contract_rules"

    chasing, defending = chase["team"], first["team"]
    expected_winner = chasing if end == "target_reached" else defending
    return {
        "chasing_team": chasing, "first_innings_total": first_total, "target_used": target,
        "target_matches_first_total_plus_1": target == first_total + 1,
        "chase_runs": runs, "chase_wickets": wickets, "chase_legal_balls": legal,
        "chase_deliveries": deliveries, "chase_end": end,
        "winner_consistent": row["winner"] == expected_winner if end != "undecided_by_contract_rules" else None,
        "deliveries_after_decided": after_decided,
        "chase_irregular_overs": short_or_long_overs,
        "chase_absent_hurt": chase.get("absent_hurt"),
        "chase_miscounted_overs": chase.get("miscounted_overs"),
        # state 0 + one per delivery, minus the deciding (terminal) delivery if the chase was decided
        "approx_non_terminal_states": 1 + deliveries - (1 if decided_at else 0),
    }


# --------------------------------------------------------------------------------------------------
# Whole-dataset tallies
# --------------------------------------------------------------------------------------------------

def schema_tallies(matches: list[tuple[str, dict]]) -> dict[str, Counter]:
    t: dict[str, Counter] = defaultdict(Counter)
    for _, m in matches:
        t["data_version"][m["meta"]["data_version"]] += 1
        t["info keys"].update(m["info"].keys())
        t["info.match_type / overs / balls_per_over"][
            f"{m['info']['match_type']} / {m['info'].get('overs')} / {m['info'].get('balls_per_over')}"] += 1
        t["innings per match (incl. super overs)"][len(m["innings"])] += 1
        for inn in m["innings"]:
            t["innings keys"].update(inn.keys())
            for over in inn["overs"]:
                for d in over["deliveries"]:
                    t["delivery keys"].update(d.keys())
                    t["extras combinations"]["+".join(sorted(d.get("extras", {}))) or "(none)"] += 1
                    t["runs keys"].update(d["runs"].keys())
                    t["wicket kinds"].update(w["kind"] for w in d.get("wickets", []))
                    t["wickets per delivery"][len(d.get("wickets", []))] += 1
    return t


def ball_number_validation(matches: list[tuple[str, dict]]) -> dict:
    """Compare derived 'over.ball_in_over' with Cricsheet's actual_delivery for every delivery."""
    total = agree = 0
    over_field_mismatch = 0
    mismatches = []
    for match_id, m in matches:
        for i, inn in enumerate(m["innings"]):
            for over_index, over in enumerate(inn["overs"]):
                if over["over"] != over_index:
                    over_field_mismatch += 1
            for over_index, ball, _, actual in derive_ball_numbers(inn):
                total += 1
                if actual == f"{over_index}.{ball}":
                    agree += 1
                else:
                    mismatches.append({"match_id": match_id, "innings": i + 1,
                                       "derived": f"{over_index}.{ball}", "actual_delivery": actual})
    return {"deliveries": total, "agree": agree, "mismatches": mismatches,
            "overs_whose_over_field_differs_from_position": over_field_mismatch}


def venue_groups(rows: list[dict]) -> dict[str, list[str]]:
    """Raw venues that share a name before the first comma (spelling/city variants)."""
    groups = defaultdict(set)
    for r in rows:
        base = re.sub(r"[^a-z0-9 ]", "", r["venue"].split(",")[0].lower()).strip()
        groups[base].add(r["venue"])
    return {k: sorted(v) for k, v in groups.items() if len(v) > 1}


# --------------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------------

def md_table(header: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join("" if c is None else str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def counter_line(c: Counter) -> str:
    return ", ".join(f"`{k}` {v}" for k, v in c.most_common())


def build_report(manifest: dict, rows: list[dict], schema: dict, balls: dict) -> str:
    usable = [r for r in rows if not r["reasons"]]
    excluded = [r for r in rows if r["reasons"]]
    s = []
    s.append("# M1 data inspection: Cricsheet IPL snapshot\n")
    s.append("Generated by `python ml/inspect_data.py` from the archive named in `data/manifest.yaml`. "
             "Do not edit by hand; rerun the script. Rules applied are those of `docs/contracts.md` "
             "revision 5, as written. Interpretation and open decisions: `ml/reports/m1-findings.md`.\n")

    s.append("## 1. Snapshot\n")
    s.append(md_table(["Field", "Value"], [
        ["Source", manifest["source"]["url"]],
        ["Upstream Last-Modified", manifest["source"]["http_last_modified"]],
        ["Retrieved (UTC)", manifest["retrieved_at"]],
        ["Archive", f"`{manifest['archive']['path']}`, {manifest['archive']['size_bytes']:,} bytes"],
        ["Archive checksum (verified)", f"`{manifest['archive']['checksum']}`"],
        ["Match files", manifest["contents"]["json_files"]],
        ["Cricsheet data_version", counter_line(schema["data_version"])],
        ["Date range", f"{min(r['date'] for r in rows)} to {max(r['date'] for r in rows)}"],
    ]) + "\n")

    s.append("## 2. Season coverage and exclusions (contract rev 5 rules)\n")
    s.append("Season = year of the first match date. `excluded_reason` = first matching rule in the "
             "contract's table order; overlaps are listed in section 3.\n")
    by_season = defaultdict(list)
    for r in rows:
        by_season[r["season"]].append(r)
    table = []
    for season in sorted(by_season):
        rs = by_season[season]
        reasons = Counter(r["excluded_reason"] for r in rs if r["reasons"])
        labels = sorted({r["season_label"] for r in rs})
        table.append([season, ", ".join(labels), rs[0]["split"], len(rs), sum(1 for r in rs if not r["reasons"])]
                     + [reasons.get(k, 0) or "" for k in REASONS])
    totals = Counter(r["excluded_reason"] for r in excluded)
    table.append(["**All**", "", "", len(rows), len(usable)] + [totals.get(k, 0) for k in REASONS])
    s.append(md_table(["Season", "Cricsheet label(s)", "Split", "Matches", "Usable"] + REASONS, table) + "\n")

    s.append("### Usable matches by split\n")
    split_rows = []
    for name, _ in SPLITS:
        rs = [r for r in usable if r["split"] == name]
        split_rows.append([name, len(rs), sum(r["approx_non_terminal_states"] for r in rs),
                           f"{sum(r['chase_end'] == 'target_reached' for r in rs) / len(rs):.3f}" if rs else ""])
    s.append(md_table(["Split", "Usable matches", "Non-terminal states (approx.)", "Chase win rate"], split_rows))
    s.append("\nState counts are computed from raw deliveries (state 0 + one per chase delivery, minus the "
             "deciding delivery); M3 computes them exactly.\n")

    s.append("## 3. Excluded matches\n")
    overlaps = [r for r in excluded if len(r["reasons"]) > 1]
    s.append(md_table(["Match", "Date", "Teams", "Rules matched", "Detail"], [
        [r["match_id"], r["date"], r["teams"], ", ".join(r["reasons"]),
         "; ".join(filter(None, [
             f"method {r['method']}" if r["method"] else "",
             f"target {r['target_runs']} in {r['target_overs']} overs" if r["target_overs"] not in (None, 20) else "",
             f"{r['n_innings']} innings" if r["n_innings"] != 2 else "",
             f"eliminator {r['eliminator']}" if r["eliminator"] else "",
             "; ".join(r["parse_problems"][:3])]))]
        for r in sorted(excluded, key=lambda r: r["date"])]) + "\n")
    s.append(f"Matches matching more than one rule: **{len(overlaps)}**"
             + (" (" + ", ".join(f"{r['match_id']}: {'+'.join(r['reasons'])}" for r in overlaps) + ")" if overlaps else "")
             + ".\n")

    s.append("## 4. Chase (second innings) checks on usable matches\n")
    ends = Counter(r["chase_end"] for r in usable)
    s.append(md_table(["Check", "Result"], [
        ["How the chase ended (contract terminal rules)", counter_line(ends)],
        ["`target.runs` present", f"{sum(r['target_runs'] is not None for r in usable)} / {len(usable)}"],
        ["`target.runs` == first-innings total + 1",
         f"{sum(r['target_matches_first_total_plus_1'] for r in usable)} / {len(usable)}"],
        ["Outcome winner consistent with the chase result",
         f"{sum(r['winner_consistent'] is True for r in usable)} / {len(usable)}"],
        ["Deliveries recorded after the chase was decided", sum(r["deliveries_after_decided"] for r in usable)],
        ["Chases with > 120 legal balls", sum(r["chase_legal_balls"] > FULL_BALLS for r in usable)],
        ["Chases with an over of != 6 legal balls (other than the last over)",
         sum(bool(r["chase_irregular_overs"]) for r in usable)],
        ["Chases with `miscounted_overs` metadata", sum(bool(r["chase_miscounted_overs"]) for r in usable)],
        ["Chases with `absent_hurt` metadata", sum(bool(r["chase_absent_hurt"]) for r in usable)],
    ]) + "\n")
    odd = [r for r in usable if r["chase_end"] == "undecided_by_contract_rules" or r["winner_consistent"] is False
           or not r["target_matches_first_total_plus_1"] or r["chase_irregular_overs"]
           or r["chase_legal_balls"] > FULL_BALLS or r["deliveries_after_decided"] or r["chase_absent_hurt"]]
    if odd:
        s.append("Usable matches with an irregular chase:\n")
        s.append(md_table(["Match", "Date", "Split", "Chasing team", "Target", "Chase", "End", "Winner OK",
                           "Irregular overs", "Metadata"], [
            [r["match_id"], r["date"], r["split"], r["chasing_team"],
             f"{r['target_used']} (1st inns {r['first_innings_total']})",
             f"{r['chase_runs']}/{r['chase_wickets']}, {r['chase_legal_balls']} legal balls",
             r["chase_end"], r["winner_consistent"], "; ".join(r["chase_irregular_overs"]),
             "; ".join(filter(None, [
                 f"miscounted_overs {r['chase_miscounted_overs']}" if r["chase_miscounted_overs"] else "",
                 f"absent_hurt {r['chase_absent_hurt']}" if r["chase_absent_hurt"] else ""]))]
            for r in sorted(odd, key=lambda r: r["date"])]) + "\n")

    s.append("## 5. Delivery numbering (`ball_in_over`)\n")
    s.append("Derived from delivery order only: `ball_in_over` = legal balls already bowled in the over + 1 "
             "(so a wide or no-ball shares the number of the next legal ball); the over index is the over's "
             "position in the innings. Compared with Cricsheet's `actual_delivery` (`\"<over>.<ball>\"`) "
             "for every delivery in every innings, super overs included.\n")
    s.append(md_table(["Check", "Result"], [
        ["Deliveries compared", f"{balls['deliveries']:,}"],
        ["Derived `over.ball` == `actual_delivery`", f"{balls['agree']:,}"],
        ["Mismatches", len(balls["mismatches"])],
        ["Overs whose `over` field differs from their position",
         balls["overs_whose_over_field_differs_from_position"]],
    ]) + "\n")
    if balls["mismatches"]:
        s.append(md_table(["Match", "Innings", "Derived", "actual_delivery"],
                          [[x["match_id"], x["innings"], x["derived"], x["actual_delivery"]]
                           for x in balls["mismatches"][:30]]) + "\n")

    s.append("## 6. Schema\n")
    s.append(md_table(["Item", "Values (count)"], [[k, counter_line(v)] for k, v in schema.items()
                                                    if k != "data_version"]) + "\n")
    s.append(md_table(["Field", "Values (count)"], [
        ["Matches with 2 dates", ", ".join(f"{r['match_id']} ({r['date']})" for r in rows if r["n_dates"] > 1)],
        ["`info.city` missing", sum(r["city"] is None for r in rows)],
        ["Season labels", counter_line(Counter(r["season_label"] for r in rows))],
    ]) + "\n")

    s.append("## 7. Team names (raw)\n")
    team_seasons = defaultdict(set)
    for r in rows:
        for t in r["teams"].split(" v "):
            team_seasons[t].add(r["season"])
    s.append(md_table(["Raw team name", "Seasons", "First", "Last"],
                      [[t, len(ys), min(ys), max(ys)] for t, ys in sorted(team_seasons.items())]) + "\n")

    s.append("## 8. Venue names (raw)\n")
    venue_rows = defaultdict(list)
    for r in rows:
        venue_rows[r["venue"]].append(r)
    train_venues = {r["venue"] for r in usable if r["split"] == "train"}
    s.append(md_table(["Raw venue", "Matches", "Seasons", "`info.city` values", "In usable train matches"], [
        [v, len(rs), f"{min(r['season'] for r in rs)}-{max(r['season'] for r in rs)}",
         ", ".join(f"{c} {n}" for c, n in Counter(r["city"] for r in rs).most_common()),
         "yes" if v in train_venues else "**no**"]
        for v, rs in sorted(venue_rows.items())]) + "\n")
    groups = venue_groups(rows)
    s.append("Automatically detected spelling/city variants (same name before the first comma): "
             + ("; ".join(" / ".join(f"`{v}`" for v in vs) for vs in groups.values()) or "none") + ".\n")
    for name, _ in SPLITS[1:]:
        unseen = sorted({r["venue"] for r in usable if r["split"] == name} - train_venues)
        s.append(f"- Raw venues in usable **{name}** matches not seen in usable train matches: "
                 + (", ".join(f"`{v}`" for v in unseen) or "none"))
    s.append("")
    return "\n".join(s)


def main() -> None:
    manifest = load_manifest(MANIFEST_PATH)
    matches = read_matches(manifest)
    rows = [analyse(mid, m) for mid, m in matches]
    schema = schema_tallies(matches)
    balls = ball_number_validation(matches)

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(build_report(manifest, rows, schema, balls), encoding="utf-8")

    DETAILS_DIR.mkdir(parents=True, exist_ok=True)
    columns = list(dict.fromkeys(k for r in rows for k in r))
    with (DETAILS_DIR / "matches.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns)
        writer.writeheader()
        writer.writerows({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()}
                         for r in rows)
    (DETAILS_DIR / "details.json").write_text(json.dumps(
        {"ball_number_validation": balls, "schema": {k: dict(v) for k, v in schema.items()}}, indent=1),
        encoding="utf-8")
    usable = sum(1 for r in rows if not r["reasons"])
    print(f"Inspected {len(rows)} matches ({usable} usable). Report: {REPORT_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
