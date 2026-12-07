"""M4 report helpers: reliability diagrams and Markdown tables (used by train_models.py and evaluate_test.py)."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

# Default validated categorical palette, slots 1 and 2 (dataviz reference palette); neutral grey reference.
SERIES = [("#257de0", "o"), ("#f47230", "s")]
REFERENCE = "#8a8a8a"
TEXT, GRID = "#1f1f1f", "#e7e7e7"


def reliability_plot(path: Path, title: str, curves: list[tuple[str, list[dict]]], base_rate: float | None,
                     direct_labels: bool = True) -> None:
    """Observed win rate against mean predicted probability per bin; marker area ~ state count. Curves that end
    close together get colliding end labels: pass direct_labels=False to rely on the legend alone."""
    fig, (ax, hist) = plt.subplots(2, 1, figsize=(6.4, 7.2), height_ratios=[3, 1], sharex=True,
                                   constrained_layout=True)
    ax.plot([0, 1], [0, 1], color=REFERENCE, linewidth=1, linestyle="--", label="perfect calibration")
    if base_rate is not None:
        ax.axhline(base_rate, color=REFERENCE, linewidth=1, linestyle=":", label=f"training base rate {base_rate:.3f}")
    width = 0.1 / max(1, len(curves))
    for i, (name, bins) in enumerate(curves):
        color, marker = SERIES[i % len(SERIES)]
        pts = [b for b in bins if b["count"]]
        xs, ys = [b["mean_predicted"] for b in pts], [b["observed"] for b in pts]
        total = sum(b["count"] for b in pts)
        sizes = [20 + 400 * b["count"] / total for b in pts]
        ax.plot(xs, ys, color=color, linewidth=2, zorder=2)
        ax.scatter(xs, ys, s=sizes, color=color, marker=marker, edgecolor="white", linewidth=1.5, zorder=3, label=name)
        if direct_labels:
            offset = (-10, -18) if i % 2 == 0 else (-12, 10)  # alternate sides so labels never collide
            ax.annotate(name, (xs[-1], ys[-1]), textcoords="offset points", xytext=offset, ha="right", color=TEXT,
                        fontsize=9)
        lefts = [float(b["bin"].split("-")[0]) + i * width for b in bins]
        hist.bar(lefts, [b["count"] for b in bins], width=width * 0.9, align="edge", color=color, label=name)
    for a in (ax, hist):
        a.grid(color=GRID, linewidth=0.8)
        a.set_axisbelow(True)
        for side in ("top", "right"):
            a.spines[side].set_visible(False)
        a.tick_params(colors=TEXT, labelsize=9)
    ax.set(xlim=(0, 1), ylim=(0, 1), ylabel="observed chase win rate")
    ax.set_title(title, color=TEXT, fontsize=11, loc="left")
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    hist.set(xlabel="predicted probability that the chasing team wins (10 equal-width bins)", ylabel="states")
    fig.savefig(path, dpi=110, metadata={"Software": None})
    plt.close(fig)


def table(header: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def f4(x) -> str:
    return "–" if x is None else f"{x:.4f}"


def pct(x) -> str:
    return "–" if x is None else f"{100 * x:.1f}%"


def improvement(model: float, base: float) -> str:
    return f"{100 * (base - model) / base:.1f}%"


def metric_rows(entries: list[tuple[str, dict]], base: dict | None = None) -> list[list]:
    """Rows: name, match-weighted LL/Brier/acc, state-weighted LL/Brier/acc, ECE (state, match), n."""
    rows = []
    for name, m in entries:
        mw, sw = m["match_weighted"], m["state_weighted"]
        row = [name, f4(mw["log_loss"]), f4(mw["brier"]), pct(mw["accuracy"]),
               f4(sw["log_loss"]), f4(sw["brier"]), pct(sw["accuracy"])]
        if "ece" in m:
            row += [f4(m["ece"]["state_weighted"]), f4(m["ece"]["match_weighted"])]
        else:
            row += ["–", "–"]
        if base is not None:
            row += [improvement(mw["log_loss"], base["match_weighted"]["log_loss"]),
                    improvement(mw["brier"], base["match_weighted"]["brier"])]
        row += [m["n_matches"], f"{m['n_states']:,}"]
        rows.append(row)
    return rows


METRIC_HEADER = ["Model", "MW log-loss", "MW Brier", "MW accuracy", "SW log-loss", "SW Brier", "SW accuracy",
                 "ECE (states)", "ECE (matches)"]


def metric_header(with_base: bool) -> list[str]:
    extra = ["MW log-loss vs base", "MW Brier vs base"] if with_base else []
    return METRIC_HEADER + extra + ["Matches", "States"]


def calibration_rows(curves: list[tuple[str, list[dict]]]) -> tuple[list[str], list[list]]:
    header = ["Bin"]
    for name, _ in curves:
        header += [f"{name} states", f"{name} mean predicted", f"{name} observed"]
    rows = []
    for i in range(len(curves[0][1])):
        row = [curves[0][1][i]["bin"]]
        for _, bins in curves:
            b = bins[i]
            row += [f"{b['count']:,}", f4(b["mean_predicted"]), f4(b["observed"])]
        rows.append(row)
    return header, rows


def group_rows(groups_by_model: list[tuple[str, dict]], family: str) -> tuple[list[str], list[list]]:
    header = ["Group", "States", "Matches"]
    for name, _ in groups_by_model:
        header += [f"{name} log-loss", f"{name} Brier", f"{name} accuracy", f"{name} mean predicted"]
    header += ["Observed win rate"]
    rows = []
    first = groups_by_model[0][1][family]
    for i, g in enumerate(first):
        if not g["n_states"]:
            rows.append([g["group"], 0, 0] + ["–"] * (4 * len(groups_by_model) + 1))
            continue
        row = [g["group"], f"{g['n_states']:,}", g["n_matches"]]
        for _, groups in groups_by_model:
            r = groups[family][i]
            row += [f4(r["log_loss"]), f4(r["brier"]), pct(r["accuracy"]), f4(r["mean_predicted"])]
        rows.append(row + [f4(g["observed"])])
    return header, rows


def venue_rows(venues_by_model: list[tuple[str, dict]]) -> tuple[list[str], list[list]]:
    header = ["Venue", "Matches", "States"]
    for name, _ in venues_by_model:
        header += [f"{name} MW log-loss", f"{name} MW Brier", f"{name} MW accuracy"]
    first = venues_by_model[0][1]
    names = [v["venue"] for v in first["unseen_venues"]] + list(first["groups"])
    rows = []
    for venue in names:
        entries = []
        for _, v in venues_by_model:
            found = next((x for x in v["unseen_venues"] if x["venue"] == venue), None) or v["groups"][venue]
            entries.append(found)
        label = venue if venue in first["groups"] else f"{venue} (unseen)"
        row = [f"**{label}**" if venue in first["groups"] else label, entries[0]["n_matches"],
               f"{entries[0]['n_states']:,}"]
        for e in entries:
            mw = e["match_weighted"]
            row += [f4(mw["log_loss"]), f4(mw["brier"]), pct(mw["accuracy"])]
        rows.append(row)
    return header, rows
