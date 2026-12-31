"""Turn any text into speech, in the accent and style you ask for.

Usage:
  python -m engine.speak "Hello, how are you getting on?"                 saves speech.wav
  python -m engine.speak "Hola, ¿qué tal?" --style spanish_spain --out hola.wav
  python -m engine.speak --file notes.txt --style north_west_england
  python -m engine.speak --styles                                         lists the styles
  python -m engine.speak "Hello" --dry-run                                shows the cost, makes nothing

From Python:
  from engine.speak import speak
  audio = speak("Hello there", style="north_west_england", out="hello.wav")

A style is a small YAML file in engine/styles/: a voice plus a plain-English
description of how it should sound (accent, pace, tone). Copy one to make your own.

Four providers, and the first one with a key in .env is used:
  gateway     Gemini TTS through Vercel AI Gateway (AI_GATEWAY_API_KEY)
  gemini      Gemini TTS straight from Google (GOOGLE_API_KEY)
  elevenlabs  ElevenLabs (ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID)
  deepgram    Deepgram Aura-2 (DEEPGRAM_API_KEY)
Only the two Gemini routes follow the accent and style description. ElevenLabs
and Deepgram speak in the voice you picked there.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml
from dotenv import load_dotenv

from engine.voices import TTS_OPTIONS

STYLES_DIR = Path(__file__).parent / "styles"
DEFAULT_STYLE = "british_clear"
DEFAULT_MODEL = "gemini-3.8-flash-tts"
GATEWAY_URL = "https://ai-gateway.vercel.sh/v4/ai/speech-model"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"
ELEVENLABS_URL = "https://api.elevenlabs.io/v1/text-to-speech"
DEEPGRAM_URL = "https://api.deepgram.com/v1/speak"
DEEPGRAM_VOICE = "aura-2-pandora-en"

# provider: (setting that holds its key, price entry in engine/voices.py, file type it returns)
PROVIDERS = {
    "gateway": ("AI_GATEWAY_API_KEY", "gemini_flash_tts", "wav"),
    "gemini": ("GOOGLE_API_KEY", "gemini_flash_tts", "wav"),
    "elevenlabs": ("ELEVENLABS_API_KEY", "elevenlabs_flash", "mp3"),
    "deepgram": ("DEEPGRAM_API_KEY", "deepgram_aura2", "mp3"),
}
FOLLOWS_STYLE = ("gateway", "gemini")
# Long text is read a piece at a time, so one slow or failed request never loses the lot.
PIECE_CHARS = 1500


class SpeakError(Exception):
    """Something the person can fix: a missing key, an unknown style, a refused request."""


@dataclass(frozen=True)
class Style:
    name: str
    description: str
    voice: str
    language: str
    instructions: str

    @classmethod
    def load(cls, name: str) -> "Style":
        path = STYLES_DIR / f"{name}.yaml"
        if not path.exists():
            raise SpeakError(f"There is no style called {name!r}. Pick from: {', '.join(style_names())}")
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(name=name, description=data.get("description", ""), voice=data["voice"],
                   language=data.get("language", "en"), instructions=" ".join(data["instructions"].split()))


def style_names() -> list[str]:
    return sorted(p.stem for p in STYLES_DIR.glob("*.yaml"))


def pick_provider(env: dict, wanted: str | None = None) -> str:
    """The provider asked for, or the first one that has a key."""
    if wanted:
        if wanted not in PROVIDERS:
            raise SpeakError(f"Unknown provider {wanted!r}. Pick from: {', '.join(PROVIDERS)}")
        if not str(env.get(PROVIDERS[wanted][0]) or "").strip():
            raise SpeakError(f"{PROVIDERS[wanted][0]} is not set, add it to your .env file")
        return wanted
    for name, (key, _, _) in PROVIDERS.items():
        if str(env.get(key) or "").strip():
            return name
    raise SpeakError("No speech key found. Add one of these to your .env file: "
                     + ", ".join(key for key, _, _ in PROVIDERS.values()))


def split_text(text: str, limit: int = PIECE_CHARS) -> list[str]:
    """Pieces of at most `limit` characters, cut at the end of a sentence where possible."""
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?…])\s+|\n{2,}", text.strip()):
        sentence = " ".join(sentence.split())
        while len(sentence) > limit:  # one very long sentence: cut at a space
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:cut])
            sentence = sentence[cut:].strip()
        if not sentence:
            continue
        if current and len(current) + 1 + len(sentence) > limit:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    return pieces + [current] if current else pieces


def cost_usd(text: str, provider: str) -> float:
    """List price to read the text once."""
    return round(len(text) / 1000 * TTS_OPTIONS[PROVIDERS[provider][1]].usd_per_1k_chars, 4)


def read_wav(data: bytes) -> tuple[bytes, int, int, int]:
    """The sound inside a WAV as (pcm, rate, channels, bits).

    Speech that arrives as a stream can carry a header with no real length, or
    no header at all. Players on phones and tablets refuse those, so the sound
    is lifted out here and given a correct header by write_wav.
    """
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data, 24000, 1, 16  # bare 16-bit sound, the format Gemini streams
    at, rate, channels, bits = 12, 24000, 1, 16
    while at + 8 <= len(data):
        tag, size = data[at:at + 4], struct.unpack_from("<I", data, at + 4)[0]
        end = at + 8 + size
        if tag == b"fmt " and size >= 16:
            channels, rate = struct.unpack_from("<HI", data, at + 10)
            bits = struct.unpack_from("<H", data, at + 22)[0]
        if tag == b"data":
            return data[at + 8:end if size and end <= len(data) else len(data)], rate, channels, bits
        if end > len(data):
            break
        at = end + (size & 1)
    raise SpeakError("The speech came back in a form that could not be read")


def write_wav(pcm: bytes, rate: int = 24000, channels: int = 1, bits: int = 16) -> bytes:
    frame = channels * bits // 8
    pcm = pcm[:len(pcm) - len(pcm) % frame]
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1,
                         channels, rate, rate * frame, frame, bits, b"data", len(pcm))
    return header + pcm


def join_audio(parts: list[bytes], kind: str) -> bytes:
    """One file from the pieces. WAVs are rebuilt under a single header, MP3s play back to back."""
    if kind != "wav":
        return b"".join(parts)
    sounds = [read_wav(p) for p in parts]
    _, rate, channels, bits = sounds[0]
    return write_wav(b"".join(s[0] for s in sounds), rate, channels, bits)


def _post(url: str, headers: dict, body: dict, opener: Callable) -> bytes:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={**headers, "Content-Type": "application/json", "User-Agent": "voice-agent-lab"},
    )
    try:
        with opener(request, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as e:
        reasons = {400: "the request was refused, check the voice name and model",
                   401: "the key was rejected", 402: "this needs a paid plan or more credit",
                   403: "the key is not allowed to do this", 429: "too many requests, try again shortly"}
        raise SpeakError(reasons.get(e.code, f"the provider answered HTTP {e.code}")) from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise SpeakError(f"could not reach the provider: {e}") from e


def synthesise(text: str, style: Style, provider: str, env: dict,
               opener: Callable = urllib.request.urlopen) -> bytes:
    """One piece of text read aloud. This is the part that costs money."""
    key = str(env[PROVIDERS[provider][0]]).strip()
    model = str(env.get("SPEAK_MODEL") or DEFAULT_MODEL).strip()
    if provider == "gateway":
        answer = _post(GATEWAY_URL, {
            "Authorization": f"Bearer {key}",
            "ai-gateway-protocol-version": "0.0.1",
            "ai-speech-model-specification-version": "4",
            "ai-model-id": model if "/" in model else f"google/{model}",
        }, {"text": text, "voice": style.voice, "language": style.language,
            "instructions": style.instructions}, opener)
        return base64.b64decode(json.loads(answer)["audio"])
    if provider == "gemini":
        answer = _post(f"{GEMINI_URL}/{urllib.parse.quote(model.split('/')[-1])}:generateContent",
                       {"x-goog-api-key": key}, {
            "contents": [{"role": "user", "parts": [
                {"text": text, "speech_metadata": {"style": style.instructions}}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"voice": style.voice}}},
        }, opener)
        try:
            return base64.b64decode(json.loads(answer)["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
        except (KeyError, IndexError, TypeError) as e:
            raise SpeakError("Gemini answered without any sound, try again or shorten the text") from e
    if provider == "elevenlabs":
        voice = str(env.get("ELEVENLABS_VOICE_ID") or "").strip()
        if not voice:
            raise SpeakError("ELEVENLABS_VOICE_ID is not set, add it to your .env file")
        return _post(f"{ELEVENLABS_URL}/{urllib.parse.quote(voice, safe='')}?output_format=mp3_44100_128",
                     {"xi-api-key": key}, {"text": text, "model_id": TTS_OPTIONS["elevenlabs_flash"].model}, opener)
    query = urllib.parse.urlencode({"model": env.get("DEEPGRAM_VOICE") or DEEPGRAM_VOICE, "encoding": "mp3"})
    return _post(f"{DEEPGRAM_URL}?{query}", {"Authorization": f"Token {key}"}, {"text": text}, opener)


def speak(text: str, style: str = DEFAULT_STYLE, provider: str | None = None, out: str | Path | None = None,
          env: dict | None = None, opener: Callable = urllib.request.urlopen) -> bytes:
    """Read the text aloud and return the audio. Saves it too when `out` is given.

    Gemini returns a WAV, ElevenLabs and Deepgram an MP3. When `out` has the
    wrong ending for the provider it is corrected, so the file always plays.
    """
    if not text or not text.strip():
        raise SpeakError("There is no text to read")
    env = os.environ if env is None else env
    chosen = pick_provider(env, provider)
    look = Style.load(style)
    kind = PROVIDERS[chosen][2]
    audio = join_audio([synthesise(piece, look, chosen, env, opener) for piece in split_text(text)], kind)
    if out is not None:
        path = Path(out).with_suffix(f".{kind}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(audio)
    return audio


def main(argv: list[str] | None = None, opener: Callable = urllib.request.urlopen) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("text", nargs="?", help="what to say")
    parser.add_argument("--file", type=Path, help="read the text from a file instead")
    parser.add_argument("--style", default=None, help=f"a style from engine/styles/ (default {DEFAULT_STYLE})")
    parser.add_argument("--provider", choices=list(PROVIDERS), help="default: the first one with a key")
    parser.add_argument("--out", type=Path, default=Path("speech"), help="where to save it (default speech.wav)")
    parser.add_argument("--styles", action="store_true", help="list the styles and stop")
    parser.add_argument("--dry-run", action="store_true", help="show the cost and make nothing")
    args = parser.parse_args(argv)
    load_dotenv()

    if args.styles:
        for name in style_names():
            print(f"{name:<26} {Style.load(name).description}")
        return 0
    text = args.file.read_text(encoding="utf-8") if args.file else (args.text or "")
    style = args.style or os.getenv("SPEAK_STYLE") or DEFAULT_STYLE
    try:
        if not text.strip():
            raise SpeakError("Give some text to read, or a file with --file")
        provider = pick_provider(os.environ, args.provider)
        Style.load(style)
        pieces = len(split_text(text))
        print(f"{len(text)} characters in {pieces} piece{'s' if pieces != 1 else ''}, "
              f"{provider}, style {style}. About ${cost_usd(text, provider):.4f} at list price.")
        if provider not in FOLLOWS_STYLE:
            print(f"Note: {provider} speaks in its own voice and does not follow the style's accent.")
        if args.dry_run:
            print("Nothing made. Leave off --dry-run to make it.")
            return 0
        speak(text, style, provider, args.out, opener=opener)
    except SpeakError as e:
        print(f"Could not make the speech: {e}")
        return 1
    print(f"Saved {args.out.with_suffix('.' + PROVIDERS[provider][2])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
