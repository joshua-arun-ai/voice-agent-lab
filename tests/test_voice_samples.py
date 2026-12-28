import csv
import io
import json
import urllib.error

import pytest

from engine import voice_samples as vs
from engine.script import CallScript
from engine.voice_samples import DEEPGRAM_BRITISH, Voice

KEYS = {"elevenlabs_flash": "el-key", "deepgram_aura2": "dg-key"}
ALICE = Voice("elevenlabs_flash", "abc123XYZ", "Alice", "female")


class FakeApi:
    """Answers voice lists and speech requests, and remembers what was asked."""

    def __init__(self, pages=(), fail=None):
        self.pages, self.fail, self.requests = list(pages), fail or {}, []

    def __call__(self, request, timeout):
        self.requests.append(request)
        for part, code in self.fail.items():
            if part in request.full_url:
                raise urllib.error.HTTPError(request.full_url, code, "no", {}, None)
        if "/v2/voices" in request.full_url:
            return io.BytesIO(json.dumps(self.pages.pop(0)).encode())
        return io.BytesIO(b"mp3-bytes")

    @property
    def speech(self):
        return [r for r in self.requests if r.get_method() == "POST"]


def eleven(voice_id, name, accent="british", gender="female"):
    return {"voice_id": voice_id, "name": name, "labels": {"accent": accent, "gender": gender}}


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    monkeypatch.setattr(vs, "load_dotenv", lambda: None)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)


def test_sample_text_uses_opening_an_objection_and_close():
    script = CallScript.load("restaurant_cafe")
    text = vs.sample_text(script)
    assert text.startswith(script.opening) and text.endswith(script.close)
    assert next(iter(script.objections.values())) in text
    assert len(text) < 2000


def test_british_voices_only_across_pages():
    api = FakeApi([
        {"voices": [eleven("1", "Alice"), eleven("2", "Bob", "american", "male")],
         "has_more": True, "next_page_token": "p2"},
        {"voices": [eleven("3", "Carl", "British", "male"), {"voice_id": "4", "name": "None", "labels": None}],
         "has_more": False, "next_page_token": None},
    ])
    assert [v.name for v in vs.elevenlabs_british_voices("el-key", api)] == ["Alice", "Carl"]
    assert "next_page_token=p2" in api.requests[1].full_url
    assert api.requests[0].get_header("Xi-api-key") == "el-key"


def test_shortlist_limits_each_gender_per_provider():
    many = [Voice("elevenlabs_flash", str(i), f"V{i}", g) for i in range(5) for g in vs.GENDERS]
    picked = vs.shortlist(many + list(DEEPGRAM_BRITISH), 2)
    assert len(picked) == 6
    assert set(DEEPGRAM_BRITISH) <= set(picked)


def test_cost_uses_list_prices():
    assert vs.cost_usd([ALICE, DEEPGRAM_BRITISH[0]], "x" * 1000) == pytest.approx(0.07)


def test_elevenlabs_speech_request():
    api = FakeApi()
    assert vs.synthesise(ALICE, "Hello", KEYS, api) == b"mp3-bytes"
    request = api.requests[0]
    assert "/v1/text-to-speech/abc123XYZ?" in request.full_url
    assert json.loads(request.data) == {"text": "Hello", "model_id": "eleven_flash_v2_5"}
    assert request.get_header("Xi-api-key") == "el-key"


def test_deepgram_speech_request():
    api = FakeApi()
    vs.synthesise(DEEPGRAM_BRITISH[0], "Hello", KEYS, api)
    request = api.requests[0]
    assert "model=aura-2-pandora-en" in request.full_url
    assert request.get_header("Authorization") == "Token dg-key"


def test_same_name_voices_get_different_files():
    twin = Voice("elevenlabs_flash", "zzz999", "Alice", "female")
    assert twin.file_name != ALICE.file_name


def test_one_failed_voice_does_not_stop_the_rest(tmp_path):
    api = FakeApi(fail={"abc123XYZ": 402})
    made, problems = vs.make_samples([ALICE, *DEEPGRAM_BRITISH], "Hello", KEYS, tmp_path, api)
    assert made == list(DEEPGRAM_BRITISH)
    assert problems == ["ElevenLabs Alice: this voice needs a paid plan"]
    page = (tmp_path / "index.html").read_text()
    assert all(v.file_name in page and (tmp_path / v.file_name).exists() for v in made)
    assert ALICE.file_name not in page


def test_page_escapes_names():
    page = vs.comparison_page([Voice("elevenlabs_flash", "1", "<b>Al</b>", "male")], "Tea & cake")
    assert "<b>Al</b>" not in page and "Tea &amp; cake" in page


def test_score_sheet_keeps_scores_on_a_second_run(tmp_path):
    path = tmp_path / "scores.csv"
    vs.write_score_sheet([ALICE], path)
    rows = list(csv.DictReader(path.open()))
    rows[0]["natural_1_to_5"] = "5"
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, vs.SCORE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    vs.write_score_sheet([ALICE, *DEEPGRAM_BRITISH], path)
    rows = list(csv.DictReader(path.open()))
    assert len(rows) == 3 and rows[0]["natural_1_to_5"] == "5"


def test_preview_never_makes_speech(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-key")
    api = FakeApi([{"voices": [eleven("1", "Alice")], "has_more": False}])
    assert vs.main(["--out", str(tmp_path / "out")], api) == 0
    assert api.speech == [] and not (tmp_path / "out").exists()
    out = capsys.readouterr().out
    assert "Alice" in out and "Pandora" in out and "el-key" not in out


def test_make_skips_a_provider_without_a_key(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")
    api = FakeApi()
    assert vs.main(["--make", "--out", str(tmp_path)], api) == 0
    assert len(api.speech) == 2
    assert len(list(tmp_path.glob("*.mp3"))) == 2


def test_make_without_keys_stops(tmp_path):
    api = FakeApi()
    assert vs.main(["--make", "--out", str(tmp_path)], api) == 1
    assert api.requests == []
