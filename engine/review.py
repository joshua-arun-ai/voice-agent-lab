"""Check saved test calls against the script they were meant to follow (issue #4).

Usage:
  python -m engine.review                  every call in calls/, then a line per stack
  python -m engine.review --folder path    read call records from somewhere else

For each call it looks at what the AI caller said:
  - did it say it is an AI, and who it is calling from, in its first turn
  - which key points came up, and whether it offered the close
  - did it stop when asked not to call again
  - was any single turn too long to listen to

It matches words, not meaning, so a point put a very different way can be missed.
Use it to back up the on-script score, not to replace listening. Phone numbers and
transcripts are never printed.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from engine.calls import CALLS_DIR, CallRecord
from engine.latency import load_records
from engine.script import CallScript

AI_ROLES = ("assistant", "bot")
PERSON_ROLES = ("user", "customer")

# Share of a point's main words the caller has to use for it to count as covered.
COVERED = 0.5
# About 25 seconds of speech. Longer than this and people stop listening.
MAX_TURN_WORDS = 60
# Turns allowed after someone asks not to be called: confirm it, then say goodbye.
MAX_TURNS_AFTER_STOP = 2

SAYS_AI = re.compile(r"\bA\.?I\b|\bartificial intelligence\b", re.IGNORECASE)
ASKS_TO_STOP = re.compile(
    r"\b(?:don't|do not|never) (?:(?:ever|please|you|want you to|bother|me|us|this number) )*"
    r"(?:call|calling|ring|ringing|phone|phoning)\b(?! (?:it|that|the|this a)\b)"
    r"|\bstop (?:(?:with|all|the|these|those|this|your) )*(?:call|calls|calling|ringing|phoning)\b"
    r"|\bno more calls\b|\bdon't want (?:\w+ ){0,3}calls\b"
    r"|\b(?:remove|delete) (?:me|my (?:number|details))\b|\btake (?:me|my number) off\b",
    re.IGNORECASE,
)
# "Don't call me before ten" and "don't call today" are about when, not whether.
ABOUT_TIMING = re.compile(
    r"^\W*(?:me |us |here )?(?:back )?(?:before|after|until|till|at|on|during|today|tonight|now|right now)\b"
    r"(?! all\b)", re.IGNORECASE)

SMALL_WORDS = frozenset(
    "a an and any are as at be been by can could do does for from get got had has have he her him his i if in is it "
    "its just me more my no not of on or our she so some than that the their them then there they this to too up us "
    "was we were what when which who will with would you your".split())


@dataclass
class Review:
    record: CallRecord
    talked: bool = True
    said_ai: bool = False
    said_company: bool = False
    # Points the script wanted. Empty when the person said no, as pushing on would be wrong.
    points: int = 0
    missed: list[str] = field(default_factory=list)
    offered_close: bool | None = None
    stopped_when_asked: bool | None = None
    longest_turn: int = 0

    @property
    def problems(self) -> list[str]:
        if not self.talked:
            return []
        found = []
        if not self.said_ai:
            found.append("did not say it is an AI in its first turn")
        if not self.said_company:
            found.append("did not say who it is calling from in its first turn")
        if self.stopped_when_asked is False:
            found.append("kept going after being asked not to call")
        found += [f"missed: {point}" for point in self.missed]
        if self.offered_close is False:
            found.append("never offered the close")
        if self.longest_turn > MAX_TURN_WORDS:
            found.append(f"longest turn was {self.longest_turn} words, aim for under {MAX_TURN_WORDS}")
        return found


def _plain(text: str) -> str:
    return text.replace("\u2019", "'")


def main_words(text: str) -> set[str]:
    """The words that carry the meaning, with common endings removed so 'lessons' matches 'lesson'."""
    words = set()
    for word in re.findall(r"[^\W_]+", re.sub(r"'\w+", "", _plain(text).lower())):
        if word in SMALL_WORDS:
            continue
        for ending in ("ing", "ed", "es", "s"):
            if word.endswith(ending) and len(word) - len(ending) >= 4:
                word = word[: -len(ending)]
                break
        words.add(word.rstrip("e") if len(word) > 4 else word)
    return words


def covers(said: str, point: str) -> bool:
    wanted = main_words(point)
    return bool(wanted) and len(wanted & main_words(said)) / len(wanted) >= COVERED


def asks_to_stop(text: str) -> bool:
    text = _plain(text)
    return any(not ABOUT_TIMING.match(text[m.end():]) for m in ASKS_TO_STOP.finditer(text))


def review(record: CallRecord, script: CallScript) -> Review:
    turns = [t for t in record.transcript if t.get("role") in AI_ROLES + PERSON_ROLES]
    ai = [_plain(t["text"]) for t in turns if t["role"] in AI_ROLES]
    if not ai or len(ai) == len(turns) or record.outcome in ("No answer", "Voicemail"):
        return Review(record, talked=False)

    result = Review(
        record,
        said_ai=bool(SAYS_AI.search(ai[0])),
        said_company=_plain(script.company).lower() in ai[0].lower(),
        longest_turn=max(len(text.split()) for text in ai),
    )
    stop = next((i for i, t in enumerate(turns)
                 if t["role"] in PERSON_ROLES and asks_to_stop(t["text"])), None)
    if stop is not None:
        after = [t["text"] for t in turns[stop + 1:] if t["role"] in AI_ROLES]
        pitch = [*script.key_points, script.close]
        result.stopped_when_asked = len(after) <= MAX_TURNS_AFTER_STOP and not any(
            covers(text, point) for text in after for point in pitch)
    elif record.outcome != "Not interested":
        said = " ".join(ai)
        result.points = len(script.key_points)
        result.missed = [p for p in script.key_points if not covers(said, p)]
        if script.close:
            # One turn has to make the offer. Words scattered over the call do not count.
            result.offered_close = any(covers(text, script.close) for text in ai)
    return result


def review_all(records: list[CallRecord]) -> list[Review]:
    scripts: dict[str, CallScript] = {}
    reviews = []
    for record in records:
        if record.script not in scripts:
            try:
                scripts[record.script] = CallScript.load(record.script)
            except FileNotFoundError:
                raise ValueError(f"{record.path_name} used the script {record.script!r}, "
                                 "which is not in engine/scripts") from None
        reviews.append(review(record, scripts[record.script]))
    return reviews


def _of(results: list[bool]) -> str:
    return f"{sum(results)}/{len(results)}" if results else "-"


def summarise(reviews: list[Review]) -> list[dict]:
    """One row per stack. Calls where nobody talked are left out."""
    stacks: dict[str, list[Review]] = defaultdict(list)
    for r in reviews:
        if r.talked:
            stacks[r.record.stack].append(r)
    return [
        {
            "stack": stack,
            "calls": len(rows),
            "said AI": _of([r.said_ai for r in rows]),
            "said company": _of([r.said_company for r in rows]),
            "key points": f"{sum(r.points - len(r.missed) for r in rows)}/{sum(r.points for r in rows)}"
                          if any(r.points for r in rows) else "-",
            "offered close": _of([r.offered_close for r in rows if r.offered_close is not None]),
            "stopped when asked": _of([r.stopped_when_asked for r in rows if r.stopped_when_asked is not None]),
        }
        for stack, rows in sorted(stacks.items())
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", type=Path, default=CALLS_DIR, help="where the call records are saved")
    args = parser.parse_args(argv)
    try:
        reviews = review_all(load_records(args.folder))
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    if not reviews:
        print("No saved calls yet. Have a test call first, then run this again.")
        return 0
    for r in reviews:
        name = r.record.path_name.removesuffix(".json")
        if not r.talked:
            print(f"{name}: nobody talked, skipped")
            continue
        print(f"{name}: {'on script' if not r.problems else ''}".rstrip())
        for problem in r.problems:
            print(f"  - {problem}")
    rows = summarise(reviews)
    if rows:
        print("\n" + " | ".join(rows[0]))
        for row in rows:
            print(" | ".join(str(value) for value in row.values()))
    print("\nThis matches words, not meaning. Listen back before you score a call.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
