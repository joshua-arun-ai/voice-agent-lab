import asyncio
import json
import time

import pytest

from engine import latency
from engine.calls import CallRecord
from engine.outbound import record_from_vapi
from engine.stacks.recorder import CallRecorder


def record(stack, times, call_id="a"):
    return CallRecord(call_id=call_id, stack=stack, script="restaurant_cafe", to="browser",
                      started_at="2027-01-02T10:00:00+00:00", reply_seconds=times)


def saved(folder):
    return [CallRecord.load(p) for p in folder.glob("*.json")]


def test_vapi_times_are_turned_into_seconds_and_unmeasured_turns_skipped():
    call = {"artifact": {"performanceMetrics": {"turnLatencies": [
        {"turnLatency": 1292}, {"turnLatency": 0}, {"modelLatency": 400}, {"turnLatency": 850.4},
    ]}}}
    assert latency.vapi_reply_seconds(call) == [1.292, 0.85]
    assert latency.vapi_reply_seconds({}) == []
    assert latency.vapi_reply_seconds({"artifact": {"performanceMetrics": None}}) == []


def test_outbound_record_keeps_vapi_reply_times():
    call = {"id": "c1", "status": "ended", "createdAt": "2027-01-02T10:00:00Z",
            "artifact": {"performanceMetrics": {"turnLatencies": [{"turnLatency": 900}]}}}
    assert record_from_vapi(call, "restaurant_cafe", "+447700900123").reply_seconds == [0.9]


def test_summary_is_per_stack_and_quickest_first():
    rows = latency.summarise([
        record("vapi", [1.0, 1.2]), record("vapi", [3.0]),
        record("pipecat", [0.8, 0.9]), record("livekit", []),
    ])
    assert [r["stack"] for r in rows] == ["pipecat", "vapi"]
    assert rows[1] == {"stack": "vapi", "calls": 2, "replies": 3, "typical": 1.2,
                       "slow (1 in 10)": 3.0, "slowest": 3.0}


def test_percentile_uses_a_real_reply_time():
    times = [float(n) for n in range(1, 11)]
    assert latency.percentile(times, 90) == 9.0
    assert latency.percentile([0.7], 90) == 0.7


def test_records_saved_before_reply_times_still_load(tmp_path):
    path = record("vapi", [1.0]).save(tmp_path)
    data = json.loads(path.read_text())
    del data["reply_seconds"]
    path.write_text(json.dumps(data))
    assert CallRecord.load(path).reply_seconds == []


def test_command_prints_a_table_or_says_there_is_nothing_yet(tmp_path, capsys):
    assert latency.main(["--folder", str(tmp_path)]) == 0
    assert "No timed replies yet" in capsys.readouterr().out
    record("pipecat", [0.8]).save(tmp_path)
    assert latency.main(["--folder", str(tmp_path)]) == 0
    assert "pipecat | 1 | 1 | 0.8" in capsys.readouterr().out


def test_command_names_a_file_that_is_not_a_call_record(tmp_path, capsys):
    (tmp_path / "other.json").write_text('{"hello": 1}')
    assert latency.main(["--folder", str(tmp_path)]) == 1
    assert "other.json" in capsys.readouterr().err


def test_recorder_saves_after_every_turn_and_closes_the_record(tmp_path):
    recorder = CallRecorder("pipecat", "restaurant_cafe", to="browser", folder=tmp_path)
    recorder.turn("assistant", "Hi, this is Sophie.")
    recorder.turn("user", "   ")
    recorder.reply_time(None)
    (part_way,) = saved(tmp_path)
    assert part_way.status == "in-progress" and len(part_way.transcript) == 1

    recorder.turn("user", "Not interested, thanks.")
    recorder.reply_time(0.81234)
    recorder.turn("assistant", "No problem, goodbye.")
    recorder.finish()
    (done,) = saved(tmp_path)
    assert done.status == "ended" and done.ended_at
    assert done.outcome == "Not interested"
    assert done.reply_seconds == [0.812]


def test_recorder_leaves_no_file_when_nobody_spoke(tmp_path):
    assert CallRecorder("livekit", "restaurant_cafe", to="microphone", folder=tmp_path).finish() is None
    assert not list(tmp_path.iterdir())


# These run the real frameworks with no keys and no network, and skip if not installed.
def test_pipecat_turns_and_reply_times_reach_the_record(tmp_path):
    pytest.importorskip("pipecat")
    from pipecat.frames import frames as f
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineWorker
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.workers.runner import WorkerRunner

    from engine.stacks.pipecat_bot import record_turns, reply_timer

    class Brain(FrameProcessor):
        """Stands in for the model and the voice: one fixed reply, then hangs up."""

        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if not isinstance(frame, f.LLMContextFrame):
                await self.push_frame(frame, direction)
                return
            await self.push_frame(f.LLMFullResponseStartFrame())
            await self.push_frame(f.BotStartedSpeakingFrame())
            await self.push_frame(f.LLMTextFrame("Lovely, goodbye."))
            await self.push_frame(f.LLMFullResponseEndFrame())
            await self.push_frame(f.BotStoppedSpeakingFrame())
            await self.push_frame(f.EndWorkerFrame(), direction=type(direction).UPSTREAM)

    async def call():
        recorder = CallRecorder("pipecat", "restaurant_cafe", to="browser", folder=tmp_path)
        user, assistant = LLMContextAggregatorPair(LLMContext())
        record_turns(user, assistant, recorder)
        worker = PipelineWorker(Pipeline([user, Brain(), assistant]), observers=[reply_timer(recorder)])
        await worker.queue_frames([
            f.VADUserStartedSpeakingFrame(),
            f.VADUserStoppedSpeakingFrame(timestamp=time.time(), stop_secs=0.2),
            f.TranscriptionFrame("Tuesday works", "caller", "2027-01-02T10:00:00Z", finalized=True),
        ])
        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        await asyncio.wait_for(runner.run(), 20)
        recorder.finish()

    asyncio.run(call())
    (done,) = saved(tmp_path)
    assert done.transcript == [{"role": "user", "text": "Tuesday works"},
                               {"role": "assistant", "text": "Lovely, goodbye."}]
    assert len(done.reply_seconds) == 1 and done.reply_seconds[0] >= 0.2


def test_livekit_turns_and_reply_times_reach_the_record(tmp_path):
    pytest.importorskip("livekit.agents")
    from livekit.agents import Agent, AgentSession, ConversationItemAddedEvent
    from livekit.agents.llm import ChatMessage

    from engine.stacks.livekit_agent import record_session

    async def call():
        session = AgentSession()
        record_session(session, CallRecorder("livekit", "restaurant_cafe", to="microphone", folder=tmp_path))
        await session.start(agent=Agent(instructions="Say hello."))
        for item in (
            ChatMessage(role="user", content=["Not interested"]),
            ChatMessage(role="assistant", content=["No problem, goodbye."], metrics={"e2e_latency": 0.95}),
        ):
            session.emit("conversation_item_added", ConversationItemAddedEvent(item=item))
        await session.aclose()

    asyncio.run(call())
    (done,) = saved(tmp_path)
    assert [t["text"] for t in done.transcript] == ["Not interested", "No problem, goodbye."]
    assert done.reply_seconds == [0.95]
    assert done.status == "ended" and done.outcome == "Not interested"
