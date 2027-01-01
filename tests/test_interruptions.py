import asyncio
import json

import pytest

from engine import interruptions
from engine.calls import CallRecord
from engine.interruptions import OverlapTimer, summarise, vapi_overlaps
from engine.outbound import record_from_vapi
from engine.report import build
from engine.stacks.recorder import CallRecorder


def timed(*moments):
    timer = OverlapTimer()
    for name, at in moments:
        getattr(timer, name)(at)
    return timer.finish()


def record(stack, overlaps, call_id="a"):
    return CallRecord(call_id=call_id, stack=stack, script="restaurant_cafe", to="browser",
                      started_at="2027-01-02T10:00:00+00:00", overlaps=overlaps)


def over_ai(seconds, stopped=True):
    return {"by": "person", "stopped": stopped, "seconds": seconds}


def test_ai_stops_when_talked_over():
    assert timed(("ai_started", 10), ("person_started", 12), ("ai_stopped", 12.6),
                 ("person_stopped", 15)) == [over_ai(0.6)]


def test_short_stop_still_counts_if_the_ai_goes_quiet_just_after():
    assert timed(("ai_started", 10), ("person_started", 12), ("person_stopped", 12.4),
                 ("ai_stopped", 12.9)) == [over_ai(0.9)]


def test_ai_that_carries_on_is_not_a_stop():
    assert timed(("ai_started", 10), ("person_started", 12), ("person_stopped", 13),
                 ("ai_stopped", 16)) == [over_ai(1, stopped=False)]


def test_two_tries_to_get_a_word_in_are_two_overlaps():
    assert timed(("ai_started", 10), ("person_started", 12), ("person_stopped", 12.5),
                 ("person_started", 13), ("ai_stopped", 13.5)) == [over_ai(0.5, stopped=False), over_ai(0.5)]


def test_ai_cutting_in_is_kept_apart():
    cut_in = [{"by": "ai", "stopped": True, "seconds": 0.5}]
    assert timed(("person_started", 1), ("ai_started", 2), ("ai_stopped", 2.5)) == cut_in
    # The person spoke first, but it was only noticed once the AI had started.
    assert timed(("ai_started", 2), ("person_started", 1.9), ("ai_stopped", 2.5)) == cut_in


def test_taking_turns_and_hanging_up_record_nothing():
    assert timed(("ai_started", 1), ("ai_stopped", 2), ("person_started", 3), ("person_stopped", 4),
                 ("ai_started", 5)) == []
    assert timed(("ai_started", 1), ("person_started", 2)) == []


def message(role, start, end):
    return {"role": role, "message": "Hello", "time": start * 1000, "endTime": end * 1000}


def test_vapi_messages_become_overlaps():
    call = {"id": "c1", "status": "ended", "createdAt": "2027-01-02T10:00:00Z", "artifact": {"messages": [
        {"role": "system", "message": "Be nice", "time": 1000, "endTime": 90000},
        # One stretch of speech sent as two messages, then the person talks over it.
        message("bot", 100, 103), message("bot", 103.2, 106), message("user", 104, 108),
        message("bot", 109, 111), message("user", 111, 112),
        {"role": "user", "message": "No times on this one"},
    ]}}
    assert vapi_overlaps(call) == [over_ai(2)]
    assert record_from_vapi(call, "restaurant_cafe", "+447700900123").overlaps == [over_ai(2)]
    assert vapi_overlaps({}) == [] and vapi_overlaps({"artifact": None}) == []


def test_summary_is_per_stack_and_quickest_to_stop_first():
    rows = summarise([
        record("vapi", [over_ai(1.0), over_ai(2.0), over_ai(3.0, stopped=False)]),
        record("pipecat", [over_ai(0.4), {"by": "ai", "stopped": True, "seconds": 0.3}]),
        record("livekit", []),
    ])
    assert [r["stack"] for r in rows] == ["pipecat", "vapi"]
    assert rows[0]["AI cut in"] == 1 and rows[0]["talked over"] == 1
    assert rows[1] == {"stack": "vapi", "calls": 1, "talked over": 3, "stopped": 2,
                       "typical stop": 1.5, "slow stop (1 in 10)": 2.0, "AI cut in": 0}


def test_stack_that_never_stopped_goes_last():
    rows = summarise([record("vapi", [over_ai(3, stopped=False)]), record("pipecat", [over_ai(2)])])
    assert [r["stack"] for r in rows] == ["pipecat", "vapi"]
    assert rows[1]["typical stop"] is None


