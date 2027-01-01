"""Pipecat test bot. Talk to it in your browser; no phone number needed.

Usage: python -m engine.stacks.pipecat_bot    then open the address it prints.
Pick another script with CALL_SCRIPT=name.
The transcript, reply times and interruptions are saved to calls/.
"""
from __future__ import annotations

import time

from dotenv import load_dotenv
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.workers.runner import WorkerRunner
from pipecat.pipeline.worker import PipelineWorker

from engine.stacks.common import TestSetup, load_setup, require_env
from engine.stacks.recorder import CallRecorder


def build_llm(setup: TestSetup):
    if setup.llm_provider == "claude":
        from pipecat.services.anthropic.llm import AnthropicLLMService as Service
        extra = {}
    elif setup.llm_provider == "gemini":
        from pipecat.services.google.llm import GoogleLLMService as Service
        extra = {}
    else:
        from pipecat.services.openai.llm import OpenAILLMService as Service
        extra = {"base_url": setup.llm_base_url}
    return Service(
        api_key=setup.llm_api_key,
        settings=Service.Settings(model=setup.llm_model, system_instruction=setup.system_prompt),
        **extra,
    )


def record_turns(user, assistant, recorder: CallRecorder) -> None:
    """Save what each side said as the turns finish."""

    @user.event_handler("on_user_turn_message_added")
    async def on_user(aggregator, message):
        recorder.turn("user", message.content)

    @assistant.event_handler("on_assistant_turn_stopped")
    async def on_assistant(aggregator, message):
        recorder.turn("assistant", message.content)


def reply_timer(recorder: CallRecorder) -> UserBotLatencyObserver:
    """Time each reply, from the person going quiet to the bot starting to speak."""
    observer = UserBotLatencyObserver()

    @observer.event_handler("on_latency_measured")
    async def on_latency(observer, seconds):
        recorder.reply_time(seconds)

    return observer


class OverlapObserver(BaseObserver):
    """Tell the recorder when each side starts and stops speaking."""

    def __init__(self, recorder: CallRecorder) -> None:
        super().__init__(observe_every_push=False)
        self._timer = recorder.overlap_timer

    async def on_push_frame(self, data: FramePushed) -> None:
        if data.direction != FrameDirection.DOWNSTREAM:
            return
        frame = data.frame
        # Pipecat waits for a little speech or silence to be sure, so take that wait back off.
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._timer.person_started(frame.timestamp - frame.start_secs)
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._timer.person_stopped(frame.timestamp - frame.stop_secs)
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._timer.ai_started(time.time())
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._timer.ai_stopped(time.time())


def build_pipeline(
    transport: BaseTransport, setup: TestSetup, recorder: CallRecorder | None = None
) -> Pipeline:
    stt = DeepgramSTTService(
        api_key=require_env("DEEPGRAM_API_KEY"),
        settings=DeepgramSTTService.Settings(model=setup.stt_model, language=setup.stt_language),
    )
    tts = ElevenLabsTTSService(
        api_key=require_env("ELEVENLABS_API_KEY"),
        settings=ElevenLabsTTSService.Settings(voice=setup.voice_id, model=setup.tts_model),
    )
    user, assistant = LLMContextAggregatorPair(
        LLMContext(), user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer())
    )
    if recorder:
        record_turns(user, assistant, recorder)
    return Pipeline(
        [transport.input(), stt, user, build_llm(setup), tts, transport.output(), assistant]
    )


async def bot(runner_args) -> None:
    """Entry point found by the Pipecat development runner."""
    from pipecat.runner.utils import create_transport

    setup = load_setup()
    transport = await create_transport(
        runner_args,
        {"webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True)},
    )
    recorder = CallRecorder("pipecat", setup.script.name, to="browser")
    worker = PipelineWorker(
        build_pipeline(transport, setup, recorder), observers=[reply_timer(recorder), OverlapObserver(recorder)]
    )

    @transport.event_handler("on_client_connected")
    async def on_connected(transport, client):
        # Say the opening line word for word, the same as the other stacks.
        await worker.queue_frames([TTSSpeakFrame(setup.script.opening, append_to_context=True)])

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(transport, client):
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)
    try:
        await runner.run()
    finally:
        recorder.finish()


if __name__ == "__main__":
    load_dotenv()
    from pipecat.runner.run import main

    main()
