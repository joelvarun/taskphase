# taskphase

Coordinate the start offsets of Windows scheduled tasks so fewer of them fire in the same minute, using only the delay budget each task already declares.

## Problem

A Windows machine accumulates scheduled tasks from every vendor that ever installed software on it. They do not coordinate. Vendors pick round numbers, so the day develops hot spots.

On the machine this repository was measured on there are 305 registered tasks, 263 of them enabled, 77 carrying a wall-clock trigger. Nine fire at 03:00, eight at 00:00, seven at 05:30 and seven at 12:00. Once repetition intervals are expanded across the day, those 77 triggers produce 702 activations, and the worst single minute starts 10 tasks at once. On a laptop that minute is a visible stall: ten process creations, ten working sets, ten bursts of disk.

Task Scheduler ships exactly one mitigation, the `RandomDelay` field. It gives a trigger a window and the task starts at a uniformly random point inside it. Every trigger draws independently, with no knowledge of any other trigger. That thins collisions but does not remove them, the outcome is different every day, and nothing is guaranteed. On this instance, 400 simulated draws of the delays the machine already declares give a mean worst minute of 4.59 and a worst observed draw of 6.

The freedom to fix this is already present and already authorised. It is simply being spent at random.

## What it does

`taskphase` turns that independent random draw into one jointly optimal deterministic assignment.

- Reads the live Task Scheduler, read only, keeping wall-clock triggers and redacting GUIDs and SIDs.
- Expands every trigger, including its repetition interval, into its activations across a day of 1440 one-minute slots.
- Gives each trigger a set of candidate integer offsets bounded by the `RandomDelay` it already declares, de-duplicated by activation pattern.
- Solves for the joint offset assignment that minimises either the worst minute or the sum of squared per-minute load, exactly, with the HiGHS mixed integer solver behind SciPy.
- Reports the lower bound forced by triggers that declare no slack at all, so the result can be checked against structure rather than trusted.
- Emits a reviewable PowerShell plan that is a dry run by default.

`taskphase` never writes to Task Scheduler. It prints a plan; a human runs it.

## Why it is interesting

**The budget is already granted.** Every offset comes from the window the trigger itself published, so an applied plan still fires each task inside the interval it already permitted. Nothing new is asked of the system, no policy changes, no new permission. The mechanism is unchanged; only the choice of minute differs.

**Independent randomness is the wrong tool for a coordination problem.** `RandomDelay` solves each trigger in isolation. Collision is a joint property, so solving it jointly is strictly better, and the gap is measurable: mean 4.59 and worst 6 for independent draws against a deterministic, repeatable 4.

**The answer comes with a certificate.** The solver returns a MIP gap of 0.0, so 4 is proven minimal over all integer-minute assignments, not merely the best found. It also coincides with the lower bound set by the 40 triggers that declare no slack. Those triggers alone already collide 4 deep, so no assignment of the other 37 can do better, and the optimum pushes every movable trigger out of every congested minute.

**The heuristic comparison is reported honestly.** A greedy placement into the emptiest slot ties the optimum on this instance. That is expected: for triggers that fire once a day the problem is the classic unit-job-with-windows assignment, where greedy is optimal. Greedy starts losing once one offset controls many activations, which is what a repetition interval does. `scripts/stress_greedy.py` measures it: greedy is optimal on 20 of 20 single-fire instances and on 20 of 20 hourly ones, but suboptimal on 4 of 20 instances with 15 to 30 minute repetition. The exact solver costs under a second and removes the question.

## Architecture

