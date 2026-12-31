import base64
import io
import json
import struct
import urllib.error

import pytest

from engine import speak as sp
from engine.speak import SpeakError, Style

PCM = b"\x01\x00\x02\x00" * 50


class FakeApi:
    """Answers speech requests the way each provider does, and remembers what was asked."""

    def __init__(self, fail=None, wav=None):
        self.fail, self.requests = fail, []
        self.wav = sp.write_wav(PCM) if wav is None else wav

    def __call__(self, request, timeout):
        self.requests.append(request)
        if self.fail:
            raise urllib.error.HTTPError(request.full_url, self.fail, "no", {}, None)
        sound = base64.b64encode(self.wav).decode()
        if "ai-gateway" in request.full_url:
            return io.BytesIO(json.dumps({"audio": sound}).encode())
        if "generativelanguage" in request.full_url:
            return io.BytesIO(json.dumps(
                {"candidates": [{"content": {"parts": [{"inlineData": {"data": sound}}]}}]}).encode())
        return io.BytesIO(b"mp3-bytes")

    def body(self, n=0):
        return json.loads(self.requests[n].data)


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    monkeypatch.setattr(sp, "load_dotenv", lambda: None)
    for key, _, _ in sp.PROVIDERS.values():
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("SPEAK_STYLE", raising=False)


def test_every_style_loads_with_a_voice_and_directions():
    assert sp.DEFAULT_STYLE in sp.style_names()
    for name in sp.style_names():
        style = Style.load(name)
        assert style.voice and style.description and len(style.instructions) > 40
        assert "\n" not in style.instructions


def test_unknown_style_lists_the_real_ones():
    with pytest.raises(SpeakError, match="british_clear"):
        Style.load("nope")


def test_first_provider_with_a_key_is_used():
    assert sp.pick_provider({"DEEPGRAM_API_KEY": "d", "GOOGLE_API_KEY": "g"}) == "gemini"
    assert sp.pick_provider({"DEEPGRAM_API_KEY": "d", "GOOGLE_API_KEY": "g"}, "deepgram") == "deepgram"


def test_missing_keys_are_named():
    with pytest.raises(SpeakError, match="AI_GATEWAY_API_KEY"):
        sp.pick_provider({})
    with pytest.raises(SpeakError, match="GOOGLE_API_KEY is not set"):
        sp.pick_provider({"DEEPGRAM_API_KEY": "d"}, "gemini")


def test_gateway_request_carries_the_voice_and_the_accent():
    api = FakeApi()
    sp.speak("Hello there", "north_west_england", env={"AI_GATEWAY_API_KEY": "gw"}, opener=api)
    request, body = api.requests[0], api.body()
    assert request.full_url == sp.GATEWAY_URL
    assert request.get_header("Authorization") == "Bearer gw"
    assert request.get_header("Ai-model-id") == "google/gemini-3.8-flash-tts"
    assert body["text"] == "Hello there" and body["voice"] == "Vindemiatrix" and body["language"] == "en"
    assert "Cheshire" in body["instructions"]


def test_gemini_request_matches_googles_api():
    api = FakeApi()
    sp.speak("Hola", "spanish_spain", env={"GOOGLE_API_KEY": "g"}, opener=api)
    request, body = api.requests[0], api.body()
    assert request.full_url.endswith("/models/gemini-3.8-flash-tts:generateContent")
    assert request.get_header("X-goog-api-key") == "g"
    part = body["contents"][0]["parts"][0]
    assert part["text"] == "Hola" and "Granada" in part["speech_metadata"]["style"]
    assert body["generationConfig"]["speechConfig"]["voiceConfig"] == {"voice": "Vindemiatrix"}


def test_model_can_be_swapped():
    api = FakeApi()
    sp.speak("Hi", env={"GOOGLE_API_KEY": "g", "SPEAK_MODEL": "gemini-3.8-flash-lite-tts"}, opener=api)
    assert "gemini-3.8-flash-lite-tts:generateContent" in api.requests[0].full_url


