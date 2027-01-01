# Getting started

## 1. Install

```bash
git clone https://github.com/joshua-arun-ai/voice-agent-lab.git
cd voice-agent-lab
python -m venv .venv && source .venv/bin/activate   # Python 3.11 or newer
pip install -e ".[dev,pipecat]"
pytest
```

Pipecat and LiveKit Agents pin different versions of some packages, so use a second virtual environment for LiveKit: `pip install -e ".[dev,livekit]"`.

## 2. Add your keys

```bash
cp .env.example .env
```

| Setting | For | Notes |
|---------|-----|-------|
| `AI_GATEWAY_API_KEY` or `GOOGLE_API_KEY` | `engine.speak` with accents | Gemini TTS through Vercel AI Gateway, or straight from Google |
| `SPEAK_STYLE` | `engine.speak` | The style used when none is given, from `engine/styles/` |
| `DEEPGRAM_API_KEY` | Speech to text | Free credit on sign-up |
| `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` | The voice | Pick a British voice from the ElevenLabs voice library |
| `LLM_PROVIDER` and `ANTHROPIC_API_KEY` or `GOOGLE_API_KEY` | The brain | `claude`, `gemini` or `open_weight` |
| `OPEN_WEIGHT_BASE_URL` | Self-hosted model | Any OpenAI-compatible endpoint |
| `VAPI_API_KEY` | Vapi stack and outbound calls | Private key from the Vapi dashboard |
| `VAPI_PHONE_NUMBER_ID` | Outbound calls | A number imported into Vapi. Free Vapi numbers cannot call out |
| `CONSENTED_NUMBERS` | Outbound calls | Comma-separated UK numbers that have agreed to be called |
| `CALL_SCRIPT` | All stacks | A script name from `engine/scripts/` |

`.env` is ignored by git. Never commit keys, phone numbers or lead data.

Check what is set and what is missing at any time:

```bash
python -m engine.check            # offline: keys, script, consent list and caller ID, one line each
python -m engine.check --online   # also asks Vapi whether your number can call out (read only)
```

Keys are never printed, only whether they are set. It exits with 0 once everything an outbound call needs is in place, and points out a free Vapi number, which cannot call the UK.

### Pick a voice by ear

```bash
python -m engine.voice_samples          # lists the voices, the lines they read and the cost
python -m engine.voice_samples --make   # records them, using your provider credit
```

Add a few British voices to My Voices in ElevenLabs first. Each voice reads the same lines from the call script. Open `recordings/voices/index.html` to listen, score them in `scores.csv` next to it, then put the winner's ID in `ELEVENLABS_VOICE_ID`. It works with an ElevenLabs key, a Deepgram key or both.

## 3. Speak any text

```bash
python -m engine.speak --styles                                          # what the styles sound like
python -m engine.speak "Hello, how are you getting on?" --dry-run        # the cost, nothing made
python -m engine.speak "Hello, how are you getting on?" --style north_west_england --out hello.wav
python -m engine.listen hello.wav                                        # and back to text
```

This part needs no phone number and no call script, only one speech key. The first provider with a key is used, in this order: `AI_GATEWAY_API_KEY`, `GOOGLE_API_KEY`, `ELEVENLABS_API_KEY`, `DEEPGRAM_API_KEY`. Pick one yourself with `--provider`.

Accents come from the style, a YAML file in `engine/styles/` that describes the voice in plain words. Only the two Gemini routes follow that description. To add a voice, copy a style, change the description and listen to the result. Naming real towns and spelling out how a few words should sound holds an accent better than naming the accent alone, and directions written in the language being spoken work best for anything that is not English.

Long text is read a piece at a time and saved as one file. Gemini returns a WAV, ElevenLabs and Deepgram an MP3, and the file ending is set to match.

## 4. Talk to a bot

| Stack | Command |
|-------|---------|
| Pipecat | `python -m engine.stacks.pipecat_bot`, then open http://localhost:7860 |
| LiveKit Agents | `python -m engine.stacks.livekit_agent console` (needs a microphone; on Linux install PortAudio) |
| Vapi | `python -m engine.stacks.vapi_hosted --create`, then talk to it in the Vapi dashboard |

Pipecat and LiveKit Agents save each conversation to `calls/` as you talk: the transcript, an outcome guess and how long you waited for each reply. The folder is ignored by git.

Browser and microphone tests leave out phone line delay, so re-check latency on a real call.

## 5. Place one outbound call

```bash
python -m engine.outbound --to 07700900123           # dry run: checks and prints the request
python -m engine.outbound --to 07700900123 --dial    # places the call
```

The call is blocked unless the number is a UK number on `CONSENTED_NUMBERS` and it is between 8am and 9pm UK time. When the call ends, the transcript, recording link, cost and an outcome guess are saved to `calls/` (ignored by git). Outcomes are one of: No answer, Voicemail, Not interested, Call back, Appointment booked.

## 6. Score a round of test calls

```bash
python -m engine.testplan --testers alex,sam --out research/test-plan.csv
python -m engine.scoring add --stack pipecat --llm claude --script restaurant_cafe \
    --tester alex --latency 4 --voice 3 --interruptions 4 --on-script 5 --notes "paused after objection"
python -m engine.latency            # measured reply times per stack, from calls/
python -m engine.interruptions      # did the AI stop when talked over, from calls/
python -m engine.review             # did each call follow the script, from calls/
python -m engine.scoring            # averages per stack and model
python -m engine.scoring decide     # suggests a stack once each has 5 scored calls
python -m engine.report             # all of it on one page, ready to save
```

The score sheet is explained in [research/test-calls.md](../research/test-calls.md). To choose between stacks, voices and phone lines, see [CHOOSING_A_SETUP.md](CHOOSING_A_SETUP.md).
