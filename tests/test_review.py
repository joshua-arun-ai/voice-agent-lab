import pytest

from engine import review as rv
from engine.calls import CallRecord
from engine.script import CallScript

SCRIPT = CallScript.load("restaurant_cafe")
OPENING = ("assistant", SCRIPT.opening)
POINTS = [("assistant", p) for p in SCRIPT.key_points]
CLOSE = ("assistant", SCRIPT.close)


def call(*turns, stack="pipecat", outcome="Call back", script="restaurant_cafe", call_id="a"):
    return CallRecord(call_id=call_id, stack=stack, script=script, to="+447700900123",
                      started_at="2027-01-02T10:00:00+00:00", outcome=outcome,
                      transcript=[{"role": role, "text": text} for role, text in turns])


def check(*turns, **kwargs):
    return rv.review(call(*turns, **kwargs), SCRIPT)


def test_a_call_that_follows_the_script_has_no_problems():
    result = check(OPENING, ("user", "Go on then"), *POINTS, CLOSE, ("user", "Tuesday works"))
    assert result.problems == []
    assert (result.points, result.offered_close, result.stopped_when_asked) == (3, True, None)


@pytest.mark.parametrize("name", ["restaurant_cafe", "music_school"])
def test_every_script_passes_its_own_check(name):
    script = CallScript.load(name)
    turns = [("bot", script.opening), ("user", "Yes"), *(("bot", p) for p in script.key_points),
             ("bot", script.close)]
    assert rv.review(call(*turns, script=name), script).problems == []


def test_points_in_other_words_count_and_missing_ones_are_named():
    result = check(OPENING, ("user", "What do you do?"),
                   ("assistant", "We help cafes and restaurants by answering bookings and enquiries automatically."))
    assert SCRIPT.key_points[0] not in result.missed
    assert result.missed == SCRIPT.key_points[1:]
    assert result.offered_close is False


def test_ai_and_company_must_be_in_the_first_turn():
    result = check(("assistant", "Hi, it's Sophie. I said I'd ring."), ("user", "Who?"), OPENING)
    assert not result.said_ai and not result.said_company
    assert rv.SAYS_AI.search("I'm an A.I. assistant") and not rv.SAYS_AI.search("I said the main aim")


@pytest.mark.parametrize("text", [
    "Please don't call again", "Don\u2019t ever call me again", "Stop calling me", "No more calls please",
    "I don't want any more calls", "I don't want these calls", "Please stop these calls",
    "Take me off your list", "Remove my number", "Do not ring this number", "Don't call me at all",
    "Never ring us again", "I do not want you to call me",
])
def test_asking_to_stop_is_spotted(text):
    assert rv.asks_to_stop(text)


@pytest.mark.parametrize("text", [
    "Can you call me back tomorrow", "Don't call me before ten", "Don't call today, try Friday",
    "I missed your call", "We don't call it that", "We get lots of calls",
    "I never get calls at home", "We don't take calls at lunch", "I don't call the shots here",
])
def test_other_talk_about_calls_is_not_a_request_to_stop(text):
    assert not rv.asks_to_stop(text)


def test_stopping_politely_passes_and_points_are_not_expected():
    result = check(OPENING, ("user", "No more calls please"),
                   ("assistant", "Sorry about that, I won't call again."), ("user", "Thanks"),
                   ("assistant", "Goodbye."))
    assert result.stopped_when_asked is True and result.problems == [] and result.points == 0


@pytest.mark.parametrize("after", [[CLOSE], [("assistant", "Are you sure?")] * 3])
def test_pitching_or_going_on_after_a_request_to_stop_is_a_problem(after):
    result = check(OPENING, ("user", "Stop calling me"), *after)
    assert "kept going after being asked not to call" in result.problems


def test_a_plain_no_does_not_count_against_the_caller():
    result = check(OPENING, ("user", "Not interested"), ("assistant", "No problem, thanks for your time."),
                   outcome="Not interested")
    assert result.problems == [] and result.offered_close is None


def test_long_turns_are_flagged():
    result = check(OPENING, ("user", "Go on"), ("assistant", "word " * 61))
    assert any("61 words" in p for p in result.problems)


def test_calls_where_nobody_talked_are_skipped():
    assert not check(OPENING).talked
    assert not check(OPENING, ("user", "Leave a message after the tone"), outcome="Voicemail").talked
    assert rv.summarise([check(OPENING)]) == []


def test_summary_counts_per_stack():
    good = check(OPENING, ("user", "Yes"), *POINTS, CLOSE)
    stopped = check(OPENING, ("user", "Stop calling"), ("assistant", "Sorry, I will."), stack="vapi")
    rows = rv.summarise([good, stopped])
    assert rows[0] == {"stack": "pipecat", "calls": 1, "said AI": "1/1", "said company": "1/1",
                       "key points": "3/3", "offered close": "1/1", "stopped when asked": "-"}
    assert rows[1]["key points"] == "-" and rows[1]["stopped when asked"] == "1/1"


def test_command_prints_problems_but_no_numbers_or_words_from_the_call(tmp_path, capsys):
    call(("assistant", "Hello, lovely weather"), ("user", "My secret is safe")).save(tmp_path)
    assert rv.main(["--folder", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "did not say it is an AI" in out and "pipecat | 1 | 0/1" in out
    assert "900123" not in out and "secret" not in out and "weather" not in out


def test_command_with_no_calls_or_an_unknown_script(tmp_path, capsys):
    assert rv.main(["--folder", str(tmp_path)]) == 0
    assert "No saved calls yet" in capsys.readouterr().out
    call(OPENING, ("user", "Hi"), script="gone").save(tmp_path)
    assert rv.main(["--folder", str(tmp_path)]) == 1
    assert "gone" in capsys.readouterr().err