def test_elevenlabs_and_deepgram_return_mp3(tmp_path):
    api = FakeApi()
    env = {"ELEVENLABS_API_KEY": "e", "ELEVENLABS_VOICE_ID": "abc", "DEEPGRAM_API_KEY": "d"}
    assert sp.speak("Hello", env=env, opener=api, out=tmp_path / "a.wav") == b"mp3-bytes"
    assert (tmp_path / "a.mp3").read_bytes() == b"mp3-bytes"  # the ending is corrected
    assert "/text-to-speech/abc?" in api.requests[0].full_url
    sp.speak("Hello", provider="deepgram", env=env, opener=api)
    assert "model=aura-2-pandora-en" in api.requests[1].full_url


def test_elevenlabs_needs_a_voice():
    with pytest.raises(SpeakError, match="ELEVENLABS_VOICE_ID"):
        sp.speak("Hello", env={"ELEVENLABS_API_KEY": "e"}, opener=FakeApi())


def test_long_text_is_split_at_sentences():
    text = " ".join(f"Sentence number {i} is here." for i in range(200))
    pieces = sp.split_text(text, 300)
    assert all(len(p) <= 300 for p in pieces) and all(p.endswith(".") for p in pieces)
    assert " ".join(pieces) == text


def test_one_very_long_sentence_is_still_split():
    pieces = sp.split_text("word " * 500, 100)
    assert all(len(p) <= 100 for p in pieces) and "".join(pieces).count("word") == 500


def test_long_text_comes_back_as_one_wav(tmp_path):
    api = FakeApi()
    text = " ".join(f"Sentence number {i} is here." for i in range(150))
    audio = sp.speak(text, env={"GOOGLE_API_KEY": "g"}, opener=api, out=tmp_path / "long")
    assert len(api.requests) == len(sp.split_text(text)) > 1
    pcm, rate, channels, bits = sp.read_wav(audio)
    assert pcm == PCM * len(api.requests) and (rate, channels, bits) == (24000, 1, 16)
    assert struct.unpack_from("<I", audio, 4)[0] == len(audio) - 8
    assert (tmp_path / "long.wav").read_bytes() == audio


def test_streamed_wav_with_no_length_is_repaired():
    broken = bytearray(sp.write_wav(PCM))
    struct.pack_into("<I", broken, 4, 0xFFFFFFFF)
    struct.pack_into("<I", broken, 40, 0)
    assert sp.join_audio([bytes(broken)], "wav") == sp.write_wav(PCM)


def test_bare_sound_gets_a_header():
    assert sp.join_audio([PCM], "wav") == sp.write_wav(PCM)


def test_other_sample_rates_are_kept():
    wav = sp.write_wav(PCM, rate=44100, channels=2)
    assert sp.read_wav(wav) == (PCM, 44100, 2, 16)


def test_refused_requests_say_why():
    with pytest.raises(SpeakError, match="key was rejected"):
        sp.speak("Hello", env={"GOOGLE_API_KEY": "g"}, opener=FakeApi(fail=401))


def test_empty_text_is_refused_before_anything_is_spent():
    api = FakeApi()
    with pytest.raises(SpeakError):
        sp.speak("   ", env={"GOOGLE_API_KEY": "g"}, opener=api)
    assert api.requests == []


def test_cost_uses_list_prices():
    assert sp.cost_usd("x" * 1000, "gemini") == pytest.approx(0.03)
    assert sp.cost_usd("x" * 1000, "elevenlabs") == pytest.approx(0.04)


def test_cli_lists_styles(capsys):
    assert sp.main(["--styles"]) == 0
    assert "north_west_england" in capsys.readouterr().out


def test_cli_dry_run_spends_nothing(monkeypatch, capsys):
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    api = FakeApi()
    assert sp.main(["Hello there", "--dry-run"], api) == 0
    assert api.requests == [] and "Nothing made" in capsys.readouterr().out


def test_cli_saves_the_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "gw")
    out = tmp_path / "hello.wav"
    assert sp.main(["Hello there", "--style", "north_west_england", "--out", str(out)], FakeApi()) == 0
    assert sp.read_wav(out.read_bytes())[0] == PCM
    assert f"Saved {out}" in capsys.readouterr().out


def test_cli_explains_a_missing_key(capsys):
    assert sp.main(["Hello"]) == 1
    assert "No speech key found" in capsys.readouterr().out
