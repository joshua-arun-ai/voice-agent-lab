import io
import json
import urllib.error

import pytest

from engine import check
from engine.check import FAIL, OK, WARN, run_checks, ready_to_call

FULL = {
    "LLM_PROVIDER": "claude",
    "ANTHROPIC_API_KEY": "sk-test",
    "CALL_SCRIPT": "restaurant_cafe",
    "CONSENTED_NUMBERS": "07700 900123, +44 7700 900456",
    "CALLER_ID": "07700 900999",
    "DEEPGRAM_API_KEY": "dg",
    "ELEVENLABS_API_KEY": "el",
    "ELEVENLABS_VOICE_ID": "voice",
    "VAPI_API_KEY": "vapi",
    "VAPI_PHONE_NUMBER_ID": "pn_1",
}


def by_name(checks):
    return {c.name: c for c in checks}


def test_full_setup_is_ready():
    checks = run_checks(FULL)
    assert ready_to_call(checks)
    assert all(c.status == OK for c in checks)


def test_empty_setup_lists_what_to_fix():
    checks = by_name(run_checks({}))
    assert checks["LLM"].status == FAIL and "ANTHROPIC_API_KEY" in checks["LLM"].detail
    assert checks["Consent list"].status == FAIL
    assert checks["Outbound call"].status == FAIL
    assert checks["Pipecat stack"].status == WARN
    assert checks["Caller ID"].status == WARN
    assert not ready_to_call(list(checks.values()))


def test_unknown_llm_provider():
    c = check.check_llm({"LLM_PROVIDER": "nope"})
    assert c.status == FAIL and "LLM_PROVIDER" in c.detail


def test_open_weight_needs_model_name():
    env = {"LLM_PROVIDER": "open_weight", "OPEN_WEIGHT_BASE_URL": "http://x"}
    assert check.check_llm(env).status == FAIL
    assert check.check_llm({**env, "LLM_MODEL": "m"}).status == OK


def test_missing_script():
    c = check.check_script({"CALL_SCRIPT": "does_not_exist"})
    assert c.status == FAIL and "does_not_exist" in c.detail


def test_bad_consent_entry_is_masked():
    c = check.check_consent({"CONSENTED_NUMBERS": "07700900123,+14155550100"})
    assert c.status == FAIL
    assert "4155550" not in c.detail


def test_keys_are_never_printed(capsys, monkeypatch):
    for k, v in FULL.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(check, "load_dotenv", lambda: None)
    assert check.main([]) == 0
    out = capsys.readouterr().out
    for secret in ("sk-test", "07700 900123", "900123"):
        assert secret not in out
    assert "Ready" in out


def test_main_fails_when_not_ready(capsys, monkeypatch):
    for k in FULL:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(check, "load_dotenv", lambda: None)
    assert check.main([]) == 1
    assert "FIX" in capsys.readouterr().out


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_returning(body):
    seen = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["method"] = request.get_method()
        return FakeResponse(json.dumps(body).encode())

    opener.seen = seen
    return opener


def test_vapi_number_that_can_call_out():
    opener = opener_returning({"provider": "twilio", "number": "+447700900777"})
    c = check.check_vapi_number(FULL, opener)
    assert c.status == OK and "twilio" in c.detail
    assert opener.seen["method"] == "GET"
    assert opener.seen["url"].endswith("/phone-number/pn_1")


def test_free_vapi_number_is_refused():
    c = check.check_vapi_number(FULL, opener_returning({"provider": "vapi", "number": "+14155550100"}))
    assert c.status == FAIL and "free Vapi number" in c.detail


def test_non_uk_imported_number_is_a_warning():
    c = check.check_vapi_number(FULL, opener_returning({"provider": "telnyx", "number": "+14155550100"}))
    assert c.status == WARN


@pytest.mark.parametrize("code,text", [(401, "rejected the key"), (404, "no number")])
def test_vapi_errors_are_explained(code, text):
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "x", {}, None)

    c = check.check_vapi_number(FULL, opener)
    assert c.status == FAIL and text in c.detail


def test_online_check_needs_keys():
    assert check.check_vapi_number({}).status == FAIL
