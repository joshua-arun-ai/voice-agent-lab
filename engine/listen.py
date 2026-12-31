"""Write down what is said in a recording (speech to text).

Usage:
  python -m engine.listen recording.m4a
  python -m engine.listen recording.wav --language es
  python -m engine.listen recording.mp3 --language multi     more than one language in the same recording

From Python:
  from engine.listen import listen
  text = listen("recording.m4a")

Two providers, and the first one with a key in .env is used:
  deepgram   Deepgram Nova-3 (DEEPGRAM_API_KEY)
  gateway    A transcription model through Vercel AI Gateway (AI_GATEWAY_API_KEY)
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv

from engine.voices import DEFAULT_PAIRING, STT_OPTIONS

DEEPGRAM_URL = "https://api.deepgram.com/v1/listen"
GATEWAY_URL = "https://ai-gateway.vercel.sh/v4/ai/transcription-model"
GATEWAY_MODEL = "openai/gpt-4o-mini-transcribe"
PROVIDERS = {"deepgram": "DEEPGRAM_API_KEY", "gateway": "AI_GATEWAY_API_KEY"}
TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4",
         ".webm": "audio/webm", ".ogg": "audio/ogg", ".aac": "audio/aac", ".flac": "audio/flac"}


class ListenError(Exception):
    """Something the person can fix: a missing key, an unknown file type, a refused request."""


def pick_provider(env: dict, wanted: str | None = None) -> str:
    if wanted:
        if wanted not in PROVIDERS:
            raise ListenError(f"Unknown provider {wanted!r}. Pick from: {', '.join(PROVIDERS)}")
        if not str(env.get(PROVIDERS[wanted]) or "").strip():
            raise ListenError(f"{PROVIDERS[wanted]} is not set, add it to your .env file")
        return wanted
    for name, key in PROVIDERS.items():
        if str(env.get(key) or "").strip():
            return name
    raise ListenError("No key found. Add DEEPGRAM_API_KEY or AI_GATEWAY_API_KEY to your .env file")


def media_type(path: Path) -> str:
    try:
        return TYPES[path.suffix.lower()]
    except KeyError:
        raise ListenError(f"{path.suffix or 'That file type'} is not supported. Use one of: {', '.join(sorted(TYPES))}")


def transcribe(audio: bytes, kind: str, provider: str, env: dict, language: str = "en-GB",
               opener: Callable = urllib.request.urlopen) -> str:
    """The words in the recording. This is the part that costs money."""
    key = str(env[PROVIDERS[provider]]).strip()
    if provider == "deepgram":
        query = urllib.parse.urlencode({"model": STT_OPTIONS[DEFAULT_PAIRING["stt"]].model,
                                        "language": language, "smart_format": "true"})
        request = urllib.request.Request(f"{DEEPGRAM_URL}?{query}", data=audio, method="POST", headers={
            "Authorization": f"Token {key}", "Content-Type": kind, "User-Agent": "voice-agent-lab"})
    else:
        model = str(env.get("LISTEN_MODEL") or GATEWAY_MODEL).strip()
        body = {"audio": base64.b64encode(audio).decode(), "mediaType": kind}
        request = urllib.request.Request(GATEWAY_URL, data=json.dumps(body).encode(), method="POST", headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json",
            "ai-gateway-protocol-version": "0.0.1", "ai-transcription-model-specification-version": "4",
            "ai-model-id": model, "User-Agent": "voice-agent-lab"})
    try:
        with opener(request, timeout=120) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as e:
        reasons = {401: "the key was rejected", 402: "this needs a paid plan or more credit",
                   403: "the key is not allowed to do this", 429: "too many requests, try again shortly"}
        raise ListenError(reasons.get(e.code, f"the provider answered HTTP {e.code}")) from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise ListenError(f"could not reach the provider: {e}") from e
    try:
        if provider == "deepgram":
            return answer["results"]["channels"][0]["alternatives"][0]["transcript"].strip()
        return str(answer["text"]).strip()
    except (KeyError, IndexError, TypeError) as e:
        raise ListenError("the provider answered without any words") from e


def listen(path: str | Path, language: str = "en-GB", provider: str | None = None, env: dict | None = None,
           opener: Callable = urllib.request.urlopen) -> str:
    """Read a recording from disk and return what was said."""
    path = Path(path)
    env = os.environ if env is None else env
    kind = media_type(path)
    if not path.exists():
        raise ListenError(f"There is no file at {path}")
    return transcribe(path.read_bytes(), kind, pick_provider(env, provider), env, language, opener)


def main(argv: list[str] | None = None, opener: Callable = urllib.request.urlopen) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("recording", type=Path, help="an audio file")
    parser.add_argument("--language", default="en-GB", help="en-GB, es, or multi for a mix (Deepgram only)")
    parser.add_argument("--provider", choices=list(PROVIDERS), help="default: the first one with a key")
    args = parser.parse_args(argv)
    load_dotenv()
    try:
        print(listen(args.recording, args.language, args.provider, opener=opener))
    except ListenError as e:
        print(f"Could not write it down: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
