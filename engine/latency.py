"""How long callers wait for a reply, measured on saved test calls (issue #4).

Usage:
  python -m engine.latency                  reply times per stack, from calls/
  python -m engine.latency --folder path    read call records from somewhere else

Every reply is timed the same way on all three stacks: from the moment the person
stops speaking to the moment the AI's voice starts. The time the sound takes to
travel down the phone line is not included on any of them.
"""
from __future__ import annotations

import argparse
import math
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

from engine.calls import CALLS_DIR, CallRecord


def vapi_reply_seconds(call: dict) -> list[float]:
    """Reply times from a finished Vapi call. Vapi reports them in milliseconds."""
    metrics = (call.get("artifact") or {}).get("performanceMetrics") or {}
    times = (turn.get("turnLatency") for turn in metrics.get("turnLatencies") or [])
    # Vapi leaves the time empty or zero on turns it did not measure.
    return [round(ms / 1000, 3) for ms in times if ms and ms > 0]


def percentile(values: list[float], percent: float) -> float:
    """The value that this percent of the list is at or below (nearest rank)."""
    ordered = sorted(values)
    return ordered[max(1, math.ceil(len(ordered) * percent / 100)) - 1]


def load_records(folder: Path = CALLS_DIR) -> list[CallRecord]:
    records = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            records.append(CallRecord.load(path))
        except (ValueError, TypeError) as e:
            raise ValueError(f"{path.name} is not a call record: {e}") from None
    return records


def summarise(records: list[CallRecord]) -> list[dict]:
    """Reply times per stack, quickest first. Calls with no timed replies are left out."""
    calls: dict[str, int] = defaultdict(int)
    times: dict[str, list[float]] = defaultdict(list)
    for record in records:
        if record.reply_seconds:
            calls[record.stack] += 1
            times[record.stack].extend(record.reply_seconds)
    rows = [
        {
            "stack": stack,
            "calls": calls[stack],
            "replies": len(values),
            "typical": round(median(values), 2),
            "slow (1 in 10)": round(percentile(values, 90), 2),
            "slowest": round(max(values), 2),
        }
        for stack, values in times.items()
    ]
    return sorted(rows, key=lambda r: r["typical"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", type=Path, default=CALLS_DIR, help="where the call records are saved")
    args = parser.parse_args(argv)
    try:
        rows = summarise(load_records(args.folder))
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    if not rows:
        print("No timed replies yet. Have a test call first, then run this again.")
        return 0
    print(" | ".join(rows[0]))
    for row in rows:
        print(" | ".join(str(value) for value in row.values()))
    print("\nTimes are in seconds, from the person finishing to the AI starting to speak.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