def test_command_and_report(tmp_path, capsys):
    assert interruptions.main(["--folder", str(tmp_path)]) == 0
    assert "Nobody has talked over" in capsys.readouterr().out
    scores = str(tmp_path / "scores.csv")
    assert "No interruptions recorded yet" in build(scores, tmp_path)

    record("pipecat", [over_ai(0.4)]).save(tmp_path)
    record("vapi", [over_ai(2, stopped=False)]).save(tmp_path)
    assert interruptions.main(["--folder", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "pipecat | 1 | 1 | 1 | 0.4 | 0.4 | 0" in out
    assert "vapi | 1 | 1 | 0 | - | - | 0" in out
    assert "| Pipecat | 1 | 1 | 1 | 0.4 | 0.4 | 0 |" in build(scores, tmp_path)

    (tmp_path / "other.json").write_text('{"hello": 1}')
    assert interruptions.main(["--folder", str(tmp_path)]) == 1
    assert "other.json" in capsys.readouterr().err


def test_recorder_saves_overlaps_and_older_records_still_load(tmp_path):
    recorder = CallRecorder("pipecat", "restaurant_cafe", to="browser", folder=tmp_path)
    recorder.overlap_timer.ai_started(1)
    recorder.overlap_timer.person_started(2)
    recorder.overlap_timer.ai_stopped(2.3)
    recorder.overlap_timer.person_stopped(3)
    recorder.turn("user", "Hang on")
    (path,) = tmp_path.glob("*.json")
    assert CallRecord.load(path).overlaps == [over_ai(0.3)]  # saved part way through
    recorder.overlap_timer.ai_started(5)
    recorder.overlap_timer.person_started(6)
    recorder.overlap_timer.person_stopped(6.5)
    recorder.finish()
    assert CallRecord.load(path).overlaps == [over_ai(0.3), over_ai(0.5, stopped=False)]

    data = json.loads(path.read_text())
    del data["overlaps"]
    path.write_text(json.dumps(data))
    assert CallRecord.load(path).overlaps == []


# These run the real frameworks with no keys and no network, and skip if not installed.
def test_pipecat_stops_speaking_when_talked_over(tmp_path):
    pytest.importorskip("pipecat")
    from pipecat.frames import frames as f
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineWorker
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.transports.base_output import BaseOutputTransport
    from pipecat.transports.base_transport import TransportParams
    from pipecat.workers.runner import WorkerRunner

    from engine.stacks.pipecat_bot import OverlapObserver

    class Speaker(BaseOutputTransport):
        """Plays sound at normal speed to nobody."""

        async def start(self, frame):
            await super().start(frame)
            await self.set_transport_ready(frame)

        async def write_frame(self, frame):
            if isinstance(frame, f.OutputAudioRawFrame):
                await asyncio.sleep(len(frame.audio) / 2 / frame.sample_rate)
            return True

    async def call():
        recorder = CallRecorder("pipecat", "restaurant_cafe", to="browser", folder=tmp_path)
        user, assistant = LLMContextAggregatorPair(LLMContext())
        speaker = Speaker(TransportParams(audio_out_enabled=True, audio_out_sample_rate=16000))
        worker = PipelineWorker(Pipeline([user, speaker, assistant]), observers=[OverlapObserver(recorder)])

        async def talk():
            four_seconds = b"\x01\x00" * 16000 * 4
            await worker.queue_frames([f.TTSStartedFrame(), f.TTSAudioRawFrame(four_seconds, 16000, 1)])
            await asyncio.sleep(1)
            await worker.queue_frames([f.VADUserStartedSpeakingFrame(start_secs=0.2)])
            await asyncio.sleep(0.5)
            await worker.queue_frames([f.VADUserStoppedSpeakingFrame(stop_secs=0.2), f.EndFrame()])

        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        await asyncio.wait_for(asyncio.gather(runner.run(), talk()), 20)
        return recorder.overlap_timer.finish()

    (overlap,) = asyncio.run(call())
    assert overlap["by"] == "person" and overlap["stopped"]
    assert 0.2 <= overlap["seconds"] < 1


def test_livekit_speaking_changes_reach_the_record(tmp_path):
    pytest.importorskip("livekit.agents")
    from livekit.agents import Agent, AgentSession, AgentStateChangedEvent, UserStateChangedEvent

    from engine.stacks.livekit_agent import record_session

    async def call():
        session = AgentSession()
        recorder = CallRecorder("livekit", "restaurant_cafe", to="microphone", folder=tmp_path)
        record_session(session, recorder)
        await session.start(agent=Agent(instructions="Say hello."))
        recorder.turn("assistant", "Hi, this is Sophie.")

        def ai(old, new, at):
            session.emit("agent_state_changed", AgentStateChangedEvent(old_state=old, new_state=new, created_at=at))

        def person(old, new, at):
            # LiveKit notices 0.1 seconds late but says when it really happened.
            session.emit("user_state_changed", UserStateChangedEvent(
                old_state=old, new_state=new, speech_timestamp=at, created_at=at + 0.1))

        ai("thinking", "speaking", 10)
        person("listening", "speaking", 12)
        ai("speaking", "listening", 12.7)
        person("speaking", "listening", 14)
        ai("listening", "thinking", 14.1)
        await session.aclose()

    asyncio.run(call())
    (path,) = tmp_path.glob("*.json")
    assert CallRecord.load(path).overlaps == [over_ai(0.7)]
