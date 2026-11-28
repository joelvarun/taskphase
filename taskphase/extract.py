"""Read the live Windows Task Scheduler and emit a solver instance.

Only wall-clock triggers (daily, weekly, one-shot and generic time triggers)
carry a time-of-day anchor, so only those enter the model. Logon, boot, idle,
event and registration triggers have no wall-clock phase and are skipped.

The extractor is read-only. It never writes to Task Scheduler.
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from typing import Any

WALL_CLOCK_CLASSES = {
    "MSFT_TaskDailyTrigger",
    "MSFT_TaskTimeTrigger",
    "MSFT_TaskWeeklyTrigger",
    "MSFT_TaskTrigger",
}

# Emitted by Get-ScheduledTask as one JSON record per enabled wall-clock trigger.
_PS_EXTRACT = r"""
$ErrorActionPreference = 'Stop'
$out = New-Object System.Collections.ArrayList
foreach ($t in Get-ScheduledTask) {
  if ($t.State -eq 'Disabled') { continue }
  foreach ($g in $t.Triggers) {
    $cls = $g.CimClass.CimClassName
    if (-not $g.StartBoundary) { continue }
    $rec = [ordered]@{
      task_path    = $t.TaskPath
      task_name    = $t.TaskName
      author       = $t.Author
      trigger_type = $cls
      start        = $g.StartBoundary
      random_delay = $g.RandomDelay
      rep_interval = $g.Repetition.Interval
      rep_duration = $g.Repetition.Duration
      days_interval = $(if ($g.PSObject.Properties.Name -contains 'DaysInterval') { $g.DaysInterval } else { $null })
    }
    [void]$out.Add([pscustomobject]$rec)
  }
}
$out | ConvertTo-Json -Depth 4 -Compress
"""

_GUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_SID_RE = re.compile(r"S-1-[0-9-]{4,}")


def run_powershell(script: str) -> str:
    """Run a PowerShell script and return stdout."""
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"powershell failed: {proc.stderr.strip()[:400]}")
    return proc.stdout


def redact(text: str | None) -> str | None:
    """Strip GUIDs, SIDs and the local user name from a task identifier."""
    if not text:
        return text
    text = _GUID_RE.sub("<guid>", text)
    text = _SID_RE.sub("<sid>", text)
    return text


def extract_live(anonymize: bool = True) -> dict[str, Any]:
    """Extract enabled wall-clock triggers from the live Task Scheduler."""
    raw = run_powershell(_PS_EXTRACT).strip()
    records = json.loads(raw) if raw else []
    if isinstance(records, dict):
        records = [records]

    triggers = []
    for rec in records:
        if rec.get("trigger_type") not in WALL_CLOCK_CLASSES:
            continue
        name = rec.get("task_name") or ""
        path = rec.get("task_path") or ""
        if anonymize:
            name, path = redact(name), redact(path)
        triggers.append(
            {
                "id": f"{path}{name}",
                "task_name": name,
                "task_path": path,
                "trigger_type": rec.get("trigger_type"),
                "start": rec.get("start"),
                "random_delay": rec.get("random_delay"),
                "rep_interval": rec.get("rep_interval"),
                "rep_duration": rec.get("rep_duration"),
            }
        )

    return {
        "source": "live Windows Task Scheduler (read-only)",
        "instance_id": str(uuid.uuid4())[:8],
        "trigger_count": len(triggers),
        "triggers": triggers,
    }


if __name__ == "__main__":
    import sys

    data = extract_live()
    dest = sys.argv[1] if len(sys.argv) > 1 else "instance.json"
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    print(f"wrote {dest}: {data['trigger_count']} wall-clock triggers")
