"""What happens when both sides talk at once, measured on saved test calls (issue #4).

Usage:
  python -m engine.interruptions                  totals per stack, from calls/
  python -m engine.interruptions --folder path    read call records from somewhere else

Two things are counted:
- the person talks over the AI: did it stop, and how long did that take
- the AI cuts in: it starts speaking while the person is still talking

Nothing printed here includes names, phone numbers or what was said.
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median

from engine.calls import CALLS_DIR, CallRecord
from engine.latency import load_records, percentile

# If the AI goes quiet this soon after the person does, it still counts as stopping for
# them. A short "stop" is often over before the AI can react to it.
GRACE_SECONDS = 1.0
# Vapi can split one stretch of AI speech into several messages. Smaller gaps are joined up.
JOIN_SECONDS = 0.5


class OverlapTimer:
    """Turns "started speaking" and "stopped speaking" moments into overlaps.

    Give it the moments as they happen, all from the same clock, in seconds. Each overlap is
    {"by": who spoke over the other ("person" or "ai"), "stopped": whether the AI stopped,
    "seconds": how long until the AI stopped, or how long the person spoke if it never did}.
    """

    def __init__(self) -> None:
        self.overlaps: list[dict] = []
        self._ai: float | None = None
        self._person: float | None = None
        self._open: dict | None = None

    def ai_started(self, at: float) -> None:
        if self._ai is not None:
            return
        self._ai = at
        if self._person is not None:
            self._open = {"by": "ai", "start": at, "person_stopped": None}

    def person_started(self, at: float) -> None:
        if self._person is not None:
            return
        self._person = at
        if self._ai is not None:
            self._close(None)
            # Speech is only noticed a moment after it starts, so the person may have been first.
            by = "ai" if at < self._ai else "person"
            self._open = {"by": by, "start": max(at, self._ai), "person_stopped": None}

    def person_stopped(self, at: float) -> None:
        self._person = None
        if self._open:
            self._open["person_stopped"] = at

    def ai_stopped(self, at: float) -> None:
        self._ai = None
        self._close(at)

    def finish(self) -> list[dict]:
        """Close the last overlap when the call ends, and return them all."""
        self._close(None)
        return self.overlaps

    def _close(self, ai_stopped: float | None) -> None:
        overlap, self._open = self._open, None
        if overlap is None:
            return
        person_stopped = overlap["person_stopped"]
        stopped = ai_stopped is not None and (
            person_stopped is None or ai_stopped - person_stopped <= GRACE_SECONDS
        )
        end = ai_stopped if stopped else person_stopped
        if end is None:  # the call ended with both still talking, so there is nothing to time
            return
        seconds = round(max(0.0, end - overlap["start"]), 3)
        self.overlaps.append({"by": overlap["by"], "stopped": stopped, "seconds": seconds})


def vapi_overlaps(call: dict) -> list[dict]:
    """Overlaps in a finished Vapi call, from when each message started and ended."""
    spans: dict[str, list[list[float]]] = {"ai": [], "person": []}
    sides = {"bot": "ai", "assistant": "ai", "user": "person"}
    messages = (call.get("artifact") or {}).get("messages") or call.get("messages") or []
    for message in messages:
        side = sides.get(message.get("role"))
        start, end = message.get("time"), message.get("endTime")
        if side and start and end and end > start:  # Vapi gives both in milliseconds
            spans[side].append([start / 1000, end / 1000])

    moments = []
    for side, found in spans.items():
        joined: list[list[float]] = []
        for start, end in sorted(found):
            if joined and start - joined[-1][1] <= JOIN_SECONDS:
                joined[-1][1] = max(joined[-1][1], end)
            else:
                joined.append([start, end])
        for start, end in joined:
            moments += [(start, 1, f"{side}_started"), (end, 0, f"{side}_stopped")]

    timer = OverlapTimer()
    for at, _, moment in sorted(moments):  # at the same instant, stops come before starts
        getattr(timer, moment)(at)
    return timer.finish()


def summarise(records: list[CallRecord]) -> list[dict]:
    """Totals per stack, quickest to stop first. Calls with no overlaps are left out."""
    calls: dict[str, int] = defaultdict(int)
    overlaps: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        if record.overlaps:
            calls[record.stack] += 1
            overlaps[record.stack].extend(record.overlaps)
    rows = []
    for stack, found in overlaps.items():
        over_ai = [o for o in found if o["by"] == "person"]
        stops = [o["seconds"] for o in over_ai if o["stopped"]]
        rows.append({
            "stack": stack,
            "calls": calls[stack],
            "talked over": len(over_ai),
            "stopped": len(stops),
            "typical stop": round(median(stops), 2) if stops else None,
            "slow stop (1 in 10)": round(percentile(stops, 90), 2) if stops else None,
            "AI cut in": len(found) - len(over_ai),
        })
    return sorted(rows, key=lambda r: (r["typical stop"] is None, r["typical stop"] or 0, r["stack"]))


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
        print("Nobody has talked over anybody yet. Have a test call, interrupt the AI, then run this again.")
        return 0
    print(" | ".join(rows[0]))
    for row in rows:
        print(" | ".join("-" if value is None else str(value) for value in row.values()))
    print("\nStop times are in seconds, from the person starting to speak to the AI going quiet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
