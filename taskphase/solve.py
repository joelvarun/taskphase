"""Offset assignment solvers.

Three strategies are compared on the same instance with the same per-trigger
offset budgets:

as_configured    every trigger at offset zero, which is what the machine runs
random_delay     each trigger draws its own uniform offset, which is what the
                 Windows RandomDelay field does today
coordinated      one joint assignment solved to proven optimality by HiGHS

The coordinated solver is exact. Minimising the peak is a min-max integer
program. Minimising the sum of squared per-minute load is linearised exactly,
because a convex piecewise-linear cost with increasing slopes is always filled
in slope order by an optimal solution.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.optimize import Bounds, LinearConstraint, milp

from .model import HORIZON, Trigger, baseline_offsets, load_curve, peak, sum_squares


@dataclass
class Solution:
    """An offset assignment and the load curve it produces."""

    name: str
    offsets: dict[str, int]
    curve: list[int]
    peak: int
    sum_squares: int
    proven_optimal: bool = False
    mip_gap: float | None = None
    seconds: float = 0.0

    @property
    def busiest_minute(self) -> int:
        return int(np.argmax(self.curve))


def _columns(triggers: list[Trigger]) -> list[tuple[int, int]]:
    """Flat list of (trigger index, offset) decision columns."""
    cols: list[tuple[int, int]] = []
    for i, trig in enumerate(triggers):
        for offset in trig.candidates:
            cols.append((i, offset))
    return cols


def _incidence(triggers: list[Trigger], cols: list[tuple[int, int]]) -> sp.csc_matrix:
    """Slot-by-column incidence matrix. Entry (s, c) counts activations."""
    rows, cidx, vals = [], [], []
    for c, (i, offset) in enumerate(cols):
        counts: dict[int, int] = {}
        for slot in triggers[i].activations(offset):
            counts[slot] = counts.get(slot, 0) + 1
        for slot, count in counts.items():
            rows.append(slot)
            cidx.append(c)
            vals.append(float(count))
    return sp.csc_matrix((vals, (rows, cidx)), shape=(HORIZON, len(cols)))


def _assignment(triggers: list[Trigger], cols: list[tuple[int, int]]) -> sp.csc_matrix:
    """One row per trigger, selecting exactly one of its offset columns."""
    rows = [i for (i, _) in cols]
    cidx = list(range(len(cols)))
    vals = [1.0] * len(cols)
    return sp.csc_matrix((vals, (rows, cidx)), shape=(len(triggers), len(cols)))


def _decode(triggers: list[Trigger], cols: list[tuple[int, int]], x: np.ndarray) -> dict[str, int]:
    """Read one offset per trigger out of a solver vector."""
    best: dict[int, tuple[float, int]] = {}
    for c, (i, offset) in enumerate(cols):
        weight = float(x[c])
        if i not in best or weight > best[i][0]:
            best[i] = (weight, offset)
    return {trig.id: best[i][1] for i, trig in enumerate(triggers)}


def solve_coordinated(
    triggers: list[Trigger],
    objective: str = "peak",
    time_limit: float = 300.0,
) -> Solution:
    """Solve the joint offset assignment exactly with HiGHS.

    Objective "peak" minimises the worst minute of the day. Objective "level"
    minimises the sum of squared per-minute load, which flattens the whole day
    instead of only the single worst minute.
    """
    started = time.perf_counter()
    cols = _columns(triggers)
    ncols = len(cols)
    incidence = _incidence(triggers, cols)
    assign = _assignment(triggers, cols)
    ntrig = len(triggers)

    if objective == "peak":
        obj = np.concatenate([np.zeros(ncols), np.ones(1)])
        # load(s) - z <= 0 for every minute s
        cap = sp.hstack([incidence, -np.ones((HORIZON, 1))], format="csc")
        pick = sp.hstack([assign, sp.csc_matrix((ntrig, 1))], format="csc")
        constraints = [
            LinearConstraint(pick, 1, 1),
            LinearConstraint(cap, -np.inf, 0),
        ]
        integrality = np.concatenate([np.ones(ncols), np.zeros(1)])
        lower = np.zeros(ncols + 1)
        upper = np.concatenate([np.ones(ncols), [np.inf]])
    elif objective == "level":
        # Exact linearisation of sum_s load_s^2 by unit increments with slopes
        # 1, 3, 5, ... Increasing slopes mean an optimal solution fills the
        # cheap increments first, so sum_j y(s,j) = load_s costs load_s^2.
        base_curve = load_curve(triggers, baseline_offsets(triggers))
        tiers = max(2, max(base_curve) + 2)
        nextra = HORIZON * tiers
        slopes = np.tile(
            np.array([2 * j + 1 for j in range(tiers)], dtype=float), HORIZON
        )
        obj = np.concatenate([np.zeros(ncols), slopes])
        rows, cidx, vals = [], [], []
        for s in range(HORIZON):
            for j in range(tiers):
                rows.append(s)
                cidx.append(s * tiers + j)
                vals.append(-1.0)
        ymat = sp.csc_matrix((vals, (rows, cidx)), shape=(HORIZON, nextra))
        # load(s) - sum_j y(s,j) = 0
        balance = sp.hstack([incidence, ymat], format="csc")
        pick = sp.hstack([assign, sp.csc_matrix((ntrig, nextra))], format="csc")
        constraints = [
            LinearConstraint(pick, 1, 1),
            LinearConstraint(balance, 0, 0),
        ]
        integrality = np.concatenate([np.ones(ncols), np.zeros(nextra)])
        lower = np.zeros(ncols + nextra)
        upper = np.ones(ncols + nextra)
    else:
        raise ValueError(f"unknown objective {objective!r}")

    res = milp(
        c=obj,
        constraints=constraints,
        integrality=integrality,
        bounds=Bounds(lower, upper),
        options={"time_limit": time_limit, "mip_rel_gap": 0.0},
    )
    if res.x is None:
        raise RuntimeError(f"solver returned no solution: {res.message}")

    offsets = _decode(triggers, cols, res.x[:ncols])
    curve = load_curve(triggers, offsets)
    gap = getattr(res, "mip_gap", None)
    return Solution(
        name=f"coordinated:{objective}",
        offsets=offsets,
        curve=curve,
        peak=peak(curve),
        sum_squares=sum_squares(curve),
        proven_optimal=res.status == 0,
        mip_gap=float(gap) if gap is not None else None,
        seconds=time.perf_counter() - started,
    )


def solve_as_configured(triggers: list[Trigger]) -> Solution:
    """The schedule the machine runs today."""
    offsets = baseline_offsets(triggers)
    curve = load_curve(triggers, offsets)
    return Solution("as_configured", offsets, curve, peak(curve), sum_squares(curve))


def solve_greedy(triggers: list[Trigger]) -> Solution:
    """Place triggers one at a time into whichever slot is currently emptiest.

    Pinned triggers are placed first so the flexible ones can fill around them.
    """
    started = time.perf_counter()
    curve = [0] * HORIZON
    offsets: dict[str, int] = {}
    for trig in sorted(triggers, key=lambda t: len(t.candidates)):
        best_offset, best_key = None, None
        for offset in trig.candidates:
            slots = trig.activations(offset)
            key = (max(curve[s] + 1 for s in slots), sum(curve[s] for s in slots))
            if best_key is None or key < best_key:
                best_key, best_offset = key, offset
        offsets[trig.id] = best_offset
        for slot in trig.activations(best_offset):
            curve[slot] += 1
    return Solution(
        "greedy",
        offsets,
        curve,
        peak(curve),
        sum_squares(curve),
        seconds=time.perf_counter() - started,
    )


def solve_random_delay(
    triggers: list[Trigger], trials: int = 400, seed: int = 7
) -> dict[str, float]:
    """Monte Carlo of the Windows RandomDelay field.

    Each trigger independently samples a uniform offset inside its own budget
    with no knowledge of any other trigger, which is exactly what Task
    Scheduler does when RandomDelay is set.
    """
    rng = random.Random(seed)
    peaks, squares = [], []
    for _ in range(trials):
        offsets = {t.id: rng.choice(t.candidates) for t in triggers}
        curve = load_curve(triggers, offsets)
        peaks.append(peak(curve))
        squares.append(sum_squares(curve))
    arr = np.array(peaks, dtype=float)
    return {
        "trials": trials,
        "mean_peak": float(arr.mean()),
        "min_peak": int(arr.min()),
        "max_peak": int(arr.max()),
        "p95_peak": float(np.percentile(arr, 95)),
        "mean_sum_squares": float(np.mean(squares)),
    }
