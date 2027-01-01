"""Write up the scored test calls and the stack decision (issues #4 and #5).

Usage:
  python -m engine.report                                    print the write-up so far
  python -m engine.report --out research/decision.md         save it
  python -m engine.report --choose livekit --why "..." \\
      --out research/decision.md                             save it with the stack you chose

It puts the scores, the measured reply times, the interruptions and the cost a minute on one page.
Testers' names, notes, phone numbers and transcripts are left out, so the page is
safe to share. The numbers only suggest a stack. The decision is yours, so it is
recorded only when you pass --choose and --why.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from engine import interruptions, latency
from engine.calls import CALLS_DIR
from engine.scoring import DEFAULT_PATH, FIELDS, MIN_CALLS_PER_STACK, STACKS, decide, load_rows

TARGET_CALLS = 20
NAMES = {"pipecat": "Pipecat", "livekit": "LiveKit Agents", "vapi": "Vapi"}
LABELS = {"latency": "Latency", "voice": "Voice", "interruptions": "Interruptions", "on_script": "On script"}


def _table(header: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join("-" if v is None else str(v) for v in row) + " |" for row in rows]


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}" + ("" if number == 1 else "s")


def build(scores: str = DEFAULT_PATH, calls: Path = CALLS_DIR, to: str = "mobile",
          choose: str | None = None, why: str = "", today: date | None = None) -> str:
    """The whole write-up as Markdown."""
    why = " ".join(why.split())
    if choose and choose not in STACKS:
        raise ValueError(f"stack must be one of {sorted(STACKS)}, got {choose!r}")
    if choose and not why:
        raise ValueError("say why you chose it with --why")
    if why and not choose:
        raise ValueError("--why goes with --choose")

    rows = load_rows(scores)
    result = decide(scores, to=to)
    records = latency.load_records(calls)
    times = latency.summarise(records)
    overlaps = interruptions.summarise(records)
    day = today or date.today()

    lines = ["# Test call results", "", f"Updated {day.day} {day:%B %Y}.", "", "## Decision", ""]
    if choose:
        lines.append(f"**Chosen: {NAMES[choose]}.** {why}")
    else:
        lines.append("**Not decided yet.**")
    lines += ["", f"What the numbers suggest: {result['reason']}"]
    if choose and result["pick"] and choose != result["pick"]:
        lines += ["", f"The numbers alone point to {NAMES[result['pick']]}, so this choice goes against them."]

    lines += ["", "## Scores", ""]
    if rows:
        days = sorted(r["date"] for r in rows)
        testers = len({r["tester"].lower() for r in rows})
        when = f"on {days[0]}" if days[0] == days[-1] else f"between {days[0]} and {days[-1]}"
        lines += [f"{_count(len(rows), 'call')} scored out of a target of {TARGET_CALLS}, "
                  f"by {_count(testers, 'tester')}, {when}. Scores are averages out of 5."]
    else:
        lines += [f"No calls scored yet, out of a target of {TARGET_CALLS}."]
    lines += ["", *_table(
        ["Stack", "Calls", *(LABELS[f] for f in FIELDS), "Overall", f"Cost a minute to a UK {to}"],
        [[NAMES[e["stack"]], e["calls"], *(e[f] for f in FIELDS), e["overall"], f"${e['usd_per_min']}"]
         for e in result["table"]],
    )]
    models = sorted({r["llm"] for r in rows})
    if len(models) > 1:
        lines += ["", f"More than one model was used ({', '.join(models)}), so part of any gap "
                      "between stacks may come from the model."]

    lines += ["", "## Reply times", ""]
    if times:
        lines += ["Seconds from the person finishing to the AI starting to speak, "
                  "over every saved call, scored or not.", "", *_table(
            ["Stack", "Calls", "Replies", "Typical", "Slow (1 in 10)", "Slowest"],
            [[NAMES.get(t["stack"], t["stack"]), *list(t.values())[1:]] for t in times],
        )]
    else:
        lines += ["No timed replies yet."]

    lines += ["", "## Interruptions", ""]
    if overlaps:
        lines += ["What happened when someone talked over the AI, over every saved call. Stop times are "
                  "seconds from the person starting to speak to the AI going quiet.", "", *_table(
            ["Stack", "Calls", "Talked over", "Stopped", "Typical stop", "Slow stop (1 in 10)", "AI cut in"],
            [[NAMES.get(o["stack"], o["stack"]), *list(o.values())[1:]] for o in overlaps],
        )]
    else:
        lines += ["No interruptions recorded yet."]

    lines += [
        "", "## How to read this", "",
        f"- A stack is only suggested once every stack has {MIN_CALLS_PER_STACK} scored calls. "
        "When scores are close, the cheaper stack wins.",
        "- Costs are list prices worked out in [costs.md](costs.md), not what these calls were billed.",
        "- This is a small number of calls, so treat small gaps as a tie.",
        "- How the calls were run and scored: [test-calls.md](test-calls.md).",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", default=DEFAULT_PATH, help="the score sheet")
    ap.add_argument("--folder", type=Path, default=CALLS_DIR, help="where the call records are saved")
    ap.add_argument("--to", choices=("mobile", "landline"), default="mobile")
    ap.add_argument("--choose", choices=sorted(STACKS), help="the stack you decided on")
    ap.add_argument("--why", default="", help="your reason, in a sentence or two")
    ap.add_argument("--out", type=Path, help="save to this file instead of printing")
    ap.add_argument("--replace", action="store_true", help="write over the file if it is already there")
    args = ap.parse_args(argv)
    try:
        text = build(args.file, args.folder, args.to, args.choose, args.why)
        if args.out and args.out.exists() and not args.replace:
            raise ValueError(f"{args.out} is already there. Add --replace to write over it.")
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
            print(f"Saved {args.out}")
        else:
            print(text, end="")
    except (ValueError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
