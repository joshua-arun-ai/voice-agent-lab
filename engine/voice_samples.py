"""Hear British voices side by side before choosing one (issue #2).

Usage:
  python -m engine.voice_samples                     lists the voices, script lines and cost
  python -m engine.voice_samples --make              makes the recordings and a page to compare them
  python -m engine.voice_samples --make --per-gender 4 --script music_school

Every voice reads the same lines from a call script, so the only difference is
the voice. ElevenLabs voices come from your own ElevenLabs account (add British
voices to My Voices first), Deepgram voices are its British Aura-2 pair. A
provider without a key is skipped.

Recordings go to recordings/voices/ (ignored by git) with an index.html to
listen on and a scores.csv to fill in. Nothing is spent without --make.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv

from engine.script import CallScript
from engine.stacks.common import DEFAULT_SCRIPT
from engine.voices import TTS_OPTIONS

OUT_DIR = Path(__file__).resolve().parent.parent / "recordings" / "voices"
ELEVENLABS_URL = "https://api.elevenlabs.io"
DEEPGRAM_URL = "https://api.deepgram.com/v1/speak"
GENDERS = ("female", "male")
SCORE_FIELDS = ("file", "provider", "voice", "gender", "voice_id",
                "natural_1_to_5", "clear_1_to_5", "british_1_to_5", "notes")


@dataclass(frozen=True)
class Voice:
    option: str  # key in TTS_OPTIONS
    voice_id: str
    name: str
    gender: str

    @property
    def provider(self) -> str:
        return TTS_OPTIONS[self.option].provider

    @property
    def file_name(self) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", self.name.lower()).strip("-")[:40] or "voice"
        # Part of the ID keeps two voices with the same name apart.
        tail = re.sub(r"[^A-Za-z0-9]", "", self.voice_id)[-6:]
        return f"{self.provider.lower()}-{self.gender}-{slug}-{tail}.mp3"


# The Aura-2 voices Deepgram lists as en-gb (checked 28 Dec 2026).
DEEPGRAM_BRITISH = (
    Voice("deepgram_aura2", "aura-2-pandora-en", "Pandora", "female"),
    Voice("deepgram_aura2", "aura-2-draco-en", "Draco", "male"),
)


def sample_text(script: CallScript) -> str:
    """The opening, one objection answer and the close: what a caller really says."""
    parts = [script.opening, next(iter(script.objections.values()), ""), script.close]
    return " ".join(p.strip() for p in parts if p and p.strip())


def cost_usd(voices: list[Voice], text: str) -> float:
    """List price for every voice to read the text once."""
    return round(sum(len(text) / 1000 * TTS_OPTIONS[v.option].usd_per_1k_chars for v in voices), 4)


def _get_json(url: str, headers: dict, opener: Callable) -> dict:
    request = urllib.request.Request(url, headers={**headers, "User-Agent": "voice-agent-lab"})
    with opener(request, timeout=30) as response:
        return json.load(response)


def elevenlabs_british_voices(api_key: str, opener: Callable = urllib.request.urlopen) -> list[Voice]:
    """British voices on your ElevenLabs account, by the accent label. Costs nothing."""
    voices, token = [], None
    while True:
        query = {"page_size": 100, "sort": "name", "sort_direction": "asc"}
        if token:
            query["next_page_token"] = token
        page = _get_json(f"{ELEVENLABS_URL}/v2/voices?{urllib.parse.urlencode(query)}",
                         {"xi-api-key": api_key}, opener)
        for v in page.get("voices", []):
            labels = v.get("labels") or {}
            gender = str(labels.get("gender", "")).lower()
            if "british" in str(labels.get("accent", "")).lower() and gender in GENDERS:
                voices.append(Voice("elevenlabs_flash", v["voice_id"], v.get("name") or v["voice_id"], gender))
        token = page.get("next_page_token")
        if not (page.get("has_more") and token):
            return voices


def shortlist(voices: list[Voice], per_gender: int) -> list[Voice]:
    """The first few of each gender from each provider, so the bill stays small."""
    picked: list[Voice] = []
    for voice in voices:
        same = [v for v in picked if (v.option, v.gender) == (voice.option, voice.gender)]
        if len(same) < per_gender:
            picked.append(voice)
    return picked


def synthesise(voice: Voice, text: str, keys: dict[str, str], opener: Callable = urllib.request.urlopen) -> bytes:
    """One MP3 of the voice reading the text. This is the part that costs money."""
    key = keys[voice.option]
    if voice.option == "elevenlabs_flash":
        url = f"{ELEVENLABS_URL}/v1/text-to-speech/{urllib.parse.quote(voice.voice_id, safe='')}?output_format=mp3_44100_128"
        body = {"text": text, "model_id": TTS_OPTIONS[voice.option].model}
        auth = {"xi-api-key": key}
    else:
        url = f"{DEEPGRAM_URL}?{urllib.parse.urlencode({'model': voice.voice_id, 'encoding': 'mp3'})}"
        body = {"text": text}
        auth = {"Authorization": f"Token {key}"}
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={**auth, "Content-Type": "application/json", "User-Agent": "voice-agent-lab"},
    )
    with opener(request, timeout=60) as response:
        return response.read()


def comparison_page(voices: list[Voice], text: str) -> str:
    rows = "\n".join(
        f'<section><h2>{html.escape(v.name)}</h2><p>{html.escape(v.provider)}, {v.gender}</p>'
        f'<audio controls preload="none" src="{html.escape(v.file_name)}"></audio>'
        f"<p><code>{html.escape(v.voice_id)}</code></p></section>"
        for v in voices
    )
    return f"""<!doctype html>
