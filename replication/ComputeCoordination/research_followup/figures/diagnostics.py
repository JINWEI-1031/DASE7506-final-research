"""Render four diagnostics directly from archived module summaries."""
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator

HERE = Path(__file__).resolve().parent
BLUE = "#205477"
INK = "#142333"
SOFT = "#4b6070"
LIGHT = "#b8c7cd"
RUST = "#a7412c"
PALE = "#e7edf1"


def read(file):
    return json.loads((HERE.parent / file).read_text(encoding="utf-8"))


def init_axis(ax):
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color(LIGHT)
    ax.tick_params(axis="y", length=0, pad=8)
    ax.tick_params(axis="x", length=3, color=LIGHT)
    ax.set_axisbelow(True)


def forest(ax, rows, xlim, step):
    init_axis(ax)
    ax.set_xlim(xlim)
    ax.xaxis.set_major_locator(MultipleLocator(step))
    ax.grid(axis="x", color=PALE, linewidth=0.65)
    ax.axvline(0, color=SOFT, linewidth=1.0, linestyle=(0, (3, 2)), zorder=1)
    positions = range(len(rows))
    ax.set_yticks(positions, [row[0] for row in rows])
    ax.set_ylim(len(rows) - 0.48, -0.54)
    for y, (_, mean, interval, highlight) in enumerate(rows):
        low, high = interval
        color = INK if highlight else BLUE
        ax.errorbar(mean, y, xerr=[[mean - low], [high - mean]], color=color, linewidth=1.65,
                    marker="D" if highlight else "o", markersize=5, capsize=3, zorder=3)


def native_panel(ax):
    data = read("native/results/summary.json")["primary"]
    init_axis(ax)
    ax.barh([0, 1], [data["first"], data["second"]], color=[BLUE, LIGHT], height=0.43)
    ax.set_xlim(0, data["n"] + 2)
    ax.set_ylim(1.52, -0.58)
    ax.set_xticks([0, 12, 24, 36, 48])
    ax.grid(axis="x", color=PALE, linewidth=0.65)
    ax.set_yticks([0, 1], ["Executable advance", "Inert advance"])
    for y, key in enumerate(("first", "second")):
        ax.text(data[key] - 1.3, y, f"{data[key]}/{data['n']}", ha="right", va="center",
                fontsize=9, fontweight="bold", color="white" if y == 0 else INK)
    ax.set_xlabel("Timely target completions (count)")
    return data


def dispatch_panel(ax):
    data = read("dispatch/results.json")["fresh"]
    rules = (("No check", "none"), ("Exact duration", "exact"),
             ("Underestimate by 1 tick", "short"), ("Overestimate by 1 tick", "long"))
    rows = []
    for label, key in rules:
        selected, = [item for item in data[key] if item["byte_price"] == 0 and item["failed_tick_price"] == 1]
        rows.append((label, selected["estimate"], selected["interval"], key == "exact"))
    forest(ax, rows, (-0.111, 0.151), 0.05)
    ax.set_xlabel("Proactive send − wait (net utility / contract)")


def adaptive_panel(ax):
    data = read("wait_option/results/summary.json")["latency"]["0"]
    contrasts = (("Passive fallback", "passive"), ("One-shot at wait tick\nwith real status", "at_wait_tick"),
                 ("Strongest one-shot\nat entry", data["best_one_stage"]))
    rows = [(label, data["adaptive_minus"][key]["mean"], data["adaptive_minus"][key]["ci95"],
             key == data["best_one_stage"]) for label, key in contrasts]
    forest(ax, rows, (-0.055, 0.229), 0.05)
    ax.set_xlabel("Two-stage policy − comparator (net utility / contract)")


