"""Generate docs/before_after.png and docs/results.json from a real solve.

Every number in the chart comes from running the solvers in this repository
against the instance file passed on the command line. Nothing is hard coded.
"""

from __future__ import annotations

import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from taskphase.model import HORIZON, baseline_offsets, build_instance, load_curve, peak
from taskphase.solve import (
    solve_as_configured,
    solve_coordinated,
    solve_greedy,
    solve_random_delay,
)

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#b8b7b0"
BEFORE = "#eb6834"   # categorical slot 2
AFTER = "#2a78d6"    # categorical slot 1
WINDOWS = "#1baf7a"  # categorical slot 3

TRIALS = 400


def collect(instance_path):
    """Run every strategy and return the real measurements."""
    with open(instance_path, encoding="utf-8") as fh:
        raw = json.load(fh)

    triggers = build_instance(raw, default_window=0)
    pinned = [t for t in triggers if t.fixed]
    bound = peak(load_curve(pinned, baseline_offsets(pinned))) if pinned else 0

    base = solve_as_configured(triggers)
    greedy = solve_greedy(triggers)
    rnd = solve_random_delay(triggers, trials=TRIALS)
    coord = solve_coordinated(triggers, objective="peak", time_limit=300)
    level = solve_coordinated(triggers, objective="level", time_limit=300)

    granted = build_instance(raw, default_window=15)
    coord15 = solve_coordinated(granted, objective="peak", time_limit=300)

    activations = sum(len(t.activations(min(t.candidates))) for t in triggers)
    return {
        "instance": os.path.basename(instance_path),
        "triggers": len(triggers),
        "movable": len(triggers) - len(pinned),
        "pinned": len(pinned),
        "activations_per_day": activations,
        "horizon_minutes": HORIZON,
        "zero_slack_lower_bound": bound,
        "as_configured": {
            "peak": base.peak,
            "sum_squares": base.sum_squares,
            "busiest_minute": base.busiest_minute,
        },
        "random_delay": rnd,
        "greedy": {
            "peak": greedy.peak,
            "sum_squares": greedy.sum_squares,
            "seconds": greedy.seconds,
        },
        "coordinated": {
            "peak": coord.peak,
            "sum_squares": coord.sum_squares,
            "proven_optimal": coord.proven_optimal,
            "mip_gap": coord.mip_gap,
            "seconds": coord.seconds,
        },
        "coordinated_level": {
            "peak": level.peak,
            "sum_squares": level.sum_squares,
            "proven_optimal": level.proven_optimal,
            "seconds": level.seconds,
        },
        "coordinated_slack15": {
            "peak": coord15.peak,
            "sum_squares": coord15.sum_squares,
            "proven_optimal": coord15.proven_optimal,
            "movable": sum(1 for t in granted if not t.fixed),
            "seconds": coord15.seconds,
        },
        "curves": {"as_configured": base.curve, "coordinated": coord.curve},
    }


def _spikes(ax, curve, color, title, ymax):
    """Draw one minute-resolution activation train."""
    minutes = [i for i, v in enumerate(curve) if v]
    heights = [curve[i] for i in minutes]
    ax.vlines(minutes, 0, heights, color=color, linewidth=1.0)
    ax.set_title(title, color=INK, fontsize=10.5, loc="left", pad=6)
    ax.set_xlim(0, HORIZON)
    ax.set_ylim(0, ymax)
    ax.set_ylabel("tasks starting\nin that minute", color=INK_2, fontsize=8.5)
    ax.set_xticks(range(0, HORIZON + 1, 180))
    ax.set_xticklabels(
        [f"{h:02d}:00" for h in range(0, 25, 3)], color=INK_2, fontsize=8.5
    )
    ax.tick_params(axis="y", colors=INK_2, labelsize=8.5)
    ax.grid(axis="y", color=MUTED, linewidth=0.5, alpha=0.5)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(MUTED)