[FigJam board: taskphase architecture](https://www.figma.com/board/pw9pXX8cPZ5a0qvhpEiajA)

The diagram shows the read-only path from Task Scheduler through extraction and modelling into the four strategies that are compared, and the separate path by which an assignment becomes a PowerShell plan that only an operator can apply.

Algorithm flow:

```mermaid
graph TD
  A["Trigger: start time, repetition, RandomDelay"] --> B["Expand activations over 1440 minutes"]
  A --> C["Candidate offsets, 0 to declared RandomDelay"]
  C --> D["Deduplicate by activation pattern"]
  B --> E["Incidence matrix: minute by candidate"]
  D --> E
  E --> F["MILP: pick one offset per trigger"]
  F --> G["Minimise worst minute, or sum of squares"]
  G --> H["HiGHS returns assignment and MIP gap"]
  H --> I["Compare against zero-slack lower bound"]
```

## Results

![Before vs After](docs/before_after.png)

The metric is the number of tasks that start in the same minute, measured over a day of 1440 one-minute slots, taking the worst minute. Lower is better.

The baseline is the schedule as currently configured on the machine: every trigger at offset zero, which is what it runs today. That schedule puts **10 tasks in the 03:00 minute**. Coordinating the offsets brings the worst minute down to **4**, a 60.0 percent reduction, and the solver proves that 4 is the minimum achievable: the MIP gap is 0.0, and 4 is exactly the bound forced by the 40 triggers that declare no delay budget and therefore cannot be moved at all. Every one of the 37 movable triggers is cleared out of every congested minute.

The more interesting comparison is the middle bar, because it is the alternative Windows actually ships. Giving every trigger the same budget but letting each draw independently, as `RandomDelay` does, yields a mean worst minute of 4.59 across 400 draws, with a spread from 4 to 6. Coordination is better than that mean, matches its best case, and unlike a random draw it produces the same proven result every day. The whole-day picture moves too: the sum of squared per-minute load falls from 1796 to 1462 under the levelling objective, also proven optimal.

The last bar is the sensitivity result. The residual peak of 4 is caused entirely by triggers that declare no slack, so it is not a limit of the method but of the input. Granting a uniform 15 minutes of slack to those 40 pinned triggers drops the proven-optimal worst minute to **2**, with the sum of squares falling from 1796 to 756. Fifteen minutes of tolerance per task is enough to nearly eliminate task pile-up on this machine.

All numbers above are produced by `scripts/make_chart.py` running the solvers in this repository against the bundled instance, and are written to `docs/results.json`.

## How to run it

Requires Python 3.10 or newer on Windows. The solver and chart steps are pure Python and run anywhere; only `extract` needs a live Task Scheduler.

```
pip install -r requirements.txt
```

Run the full demo against the bundled real instance:

```
python examples/demo.py
```

Analyse your own machine. The extract step is read only:

```
python -m taskphase.cli extract -o instance.json
python -m taskphase.cli analyze instance.json --plan myplan.ps1
```

Grant slack to triggers that declare none, and level the whole day instead of only the worst minute:

```
python -m taskphase.cli analyze instance.json --default-window 15 --objective level
```

Regenerate the chart and `docs/results.json` from a real solve:

```
python scripts/make_chart.py examples/instance_local.json
```

Measure where the greedy heuristic stops being optimal:

```
python scripts/stress_greedy.py 20
```

The generated plan is a dry run until you edit one line. Running it prints what it would do and changes nothing:

```
powershell -ExecutionPolicy Bypass -File myplan.ps1
```

Set `$Apply = $true` inside the file to make it write. Applying requires an elevated shell, because most of these tasks are machine scoped.

## Example outputs

`python examples/demo.py` on the bundled instance:

```
instance            instance_local.json
wall-clock triggers 77  (37 movable, 40 pinned)
activations per day 702  over 1440 one-minute slots

strategy                             peak   sum of squares
----------------------------------------------------------
as configured (what runs today)        10             1796
windows RandomDelay, mean            4.59             1517
windows RandomDelay, worst draw         6
greedy                                  4             1462
coordinated, min peak                   4             1478
coordinated, min sum of squares         4             1462
----------------------------------------------------------
zero-slack lower bound on peak     4
min peak proven optimal            True (gap 0.0) in 0.93s
peak cut vs as configured          60.0%

busiest minutes before: 03:00 x10, 12:00 x9, 00:00 x7, 05:30 x7, 06:00 x6
busiest minutes after:  05:30 x4, 12:00 x4, 12:25 x4, 13:30 x4, 22:35 x4

granting 15 min of slack to every pinned trigger: peak 10 -> 2 (proven optimal, 10.08s)
```

`python scripts/stress_greedy.py 20`:

```
profile                                  greedy suboptimal  worst excess
------------------------------------------------------------------------
single fire per day                                   0/20             0
hourly repetition                                     0/20             0
dense repetition, 15 to 30 min                        4/20             1
very dense repetition, 10 to 15 min                   4/20             1
extreme repetition, 5 to 10 min                       1/20             1
```

The emitted plan, before anything is applied:

```
DRYRUN  /Microsoft/Office/Office Automatic Updates 2.0 [trigger 0]     + 644 min -> 2010-12-16T13:44:00
DRYRUN  /Microsoft/Windows/WaaSMedic/PerformRemediation [trigger 0]    +  83 min -> 2026-11-22T04:23:00
DRYRUN  /Microsoft/Windows/Speech/SpeechModelDownloadTask [trigger 0]  + 215 min -> 2026-11-28T03:35:00
taskphase plan: 35 trigger(s) to move
```

Task paths above use forward slashes for readability; the generated file uses the native separator.

## Modelling notes

- The horizon is one representative day. Activations wrap modulo 1440 minutes, so a trigger pushed past midnight reappears at the same minute of the next day. That keeps the activation count invariant under any offset, which is what makes the four strategies comparable: each places exactly the same 702 activations.
- Only wall-clock triggers are modelled. Logon, boot, idle, event and registration triggers have no time-of-day anchor. Logon storms are a real and separate problem that this model does not address.
- Offsets are whole minutes, matching the resolution at which Task Scheduler reports trigger times. Optimality is proven over that grid.
- The load model counts task starts per minute, not CPU or IO. The `Microsoft-Windows-TaskScheduler/Operational` log is disabled by default on Windows, so per-task durations are not available without enabling it and waiting for history to accumulate. Weighting activations by measured duration is the natural next step.
- A repetition that declares an interval but no duration is treated as repeating for the rest of the day, matching Task Scheduler's indefinite repetition.

## Layout

```
taskphase/extract.py   read the live Task Scheduler, redact, emit an instance
taskphase/model.py     ISO 8601 parsing, activation expansion, offset candidates
taskphase/solve.py     exact MILP, greedy, RandomDelay Monte Carlo
taskphase/plan.py      render a reviewable PowerShell plan
taskphase/cli.py       extract and analyze subcommands
examples/demo.py       end to end run on the bundled instance
scripts/make_chart.py  regenerate docs/before_after.png and docs/results.json
scripts/stress_greedy.py  where greedy stops being optimal
```

## License

MIT
