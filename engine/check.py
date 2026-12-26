"""Check your setup before a test or a real call (issues #4 and #8).

Usage:
  python -m engine.check            checks your .env offline, nothing is sent anywhere
  python -m engine.check --online   also asks Vapi whether your phone number can call out

Each line says what is ready and, if not, exactly what to fix. Keys are never
printed, only whether they are set. The exit code is 0 when every check needed
for an outbound call passes, so it can run before a scheduled job.
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable

from dotenv import load_dotenv

from engine.calls import mask, normalise_uk_number
from engine.config import LLM_PROVIDERS
from engine.script import CallScript
from engine.stacks.common import DEFAULT_SCRIPT

OK, WARN, FAIL = "ok", "warn", "fail"

# Keys each part of the toolkit needs, on top of the LLM key.
NEEDS = {
    "pipecat": ("DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID"),
    "livekit": ("DEEPGRAM_API_KEY", "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID"),
    "vapi": ("VAPI_API_KEY", "ELEVENLABS_VOICE_ID"),
    "outbound": ("VAPI_API_KEY", "VAPI_PHONE_NUMBER_ID", "ELEVENLABS_VOICE_ID", "CONSENTED_NUMBERS"),
}
LABELS = {"pipecat": "Pipecat stack", "livekit": "LiveKit stack", "vapi": "Vapi stack",
          "outbound": "Outbound call"}
LLM_KEY = {"claude": "ANTHROPIC_API_KEY", "gemini": "GOOGLE_API_KEY", "open_weight": "OPEN_WEIGHT_BASE_URL"}

# Phone providers Vapi can dial out through. Free Vapi numbers (provider "vapi")
# are US numbers and cannot call the UK.
OUTBOUND_PROVIDERS = {"twilio", "vonage", "telnyx", "byo-phone-number"}


@dataclass
class Check:
    name: str
    status: str
    detail: str


def _set(env: dict, name: str) -> bool:
    return bool(str(env.get(name, "") or "").strip())


def check_llm(env: dict) -> Check:
    provider = str(env.get("LLM_PROVIDER", "claude") or "claude").strip().lower()
    if provider not in LLM_PROVIDERS:
        return Check("LLM", FAIL, f"LLM_PROVIDER must be one of {', '.join(LLM_PROVIDERS)}, got {provider!r}")
    key = LLM_KEY[provider]
    if not _set(env, key):
        return Check("LLM", FAIL, f"{provider} is chosen but {key} is empty")
    if provider == "open_weight" and not _set(env, "LLM_MODEL"):
        return Check("LLM", FAIL, "open_weight needs LLM_MODEL, the model name your endpoint serves")
    return Check("LLM", OK, f"{provider} with {key} set")


def check_script(env: dict) -> Check:
    name = str(env.get("CALL_SCRIPT", "") or "").strip() or DEFAULT_SCRIPT
    try:
        script = CallScript.load(name)
    except FileNotFoundError:
        return Check("Script", FAIL, f"CALL_SCRIPT={name!r} but there is no engine/scripts/{name}.yaml")
    except Exception as e:  # a broken YAML file
        return Check("Script", FAIL, f"{name}.yaml could not be read: {e}")
    if script.goal.strip() == "TODO":
        return Check("Script", FAIL, f"{name} is not written yet, its goal is still TODO")
    return Check("Script", OK, f"{name}: {script.goal.strip()}")


def check_consent(env: dict) -> Check:
    raw = str(env.get("CONSENTED_NUMBERS", "") or "")
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        return Check("Consent list", FAIL, "CONSENTED_NUMBERS is empty, add your own number first")
    bad, good = [], set()
    for p in parts:
        try:
            good.add(normalise_uk_number(p))
        except ValueError:
            bad.append(p)
    if bad:
        shown = ", ".join(mask(b) if len(b) > 6 else "***" for b in bad)
        noun = "entry is" if len(bad) == 1 else "entries are"
        return Check("Consent list", FAIL, f"{len(bad)} {noun} not a UK number: {shown}")
    return Check("Consent list", OK, f"{len(good)} number{'s' if len(good) != 1 else ''} who said yes")


def check_caller_id(env: dict) -> Check:
    raw = str(env.get("CALLER_ID", "") or "").strip()
    if not raw:
        return Check("Caller ID", WARN, "CALLER_ID is empty. Ofcom expects a valid number people can call back")
    try:
        normalise_uk_number(raw)
    except ValueError:
        return Check("Caller ID", FAIL, "CALLER_ID is not a valid UK number")
    return Check("Caller ID", OK, f"shows as {mask(normalise_uk_number(raw))}")


def check_parts(env: dict) -> list[Check]:
    """One line per stack and the outbound call: which keys are still missing."""
    checks = []
    for part, names in NEEDS.items():
        missing = [n for n in names if not _set(env, n)]
        label = LABELS[part]
        if missing:
            status = FAIL if part == "outbound" else WARN
            checks.append(Check(label, status, "missing " + ", ".join(missing)))
        else:
            checks.append(Check(label, OK, "keys set"))
    return checks


def check_vapi_number(env: dict, opener: Callable = urllib.request.urlopen) -> Check:
    """Ask Vapi about VAPI_PHONE_NUMBER_ID. Read only, never places a call."""
    if not (_set(env, "VAPI_API_KEY") and _set(env, "VAPI_PHONE_NUMBER_ID")):
        return Check("Vapi number", FAIL, "needs VAPI_API_KEY and VAPI_PHONE_NUMBER_ID to check")
    import json

    request = urllib.request.Request(
        f"https://api.vapi.ai/phone-number/{env['VAPI_PHONE_NUMBER_ID'].strip()}",
        headers={"Authorization": f"Bearer {env['VAPI_API_KEY'].strip()}", "User-Agent": "voice-agent-lab"},
    )
    try:
        with opener(request, timeout=20) as response:
            number = json.load(response)
    except urllib.error.HTTPError as e:
        reason = {401: "Vapi rejected the key", 404: "no number with that ID on your Vapi account"}
        return Check("Vapi number", FAIL, reason.get(e.code, f"Vapi said HTTP {e.code}"))
    except (urllib.error.URLError, TimeoutError) as e:
        return Check("Vapi number", WARN, f"could not reach Vapi: {e}")
    provider = str(number.get("provider", "")).lower()
    shown = mask(str(number.get("number") or "")) if number.get("number") else "a SIP number"
    if provider not in OUTBOUND_PROVIDERS:
        return Check("Vapi number", FAIL,
                     f"{shown} is a free Vapi number, which cannot call the UK. Import a UK number instead")
    raw = str(number.get("number") or "")
    if raw:
        try:
            normalise_uk_number(raw)
        except ValueError:
            return Check("Vapi number", WARN, f"{shown} via {provider} is not a UK number")
    return Check("Vapi number", OK, f"{shown} via {provider}, can call out")


def run_checks(env: dict, online: bool = False, opener: Callable = urllib.request.urlopen) -> list[Check]:
    checks = [check_llm(env), check_script(env), check_consent(env), check_caller_id(env), *check_parts(env)]
    if online:
        checks.append(check_vapi_number(env, opener))
    return checks


def ready_to_call(checks: list[Check]) -> bool:
    return all(c.status != FAIL for c in checks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--online", action="store_true", help="also check the Vapi number (read only)")
    args = parser.parse_args(argv)
    load_dotenv()
    checks = run_checks(dict(os.environ), online=args.online)
    width = max(len(c.name) for c in checks)
    marks = {OK: "OK  ", WARN: "WARN", FAIL: "FIX "}
    for c in checks:
        print(f"{marks[c.status]}  {c.name.ljust(width)}  {c.detail}")
    print()
    if ready_to_call(checks):
        print("Ready. Try a dry run: python -m engine.outbound --to <your number>")
        return 0
    print("Not ready for a real call yet. Fix the lines marked FIX.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
