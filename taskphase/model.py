"""Turn extracted triggers into a minute-resolution scheduling instance.

The horizon is one representative day of 1440 one-minute slots. A trigger
fires at its start time-of-day and then every repetition interval until the
repetition duration runs out or the day ends.

Each trigger gets a set of candidate integer offsets. The offset budget is the
RandomDelay the trigger already declares, so a chosen offset never uses slack
the task has not itself published. Candidates are de-duplicated by comparing
the activation tuples they produce, which is lossless: two offsets yielding the
same activation tuple are interchangeable in every objective.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

HORIZON = 1440  # minutes in the modelled day

_ISO_RE = re.compile(
    r"^P(?:(?P<d>\d+(?:\.\d+)?)D)?"
    r"(?:T(?:(?P<h>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<m>\d+(?:\.\d+)?)M)?"
    r"(?:(?P<s>\d+(?:\.\d+)?)S)?)?$"
)


def parse_iso_minutes(value: str | None) -> int | None:
    """Parse an ISO 8601 duration into whole minutes.

    Returns None when the value is absent or unparseable, which callers treat
    as "not declared" rather than zero.
    """
    if not value or not isinstance(value, str):
        return None
    match = _ISO_RE.match(value.strip())
    if not match:
        return None
    parts = match.groupdict()
    if not any(parts.values()):
        return None
    days = float(parts["d"] or 0)
    hours = float(parts["h"] or 0)
    mins = float(parts["m"] or 0)
    secs = float(parts["s"] or 0)
    return int(round(days * 1440 + hours * 60 + mins + secs / 60.0))


def start_minute(start: str | None) -> int | None:
    """Minute-of-day of an ISO 8601 StartBoundary timestamp."""
    if not start or "T" not in start:
        return None
    clock = start.split("T", 1)[1]
    clock = clock.split("+")[0].split("Z")[0].split("-")[0]
    bits = clock.split(":")
    try:
        hour, minute = int(bits[0]), int(bits[1])
    except (IndexError, ValueError):
        return None
    if not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    return hour * 60 + minute


def expand_activations(base: int, interval: int | None, duration: int | None) -> tuple[int, ...]:
    """Activation slots of one trigger inside the day, given a base minute.

    Slots wrap modulo the horizon. A daily schedule is periodic, so a trigger
    pushed past midnight reappears at the same minute of the following day, and
    wrapping keeps the activation count invariant under any offset. That is
    what makes the strategies comparable: every one of them places exactly the
    same total number of activations.

    An interval with no duration repeats for the rest of the day, which is how
    Task Scheduler treats an indefinite repetition. Activations land at
    base, base + interval, ... while the elapsed time is strictly inside the
    repetition span.
    """
    if not interval or interval <= 0:
        return (base % HORIZON,)
    span = HORIZON if duration is None else min(duration, HORIZON)
    if span <= 0:
        return (base % HORIZON,)
    slots = []
    elapsed = 0
    while elapsed < span:
        slots.append((base + elapsed) % HORIZON)
        elapsed += interval
    return tuple(sorted(set(slots)))


@dataclass
class Trigger:
    """One wall-clock trigger with its activation pattern and offset freedom."""

    id: str
    task_name: str
    base: int
    interval: int | None
    duration: int | None
    window: int
    candidates: list[int] = field(default_factory=list)
    patterns: dict[int, tuple[int, ...]] = field(default_factory=dict)

    @property
    def fixed(self) -> bool:
        """True when the trigger declares no usable slack."""
        return len(self.candidates) <= 1

    def activations(self, offset: int) -> tuple[int, ...]:
        return self.patterns[offset]


def build_candidates(trig: Trigger, max_candidates: int = 1441) -> None:
    """Fill candidate offsets, de-duplicated by activation tuple."""
    seen: dict[tuple[int, ...], int] = {}
    span = min(trig.window, HORIZON - 1)
    stride = max(1, (span + 1) // max_candidates + (1 if (span + 1) % max_candidates else 0))
    for offset in range(0, span + 1, stride):
        pattern = expand_activations(trig.base + offset, trig.interval, trig.duration)
        if pattern not in seen:
            seen[pattern] = offset
            trig.patterns[offset] = pattern
    trig.candidates = sorted(trig.patterns)


def load_instance(path: str, default_window: int = 0, max_candidates: int = 1441) -> list[Trigger]:
    """Load an extracted instance file into solver-ready triggers."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return build_instance(data, default_window, max_candidates)


def build_instance(
    data: dict[str, Any], default_window: int = 0, max_candidates: int = 1441
) -> list[Trigger]:
    """Build triggers from an extracted instance dictionary."""
    triggers: list[Trigger] = []
    for idx, rec in enumerate(data.get("triggers", [])):
        base = start_minute(rec.get("start"))
        if base is None:
            continue
        interval = parse_iso_minutes(rec.get("rep_interval"))
        duration = parse_iso_minutes(rec.get("rep_duration"))
        declared = parse_iso_minutes(rec.get("random_delay"))
        window = declared if declared is not None else default_window
        trig = Trigger(
            id=f"{idx:03d}:{rec.get('task_name', '?')}",
            task_name=rec.get("task_name", "?"),
            base=base,
            interval=interval,
            duration=duration,
            window=max(0, min(window, HORIZON - 1)),
        )
        build_candidates(trig, max_candidates)
        if trig.patterns:
            triggers.append(trig)
    return triggers


def load_curve(triggers: list[Trigger], offsets: dict[str, int]) -> list[int]:
    """Per-minute activation count for a given offset assignment."""
    curve = [0] * HORIZON
    for trig in triggers:
        for slot in trig.activations(offsets[trig.id]):
            curve[slot] += 1
    return curve


def peak(curve: list[int]) -> int:
    return max(curve) if curve else 0


def sum_squares(curve: list[int]) -> int:
    return sum(v * v for v in curve)


def baseline_offsets(triggers: list[Trigger]) -> dict[str, int]:
    """The as-configured schedule: every trigger at offset zero."""
    return {t.id: min(t.candidates) for t in triggers}
