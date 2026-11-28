"""Command line interface for taskphase."""

from __future__ import annotations

import argparse
import json
import sys

from .extract import extract_live
from .model import HORIZON, baseline_offsets, load_curve, peak
from .plan import render_plan
from .solve import (
    solve_as_configured,
    solve_coordinated,
    solve_greedy,
    solve_random_delay,
)


def _cmd_extract(args: argparse.Namespace) -> int:
    data = extract_live(anonymize=not args.raw_names)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    print(f"wrote {args.out}: {data['trigger_count']} wall-clock triggers")
    return 0


def _cmd_analyze(args: argparse.Namespace) -> int:
    from .model import build_instance

    with open(args.instance, encoding="utf-8") as fh:
        raw = json.load(fh)
    triggers = build_instance(raw, default_window=args.default_window)
    if not triggers:
        print("no wall-clock triggers in instance", file=sys.stderr)
        return 1

    movable = [t for t in triggers if not t.fixed]
    pinned = [t for t in triggers if t.fixed]
    bound = peak(load_curve(pinned, baseline_offsets(pinned))) if pinned else 0

    base = solve_as_configured(triggers)
    greedy = solve_greedy(triggers)
    random_delay = solve_random_delay(triggers, trials=args.trials)
    best = solve_coordinated(triggers, objective=args.objective, time_limit=args.time_limit)

    print(f"instance            {args.instance}")
    print(f"triggers            {len(triggers)} ({len(movable)} movable, {len(pinned)} pinned)")
    print(f"activations per day {sum(len(t.activations(0 if 0 in t.patterns else min(t.candidates))) for t in triggers)}")
    print(f"horizon             {HORIZON} one-minute slots")
    print()
    print(f"{'strategy':<28}{'peak':>6}{'sum of squares':>18}")
    print("-" * 52)
    print(f"{'as configured':<28}{base.peak:>6}{base.sum_squares:>18}")
    print(f"{'windows random delay (mean)':<28}{random_delay['mean_peak']:>6.2f}{random_delay['mean_sum_squares']:>18.0f}")
    print(f"{'greedy':<28}{greedy.peak:>6}{greedy.sum_squares:>18}")
    print(f"{'coordinated':<28}{best.peak:>6}{best.sum_squares:>18}")
    print("-" * 52)
    print(f"zero-slack lower bound on peak: {bound}")
    print(f"proven optimal: {best.proven_optimal} (gap {best.mip_gap}) in {best.seconds:.2f}s")
    if base.peak:
        print(f"peak reduction vs as configured: {100.0 * (base.peak - best.peak) / base.peak:.1f}%")

    if args.plan:
        with open(args.plan, "w", encoding="utf-8") as fh:
            fh.write(render_plan(triggers, best.offsets, raw))
        print(f"wrote plan {args.plan} (dry run by default)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="taskphase",
        description="Coordinate Windows scheduled task start offsets.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ex = sub.add_parser("extract", help="read the live Task Scheduler")
    ex.add_argument("-o", "--out", default="instance.json")
    ex.add_argument("--raw-names", action="store_true", help="skip GUID and SID redaction")
    ex.set_defaults(func=_cmd_extract)

    an = sub.add_parser("analyze", help="solve and compare strategies")
    an.add_argument("instance")
    an.add_argument("--default-window", type=int, default=0,
                    help="minutes of slack to grant triggers that declare none")
    an.add_argument("--objective", choices=["peak", "level"], default="peak")
    an.add_argument("--trials", type=int, default=400)
    an.add_argument("--time-limit", type=float, default=300.0)
    an.add_argument("--plan", help="write a reviewable PowerShell plan here")
    an.set_defaults(func=_cmd_analyze)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
