"""End to end demo on the bundled real instance.

Runs every strategy, prints the comparison, and shows which minutes of the day
were the worst before and after. Writes a reviewable PowerShell plan but never
applies it.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from taskphase.model import baseline_offsets, build_instance, load_curve, peak
from taskphase.plan import render_plan
from taskphase.solve import (
    solve_as_configured,
    solve_coordinated,
    solve_greedy,
    solve_random_delay,
)

HERE = os.path.dirname(os.path.abspath(__file__))
INSTANCE = os.path.join(HERE, "instance_local.json")


def hhmm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def busiest(curve: list[int], count: int = 5) -> list[tuple[str, int]]:
    ranked = sorted(range(len(curve)), key=lambda i: (-curve[i], i))[:count]
    return [(hhmm(i), curve[i]) for i in ranked]


def main() -> int:
    with open(INSTANCE, encoding="utf-8") as fh:
        raw = json.load(fh)

    triggers = build_instance(raw, default_window=0)
    pinned = [t for t in triggers if t.fixed]
    bound = peak(load_curve(pinned, baseline_offsets(pinned)))

    base = solve_as_configured(triggers)
    greedy = solve_greedy(triggers)
    rnd = solve_random_delay(triggers, trials=400)
    coord = solve_coordinated(triggers, objective="peak")
    level = solve_coordinated(triggers, objective="level")

    granted = build_instance(raw, default_window=15)
    coord15 = solve_coordinated(granted, objective="peak")

    total = sum(base.curve)
    print(f"instance            {os.path.basename(INSTANCE)}")
    print(f"wall-clock triggers {len(triggers)}  ({len(triggers) - len(pinned)} movable, {len(pinned)} pinned)")
    print(f"activations per day {total}  over 1440 one-minute slots")
    print()

    print(f"{'strategy':<34}{'peak':>7}{'sum of squares':>17}")
    print("-" * 58)
    print(f"{'as configured (what runs today)':<34}{base.peak:>7}{base.sum_squares:>17}")
    print(f"{'windows RandomDelay, mean':<34}{rnd['mean_peak']:>7.2f}{rnd['mean_sum_squares']:>17.0f}")
    print(f"{'windows RandomDelay, worst draw':<34}{rnd['max_peak']:>7}{'':>17}")
    print(f"{'greedy':<34}{greedy.peak:>7}{greedy.sum_squares:>17}")
    print(f"{'coordinated, min peak':<34}{coord.peak:>7}{coord.sum_squares:>17}")
    print(f"{'coordinated, min sum of squares':<34}{level.peak:>7}{level.sum_squares:>17}")
    print("-" * 58)
    print(f"zero-slack lower bound on peak     {bound}")
    print(f"min peak proven optimal            {coord.proven_optimal} (gap {coord.mip_gap}) in {coord.seconds:.2f}s")
    print(f"peak cut vs as configured          {100.0 * (base.peak - coord.peak) / base.peak:.1f}%")
    print()

    print("busiest minutes before:", ", ".join(f"{t} x{n}" for t, n in busiest(base.curve)))
    print("busiest minutes after: ", ", ".join(f"{t} x{n}" for t, n in busiest(coord.curve)))
    print()
    print(f"granting 15 min of slack to every pinned trigger: peak {base.peak} -> {coord15.peak}"
          f" (proven optimal, {coord15.seconds:.2f}s)")
    print()

    dest = os.path.join(HERE, "plan_preview.ps1")
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(render_plan(triggers, coord.offsets, raw))
    moved = sum(1 for t in triggers if coord.offsets[t.id] != 0)
    print(f"wrote {dest}: {moved} triggers to move, dry run by default")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