<html lang="en-GB">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>British voice samples</title>
<style>
body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 44rem; margin: 2rem auto; padding: 0 1rem; }}
section {{ border-top: 1px solid #ccc; padding: 1rem 0; }}
h2 {{ margin: 0; font-size: 1.1rem; }}
audio {{ width: 100%; }}
</style>
<h1>British voice samples</h1>
<p>Every voice reads the same lines. Score each one in scores.csv.</p>
<blockquote>{html.escape(text)}</blockquote>
{rows}
</html>
"""


def write_score_sheet(voices: list[Voice], path: Path) -> None:
    """Add new voices to the score sheet and keep any scores already filled in."""
    rows: dict[str, dict] = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            rows = {r["file"]: r for r in csv.DictReader(f)}
    for v in voices:
        rows.setdefault(v.file_name, {
            "file": v.file_name, "provider": v.provider, "voice": v.name,
            "gender": v.gender, "voice_id": v.voice_id,
        })
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, SCORE_FIELDS, restval="", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows.values())


def _why(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        reasons = {401: "the key was rejected", 402: "this voice needs a paid plan",
                   403: "the key is not allowed to do this", 429: "too many requests, try again shortly"}
        return reasons.get(error.code, f"HTTP {error.code}")
    return str(error)


def make_samples(voices: list[Voice], text: str, keys: dict[str, str], folder: Path = OUT_DIR,
                 opener: Callable = urllib.request.urlopen) -> tuple[list[Voice], list[str]]:
    """Save one MP3 per voice plus the page and score sheet. One bad voice does not stop the rest."""
    folder.mkdir(parents=True, exist_ok=True)
    made, problems = [], []
    for voice in voices:
        try:
            audio = synthesise(voice, text, keys, opener)
        except (urllib.error.URLError, TimeoutError) as e:
            problems.append(f"{voice.provider} {voice.name}: {_why(e)}")
            continue
        (folder / voice.file_name).write_bytes(audio)
        made.append(voice)
    if made:
        (folder / "index.html").write_text(comparison_page(made, text), encoding="utf-8")
        write_score_sheet(made, folder / "scores.csv")
    return made, problems


def main(argv: list[str] | None = None, opener: Callable = urllib.request.urlopen) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--make", action="store_true", help="make the recordings (uses your provider credit)")
    parser.add_argument("--script", default=DEFAULT_SCRIPT, help="script name in engine/scripts/")
    parser.add_argument("--per-gender", type=int, default=3, help="most voices of each gender per provider")
    parser.add_argument("--out", type=Path, default=OUT_DIR, help="folder for the recordings")
    args = parser.parse_args(argv)
    if args.per_gender < 1:
        parser.error("--per-gender must be at least 1")
    load_dotenv()

    try:
        text = sample_text(CallScript.load(args.script))
    except FileNotFoundError:
        parser.error(f"there is no engine/scripts/{args.script}.yaml")
    keys = {"elevenlabs_flash": os.getenv("ELEVENLABS_API_KEY", "").strip(),
            "deepgram_aura2": os.getenv("DEEPGRAM_API_KEY", "").strip()}
    voices: list[Voice] = []
    if keys["elevenlabs_flash"]:
        try:
            found = elevenlabs_british_voices(keys["elevenlabs_flash"], opener)
            voices += found
            if not found:
                print("ElevenLabs: no British voices on your account yet. Add some to My Voices first.")
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"ElevenLabs: could not list voices, {_why(e)}")
    else:
        print("ElevenLabs skipped: ELEVENLABS_API_KEY is empty")
    if not keys["deepgram_aura2"]:
        print("Deepgram: DEEPGRAM_API_KEY is empty" + (", skipped" if args.make else ""))
    if keys["deepgram_aura2"] or not args.make:
        voices += DEEPGRAM_BRITISH
    voices = shortlist(voices, args.per_gender)

    if not voices:
        print("No voices to sample. Add a key to .env first.")
        return 1
    print(f"\nEach voice reads ({len(text)} characters):\n  {text}\n")
    for v in voices:
        print(f"  {v.provider:<11} {v.gender:<7} {v.name}  ({v.voice_id})")
    print(f"\nCost at list price: about ${cost_usd(voices, text):.2f}")
    if not args.make:
        print("Nothing made yet. Add --make to record them.")
        return 0

    made, problems = make_samples(voices, text, keys, args.out, opener)
    for p in problems:
        print(f"Could not make {p}")
    if not made:
        return 1
    print(f"Made {len(made)}. Listen: {args.out / 'index.html'}")
    print("Then put the voice ID you like best in ELEVENLABS_VOICE_ID (the test stacks use ElevenLabs).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
