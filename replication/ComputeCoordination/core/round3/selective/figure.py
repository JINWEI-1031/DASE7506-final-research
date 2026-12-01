"""Draw the published contrasts directly from the two frozen result tables."""
from __future__ import annotations

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MultipleLocator

HERE = Path(__file__).resolve().parent


def read(path, **filters):
    with (HERE / path).open(encoding="utf-8", newline="") as stream:
        rows = [row for row in csv.DictReader(stream)
                if row["metric"] == "priced_value" and row["comparator"] == "cold_rebid"
                and all(row[key] == value for key, value in filters.items())]
    if len(rows) != 2 or {row["budget"] for row in rows} != {"wide", "tight"}:
        raise ValueError(f"Expected one row per budget for {filters}")
    return {row["budget"]: row for row in rows}


def draw():
    original = read("results/paired_intervals.csv", stratum="overall_equal_strata",
                    arm="selective", selected_on_dev="True")
    shifted = read("results_future/prospective_intervals.csv", population="shifted",
                   source="prospective", primary="True")
    hidden = read("results_future/prospective_intervals.csv", population="hidden_draw",
                  source="prospective", primary="True")
    comparisons = [
        (3.9, "Selective model", "Four strata, equal weights", "contracts", original),
        (2.25, "Cheap rule · shifted mixture", "New mixture and handoff costs", "contracts", shifted),
        (1.05, "Cheap rule · hidden future", "Short permission assigned at random", "pairs", hidden),
    ]
    budgets = [("wide", 0.13, "#00608F", "o"), ("tight", -0.13, "#AD4E14", "s")]
    ink, muted, grid = "#1A2430", "#465464", "#DBE2E8"
    fig, ax = plt.subplots(figsize=(11, 5.15))
    fig.subplots_adjust(left=.34, right=.77, top=.79, bottom=.19)
    fig.text(.035, .94, "Early inquiry versus cold local rebidding",
             fontsize=23, color=ink, weight="bold")
    fig.text(.035, .88, "Final task value after handoff and all packet and byte charges",
             fontsize=12, color=muted)
    fig.legend([Line2D([], [], color=c, marker=m, lw=1.8) for _, _, c, m in budgets],
               ["Wide budget", "Tight budget"], loc="upper left",
               bbox_to_anchor=(.026, .856), ncol=2, frameon=False)

    ax.set_axisbelow(True)
    ax.grid(axis="x", color=grid, linewidth=.8)
    ax.axvline(0, color="#3F4C57", linestyle=(0, (4, 3)), linewidth=1.3)
    ax.axhline(3.25, color=grid, linewidth=1)
    ax.set_ylim(.55, 4.57)
    ax.set_yticks([])
    ax.xaxis.set_major_locator(MultipleLocator(.1))
    ax.set_xlabel("Mean social net-value difference (simulated value units per contract)", labelpad=11)
    ax.tick_params(axis="x", colors=muted)
    for spine in ("top", "left", "right"):
        ax.spines[spine].set_visible(False)
    ax.spines["bottom"].set_color(grid)
    ax.text(1.045, 4.42, "Mean [95% CI]", transform=ax.get_yaxis_transform(),
            fontsize=10, color=muted, weight="bold")

    def left(y, text, **kwargs):
        ax.text(-.71, y, text, transform=ax.get_yaxis_transform(), va="center", **kwargs)

    left(4.44, "MAIN HOLDOUT · DEV-SELECTED BASELINE", fontsize=9, color=muted, weight="bold")
    left(2.87, "PROSPECTIVE VALIDATION", fontsize=9, color=muted, weight="bold")
    bounds = [0.]
    for y, label, scope, unit, rows in comparisons:
        n = int(rows["wide"]["contracts"])
        if n != int(rows["tight"]["contracts"]):
            raise ValueError("Budgets must score the same contracts")
        left(y + .09, label, fontsize=12, color=ink, weight="bold")
        left(y - .15, f"{scope} · {n:,} {unit}", fontsize=9.25, color=muted)
        for budget, offset, color, marker in budgets:
            mean, low, high = (float(rows[budget][key]) for key in ("delta", "low95", "high95"))
            bounds.extend((low, high))
            ax.errorbar(mean, y + offset, xerr=[[mean - low], [high - mean]],
                        fmt=marker, color=color, markersize=6.5, capsize=3.5, linewidth=2)
            ax.text(1.045, y + offset, f"{mean:+.3f} [{low:+.3f}, {high:+.3f}]".replace("-", "−"),
                    transform=ax.get_yaxis_transform(), va="center", color=color, fontsize=9.25)
    padding = .05 * (max(bounds) - min(bounds))
    ax.set_xlim(min(bounds) - padding, max(bounds) + padding)
    fig.text(.035, .055, "Whiskers show 95% intervals from paired bootstrap resampling of 16 seed clusters per test.",
             fontsize=10, color=muted)
    fig.savefig(HERE / "figure.png", dpi=240)


if __name__ == "__main__":
    draw()
