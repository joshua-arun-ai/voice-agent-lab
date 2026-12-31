import base64
import io
import json
import urllib.error

import pytest

from engine import listen as ls
from engine.listen import ListenError


class FakeApi:
    def __init__(self, fail=None):
        self.fail, self.requests = fail, []

    def __call__(self, request, timeout):
        self.requests.append(request)
        if self.fail:
            raise urllib.error.HTTPError(request.full_url, self.fail, "no", {}, None)
        if "deepgram" in request.full_url:
            answer = {"results": {"channels": [{"alternatives": [{"transcript": " Hello there. "}]}]}}
        else:
            answer = {"text": "Hola, buenas tardes."}
        return io.BytesIO(json.dumps(answer).encode())


@pytest.fixture
def recording(tmp_path):
    path = tmp_path / "note.m4a"
    path.write_bytes(b"sound")
    return path


def test_deepgram_gets_the_file_and_british_english(recording):
    api = FakeApi()
    assert ls.listen(recording, env={"DEEPGRAM_API_KEY": "d"}, opener=api) == "Hello there."
    request = api.requests[0]
    assert "model=nova-3" in request.full_url and "language=en-GB" in request.full_url
    assert request.data == b"sound" and request.get_header("Content-type") == "audio/mp4"
    assert request.get_header("Authorization") == "Token d"


def test_gateway_gets_the_recording_as_text(recording):
    api = FakeApi()
    assert ls.listen(recording, "es", env={"AI_GATEWAY_API_KEY": "gw"}, opener=api) == "Hola, buenas tardes."
    request = api.requests[0]
    assert json.loads(request.data) == {"audio": base64.b64encode(b"sound").decode(), "mediaType": "audio/mp4"}
    assert request.get_header("Ai-model-id") == ls.GATEWAY_MODEL


def test_missing_key_and_odd_files_are_explained(recording, tmp_path):
    with pytest.raises(ListenError, match="DEEPGRAM_API_KEY"):
        ls.listen(recording, env={})
    with pytest.raises(ListenError, match="not supported"):
        ls.listen(tmp_path / "notes.txt", env={"DEEPGRAM_API_KEY": "d"})
    with pytest.raises(ListenError, match="no file"):
        ls.listen(tmp_path / "gone.wav", env={"DEEPGRAM_API_KEY": "d"})


def test_refused_requests_say_why(recording):
    with pytest.raises(ListenError, match="key was rejected"):
        ls.listen(recording, env={"DEEPGRAM_API_KEY": "d"}, opener=FakeApi(fail=401))


def test_cli_prints_the_words(recording, monkeypatch, capsys):
    monkeypatch.setattr(ls, "load_dotenv", lambda: None)
    monkeypatch.setenv("DEEPGRAM_API_KEY", "d")
    assert ls.main([str(recording)], FakeApi()) == 0
    assert capsys.readouterr().out.strip() == "Hello there."