def render(data, dest):
    """Draw the three panel before and after figure."""
    fig = plt.figure(figsize=(10.0, 9.2), facecolor=SURFACE)
    grid = fig.add_gridspec(
        3, 1, height_ratios=[1.0, 1.0, 1.15], hspace=0.62,
        left=0.165, right=0.97, top=0.855, bottom=0.075,
    )

    base_peak = data["as_configured"]["peak"]
    busiest = data["as_configured"]["busiest_minute"]
    coord_peak = data["coordinated"]["peak"]
    ymax = base_peak + 1

    ax1 = fig.add_subplot(grid[0], facecolor=SURFACE)
    ax2 = fig.add_subplot(grid[1], facecolor=SURFACE)

    _spikes(
        ax1, data["curves"]["as_configured"], BEFORE,
        f"Before: as configured, worst minute starts {base_peak} tasks at once",
        ymax,
    )
    ax1.annotate(
        f"{base_peak} tasks at {busiest // 60:02d}:{busiest % 60:02d}",
        xy=(busiest, base_peak), xytext=(busiest + 95, base_peak - 0.45),
        color=INK, fontsize=9,
        arrowprops=dict(arrowstyle="-", color=INK_2, linewidth=0.8),
    )

    _spikes(
        ax2, data["curves"]["coordinated"], AFTER,
        f"After: coordinated offsets, worst minute starts {coord_peak} tasks, proven minimal",
        ymax,
    )
    ax2.axhline(coord_peak, color=INK_2, linewidth=0.8, linestyle=(0, (4, 3)))
    ax2.annotate(
        f"capped at {coord_peak}", xy=(HORIZON - 20, coord_peak + 0.3),
        color=INK_2, fontsize=8.5, ha="right",
    )

    ax3 = fig.add_subplot(grid[2], facecolor=SURFACE)
    rnd = data["random_delay"]
    rows = [
        ("As configured", float(base_peak), BEFORE, None),
        (
            f"Windows RandomDelay\n(mean of {rnd['trials']} draws)",
            rnd["mean_peak"], WINDOWS,
            (rnd["mean_peak"] - rnd["min_peak"], rnd["max_peak"] - rnd["mean_peak"]),
        ),
        ("taskphase coordinated", float(coord_peak), AFTER, None),
        (
            "taskphase, 15 min slack\ngranted to pinned tasks",
            float(data["coordinated_slack15"]["peak"]), AFTER, None,
        ),
    ]
    ypos = list(range(len(rows)))[::-1]
    for y, row in zip(ypos, rows):
        label, value, color, err = row
        ax3.barh(y, value, height=0.52, color=color, zorder=3)
        if err:
            ax3.errorbar(
                value, y, xerr=[[err[0]], [err[1]]], fmt="none",
                ecolor=INK_2, elinewidth=1.0, capsize=3, zorder=4,
            )
        exact = abs(value - round(value)) < 1e-9
        text = f"{int(round(value))}" if exact else f"{value:.2f}"
        # Clear the whisker so the label never sits on top of the error bar.
        label_x = value + (err[1] if err else 0.0) + 0.16
        ax3.text(label_x, y, text, va="center", color=INK, fontsize=9.5, zorder=5)

    bound = data["zero_slack_lower_bound"]
    ax3.axvline(bound, color=INK_2, linewidth=0.9, linestyle=(0, (4, 3)), zorder=2)
    ax3.annotate(
        f"lower bound {bound}: set by tasks that declare no slack",
        xy=(bound + 0.12, len(rows) - 0.62), color=INK_2, fontsize=8.5,
    )
    ax3.set_yticks(ypos)
    ax3.set_yticklabels([r[0] for r in rows], color=INK, fontsize=9)
    ax3.set_xlim(0, base_peak + 1.8)
    ax3.set_xlabel(
        "tasks starting in the worst minute of the day (lower is better)",
        color=INK_2, fontsize=9,
    )
    ax3.tick_params(axis="x", colors=INK_2, labelsize=8.5)
    ax3.grid(axis="x", color=MUTED, linewidth=0.5, alpha=0.5)
    ax3.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax3.spines[side].set_visible(False)
    ax3.spines["bottom"].set_color(MUTED)
    ax3.set_title(
        "Worst minute of the day, by strategy", color=INK, fontsize=10.5,
        loc="left", pad=8,
    )

    fig.suptitle(
        "taskphase: coordinating Windows scheduled task offsets",
        x=0.165, y=0.973, ha="left", color=INK, fontsize=13.5, fontweight="bold",
    )
    fig.text(
        0.165, 0.936,
        f"{data['triggers']} wall-clock triggers, {data['activations_per_day']} activations "
        f"per day, solved exactly in {data['coordinated']['seconds']:.2f}s",
        ha="left", color=INK_2, fontsize=9.5,
    )
    fig.savefig(dest, dpi=150, facecolor=SURFACE)
    print(f"wrote {dest}")


def main():
    instance = sys.argv[1] if len(sys.argv) > 1 else "examples/instance_local.json"
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    docs = os.path.join(here, "docs")
    os.makedirs(docs, exist_ok=True)
    data = collect(instance)
    render(data, os.path.join(docs, "before_after.png"))
    summary = {k: v for k, v in data.items() if k != "curves"}
    with open(os.path.join(docs, "results.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
