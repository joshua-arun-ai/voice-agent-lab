"""LiveKit Agents test bot.

Usage: python -m engine.stacks.livekit_agent console
Console mode talks through your own microphone, so it needs no phone number
and no LiveKit server. Pick another script with CALL_SCRIPT=name.
The transcript, reply times and interruptions are saved to calls/.
"""
from __future__ import annotations

from dotenv import load_dotenv
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, cli
from livekit.plugins import deepgram, elevenlabs, silero

from engine.stacks.common import TestSetup, load_setup, require_env
from engine.stacks.recorder import CallRecorder


def build_llm(setup: TestSetup):
    if setup.llm_provider == "claude":
        from livekit.plugins import anthropic

        return anthropic.LLM(model=setup.llm_model, api_key=setup.llm_api_key)
    if setup.llm_provider == "gemini":
        from livekit.plugins import google

        return google.LLM(model=setup.llm_model, api_key=setup.llm_api_key)
    from livekit.plugins import openai

    return openai.LLM(model=setup.llm_model, api_key=setup.llm_api_key, base_url=setup.llm_base_url)


def build_parts(setup: TestSetup) -> dict:
    return {
        "stt": deepgram.STT(
            model=setup.stt_model,
            language=setup.stt_language,
            api_key=require_env("DEEPGRAM_API_KEY"),
        ),
        "llm": build_llm(setup),
        "tts": elevenlabs.TTS(
            voice_id=setup.voice_id,
            model=setup.tts_model,
            api_key=require_env("ELEVENLABS_API_KEY"),
        ),
    }


def record_session(session, recorder: CallRecorder) -> None:
    """Save each turn as it happens, and close the record when the session ends."""

    @session.on("conversation_item_added")
    def on_item(event) -> None:
        item = event.item
        if getattr(item, "role", None) not in ("user", "assistant"):
            return
        if item.role == "assistant":
            recorder.reply_time(item.metrics.get("e2e_latency"))
        recorder.turn(item.role, item.text_content)

    timer = recorder.overlap_timer

    @session.on("user_state_changed")
    def on_user_state(event) -> None:
        # speech_timestamp is when the speech really started or ended, if LiveKit knows it.
        at = event.speech_timestamp or event.created_at
        if event.new_state == "speaking":
            timer.person_started(at)
        elif event.old_state == "speaking":
            timer.person_stopped(at)

    @session.on("agent_state_changed")
    def on_agent_state(event) -> None:
        if event.new_state == "speaking":
            timer.ai_started(event.created_at)
        elif event.old_state == "speaking":
            timer.ai_stopped(event.created_at)

    @session.on("close")
    def on_close(event) -> None:
        recorder.finish()


server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    setup = load_setup()
    session = AgentSession(vad=silero.VAD.load(), **build_parts(setup))
    record_session(session, CallRecorder("livekit", setup.script.name, to="microphone"))
    await session.start(agent=Agent(instructions=setup.system_prompt), room=ctx.room)
    # Say the opening line word for word, the same as the other stacks.
    await session.say(setup.script.opening)


# Plugins must be imported on the main thread, so load the model ones up front.
if __name__ == "__main__":
    load_dotenv()
    from livekit.plugins import anthropic, google, openai  # noqa: F401

    cli.run_app(server)
