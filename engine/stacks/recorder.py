"""Save a local test call (Pipecat or LiveKit Agents) as a normal call record.

The file is written again after every turn, so closing the window or stopping the
bot part way through still leaves the conversation so far in calls/.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from engine.calls import CALLS_DIR, CallRecord, classify_outcome
from engine.interruptions import OverlapTimer


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CallRecorder:
    def __init__(self, stack: str, script: str, to: str, folder: Path = CALLS_DIR) -> None:
        self.folder = folder
        self.record = CallRecord(
            call_id=uuid4().hex[:12], stack=stack, script=script, to=to,
            started_at=_now(), status="in-progress",
        )
        # Told when each side starts and stops speaking. It fills in the record as it goes.
        self.overlap_timer = OverlapTimer()
        self.record.overlaps = self.overlap_timer.overlaps

    def turn(self, role: str, text: str | None) -> None:
        """Add what one side said. Empty turns are skipped."""
        if text and text.strip():
            self.record.transcript.append({"role": role, "text": text.strip()})
            self.record.save(self.folder)

    def reply_time(self, seconds: float | None) -> None:
        """Add how long the person waited for one reply."""
        if seconds is not None and seconds > 0:
            self.record.reply_seconds.append(round(seconds, 3))

    def finish(self) -> Path | None:
        """Close the record. Returns where it was saved, or None if nobody spoke."""
        if not self.record.transcript:
            return None
        self.overlap_timer.finish()
        self.record.ended_at = _now()
        self.record.status = "ended"
        self.record.outcome = classify_outcome(self.record.transcript)
        return self.record.save(self.folder)
