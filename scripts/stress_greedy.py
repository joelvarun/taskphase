"""Measure where the greedy heuristic stops being optimal.

Greedy placement into the currently emptiest slot is optimal for triggers that
fire once per day: that is the classic unit-job-with-windows result. It stops
being optimal once one offset controls many activations, which is what a
repetition interval does. This script measures the gap on synthetic instances
so the claim in the README is a measurement rather than an assertion.
"""

from __future__ import annotations

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from taskphase.model import build_instance
from taskphase.solve import solve_coordinated, solve_greedy

CASES = [
    ("single fire per day", [None], 60, 90),
    ("hourly repetition", [30, 60], 60, 100),
    ("dense repetition, 15 to 30 min", [15, 20, 30], 30, 60),
    ("very dense repetition, 10 to 15 min", [10, 12, 15], 20, 80),
    ("extreme repetition, 5 to 10 min", [5, 6, 10], 15, 45),
]


def synth(count: int, seed: int, intervals: list[int | None], max_window: int) -> dict:
    """Build a synthetic instance with the given repetition profile."""
    rng = random.Random(seed)
    triggers = []
    for i in range(count):
        base = rng.randrange(1440)
        window = rng.choice([0, 5, 15, max_window])
        interval = rng.choice(intervals)
        triggers.append(
            {
                "task_name": f"t{i}",
                "task_path": "\\synthetic\\",
                "start": f"2026-01-01T{base // 60:02d}:{base % 60:02d}:00",
                "random_delay": None if window == 0 else f"PT{window}M",
                "rep_interval": None if interval is None else f"PT{interval}M",
                "rep_duration": None,
            }
        )
    return {"triggers": triggers}


def main() -> int:
    seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    print(f"{'profile':<38}{'greedy suboptimal':>20}{'worst excess':>14}")
    print("-" * 72)
    for label, intervals, max_window, count in CASES:
        losses = solved = worst = 0
        for seed in range(seeds):
            triggers = build_instance(synth(count, seed, intervals, max_window))
            greedy = solve_greedy(triggers)
            exact = solve_coordinated(triggers, objective="peak", time_limit=90)
            if not exact.proven_optimal:
                continue
            solved += 1
            if greedy.peak > exact.peak:
                losses += 1
                worst = max(worst, greedy.peak - exact.peak)
        print(f"{label:<38}{f'{losses}/{solved}':>20}{worst:>14}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