def model_panel(ax):
    models = read("model/results/summary.json")["all"]["models"]
    names = ("deepseek", "qwen")
    components = (("Over-action", "excess_loss", BLUE, None),
                  ("Under-action", "shortfall_loss", RUST, None),
                  ("Price order", "order_loss", "white", "////"))
    init_axis(ax)
    ax.set_xlim(0, 0.51)
    ax.set_ylim(1.52, -0.56)
    ax.set_yticks([0, 1], ("DeepSeek", "Qwen"))
    ax.xaxis.set_major_locator(MultipleLocator(0.1))
    ax.grid(axis="x", color=PALE, linewidth=0.65)
    handles = []
    for index, (label, key, color, hatch) in enumerate(components):
        values = [models[name][key]["mean"] for name in names]
        left = [sum(models[name][other[1]]["mean"] for other in components[:index]) for name in names]
        bars = ax.barh([0, 1], values, left=left, label=label, color=color, hatch=hatch, height=0.42,
                       edgecolor=INK if hatch else color, linewidth=0.7 if hatch else 0)
        handles.append(next(bar for bar, value in zip(bars, values) if value > 0))
        for bar, value in zip(bars, values):
            bar.set_visible(value > 0)
    for y, name in enumerate(names):
        total = models[name]["raw_loss"]["mean"]
        assert abs(total - sum(models[name][component[1]]["mean"] for component in components)) < 1e-9
        ax.text(total + 0.013, y, f"{total:.3f}", ha="left", va="center", fontweight="bold", fontsize=9)
    ax.set_xlabel("Mean regret (expected utility / priced decision)")
    return handles, [component[0] for component in components]


def main():
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9.5, "text.color": INK,
                         "axes.labelcolor": INK, "xtick.color": SOFT, "ytick.color": INK,
                         "axes.labelpad": 7, "pdf.fonttype": 42})
    fig = plt.figure(figsize=(10.7, 6.7), facecolor="white")
    left, right, width = 0.185, 0.708, 0.259
    upper, lower, height = 0.575, 0.149, 0.235
    a = fig.add_axes((left, upper, width, height))
    b = fig.add_axes((right, upper, width, height))
    c = fig.add_axes((left, lower, width, height))
    d = fig.add_axes((right, lower, width, height))
    native = native_panel(a)
    dispatch_panel(b)
    adaptive_panel(c)
    handles, labels = model_panel(d)

    fig.text(0.047, 0.950, "When does earlier coordination help?", fontsize=17, fontweight="bold")
    headers = ((0.047, 0.877, "A", "Executable information under CPU contention"),
               (0.555, 0.877, "B", "Pre-dispatch deadline check"),
               (0.047, 0.451, "C", "Waiting for new information"),
               (0.555, 0.451, "D", "Where price-panel regret comes from"))
    for x, y, letter, title in headers:
        fig.text(x, y, letter, color=BLUE, fontweight="bold", fontsize=11.5)
        fig.text(x + 0.027, y, title, fontweight="bold", fontsize=11.5)
    fig.text(0.047, 0.844, f"{native['n']} paired blocks · 263 offer bytes per arm", color=SOFT)
    fig.text(0.047, 0.813, f"Discordant pairs   {native['first_only']} helpful   ·   {native['second_only']} harmful",
             color=INK, fontweight="bold", fontsize=8.5)
    fig.text(0.555, 0.844, "96 fresh seed clusters · paired 95% intervals", color=SOFT)
    fig.text(0.047, 0.414, "Zero decision latency · 256 held-out seed clusters", color=SOFT)
    fig.text(0.555, 0.414, "24 archived templates · three prices per template", color=SOFT)
    fig.legend(handles, labels, loc="lower left", bbox_to_anchor=(0.553, 0.022), ncols=3,
               frameon=False, columnspacing=1.35, handletextpad=0.5, handlelength=1.5, fontsize=8.5)
    fig.savefig(HERE / "coordination_diagnostics.pdf", metadata={"CreationDate": None, "ModDate": None})
    fig.savefig(HERE / "coordination_diagnostics.png", dpi=250)
    plt.close(fig)


if __name__ == "__main__":
    main()
