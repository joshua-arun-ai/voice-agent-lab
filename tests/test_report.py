from datetime import date

import pytest

from engine.calls import CallRecord
from engine.report import build, main
from engine.scoring import add_row


def score(stack, value=4, **kw):
    return {"date": "2027-01-02", "stack": stack, "llm": "claude", "script": "restaurant_cafe",
            "tester": "alex", "latency": value, "voice": value, "interruptions": value,
            "on_script": value, "notes": "", **kw}


@pytest.fixture
def sheet(tmp_path):
    def write(rows):
        path = tmp_path / "scores.csv"
        for r in rows:
            add_row(str(path), r)
        return str(path)
    return write


def full_round(vapi=3):
    return [score(s, v) for s, v in (("livekit", 5), ("pipecat", 3), ("vapi", vapi)) for _ in range(5)]


def test_empty_sheet_says_nothing_is_decided(sheet, tmp_path):
    text = build(sheet([]), tmp_path / "calls", today=date(2027, 1, 3))
    assert "Updated 3 January 2027." in text
    assert "Not decided yet" in text
    assert "No calls scored yet" in text
    assert "No timed replies yet" in text


def test_numbers_suggest_but_do_not_decide(sheet, tmp_path):
    text = build(sheet(full_round()), tmp_path / "calls")
    assert "Not decided yet" in text
    assert "livekit scores 5" in text
    assert "15 calls scored out of a target of 20, by 1 tester, on 2027-01-02" in text


def test_choice_is_recorded_with_the_reason(sheet, tmp_path):
    text = build(sheet(full_round()), tmp_path / "calls", choose="livekit", why="Handled\ninterruptions best.")
    assert "**Chosen: LiveKit Agents.** Handled interruptions best." in text
    assert "goes against them" not in text


def test_choice_against_the_numbers_is_pointed_out(sheet, tmp_path):
    text = build(sheet(full_round()), tmp_path / "calls", choose="vapi", why="Nothing to host.")
    assert "The numbers alone point to LiveKit Agents" in text


def test_choice_and_reason_go_together(sheet, tmp_path):
    path = sheet([])
    with pytest.raises(ValueError, match="--why"):
        build(path, tmp_path, choose="vapi", why="  ")
    with pytest.raises(ValueError, match="--choose"):
        build(path, tmp_path, why="It was quick")


def test_private_details_are_left_out(sheet, tmp_path):
    calls = tmp_path / "calls"
    CallRecord(call_id="c1", stack="vapi", script="restaurant_cafe", to="+447700900123",
               started_at="2027-01-02T10:00:00+00:00", reply_seconds=[0.9, 1.4],
               transcript=[{"role": "user", "text": "my secret words"}]).save(calls)
    text = build(sheet([score("vapi", tester="Zebedee", notes="rang the bakery")]), calls)
    assert "| Vapi | 1 | 2 | 1.15 | 1.4 | 1.4 |" in text
    for private in ("Zebedee", "bakery", "7700900123", "secret"):
        assert private not in text


def test_mixed_models_are_flagged(sheet, tmp_path):
    text = build(sheet([score("vapi"), score("pipecat", llm="gemini")]), tmp_path / "calls")
    assert "claude, gemini" in text


def test_saving_does_not_write_over_a_decision_by_accident(sheet, tmp_path, capsys):
    out = tmp_path / "research" / "decision.md"
    base = ["--file", sheet(full_round()), "--folder", str(tmp_path / "calls"), "--out", str(out)]
    assert main([*base, "--choose", "livekit", "--why", "Best voice."]) == 0
    assert main(base) == 1
    assert "--replace" in capsys.readouterr().err
    assert "Best voice." in out.read_text()
    assert main([*base, "--replace"]) == 0
    assert "Not decided yet" in out.read_text()
