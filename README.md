# Voice Agent Lab

**An open-source Python toolkit for AI voice: text to speech in any accent, speech to text, live voice agents and phone calls, with natural British voices.**

[![Tests](https://github.com/joshua-arun-ai/voice-agent-lab/actions/workflows/tests.yml/badge.svg)](https://github.com/joshua-arun-ai/voice-agent-lab/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Voice Agent Lab has three parts that share the same voices, keys and settings:

| Part | What it does | Start here |
|------|--------------|------------|
| **Speak and listen** | Turns any text into speech in the accent you describe, and writes down what is said in a recording | `python -m engine.speak "Hello"` |
| **Talk live** | A voice agent you can talk to in the browser or the terminal, on Pipecat, LiveKit Agents or Vapi | `python -m engine.stacks.pipecat_bot` |
| **Phone calls** | One call script on three stacks, scored and costed, plus a one-command outbound call with a saved transcript | `python -m engine.outbound --to <number>` |

Use one part by itself or all three. Safety checks are built into the calling side from the start: consent lists, UK calling hours and dry runs by default.

---

## Features

- **Any text, any accent.** `engine.speak` reads text aloud in a style you write in plain English: a northern English voice, Spanish from Spain, English with a Spanish accent, or your own. One line from Python or the terminal.
- **Speech to text.** `engine.listen` writes down a recording in British English, Spanish or a mix.
- **One script, three stacks.** The same script, voice, speech model and LLM run on [Pipecat](https://github.com/pipecat-ai/pipecat), [LiveKit Agents](https://github.com/livekit/agents) and [Vapi](https://vapi.ai), so comparisons are like for like.
- **British by default.** UK English speech recognition (Deepgram Nova-3 `en-GB`), a shortlist of British voices and UK number handling.
- **Swap the brain.** Claude, Gemini or any OpenAI-compatible open-weight model, chosen with one setting.
- **Cost per minute calculator.** Telephony, speech, voice and LLM costs per stack, to UK mobiles or landlines.
- **Test-call scoring.** A fair call order across stacks, a validated score sheet, and a pick that weighs quality against cost.
- **One-command outbound call.** Dials through Vapi, waits for the call to end, and saves the transcript, recording link, cost and an outcome guess.
- **Safe by design.** Calls only numbers on your consent list, only between 8am and 9pm UK time, and never dials unless you pass `--dial`.

## Quick start

```bash
git clone https://github.com/joshua-arun-ai/voice-agent-lab.git
cd voice-agent-lab
python -m venv .venv && source .venv/bin/activate   # Python 3.11+
pip install -e ".[dev,pipecat]"
pytest
cp .env.example .env                                # add your own keys
```

Say something out loud (needs one speech key in `.env`, see [Speak any text](#speak-any-text)):

```bash
python -m engine.speak "Hello, how are you getting on?" --style north_west_england
```

Talk to the Pipecat bot in your browser:

```bash
python -m engine.stacks.pipecat_bot                 # then open http://localhost:7860
```

Full setup, keys and every command: **[docs/GETTING_STARTED.md](docs/GETTING_STARTED.md)**.

## Speak any text

```bash
python -m engine.speak "Hello, how are you getting on?"                       # saves speech.wav
python -m engine.speak "Hola, ¿qué tal?" --style spanish_spain --out hola.wav
python -m engine.speak --file notes.txt --style north_west_england            # long text is fine
python -m engine.speak --styles                                               # lists the styles
python -m engine.listen recording.m4a                                         # speech back to text
```

Or call it from any Python project:

```python
from engine.speak import speak
from engine.listen import listen

audio = speak("Your table is booked for seven.", style="british_clear", out="booking.wav")
text = listen("voicemail.m4a")
```

A style is a small YAML file in [`engine/styles/`](engine/styles): a voice plus a description of how it should sound. Copy one and change the words to make your own.

```yaml
description: Warm northern English voice from Cheshire and Lancashire.
voice: Vindemiatrix
language: en
instructions: >-
  Accent: broad but friendly Lancashire and Cheshire, north west England...
```

| Style | Sounds like |
|-------|-------------|
| `british_clear` | Clear, friendly British English |
| `north_west_england` | Warm northern English, Cheshire and Lancashire |
| `spanish_spain` | Native Spanish from Spain, clear enough for a learner |
| `spanish_accent_english` | English with a gentle Spanish accent |

Styles are followed by Gemini TTS, either through Vercel AI Gateway (`AI_GATEWAY_API_KEY`) or straight from Google (`GOOGLE_API_KEY`). It costs about $0.03 per 1,000 characters, roughly $0.027 for a minute of speech at 2027 list prices. With only an ElevenLabs or Deepgram key, `engine.speak` still works and uses the voice you picked there.

## Commands

**Speak and listen**

| Command | What it does |
|---------|--------------|
| `python -m engine.speak "text"` | Reads any text aloud and saves the audio. Add `--style`, `--file`, `--out` or `--dry-run` |
| `python -m engine.listen <recording>` | Writes down what is said in a recording |
| `python -m engine.voices` | Voice and speech model shortlist with costs |
| `python -m engine.voice_samples` | Lists British voices to compare. Add `--make` to record them all reading the same lines |

**Talk live**

| Command | What it does |
|---------|--------------|
| `python -m engine.stacks.pipecat_bot` | Pipecat bot you can talk to in the browser |
| `python -m engine.stacks.livekit_agent console` | LiveKit Agents bot in the terminal (needs a microphone) |
| `python -m engine.stacks.vapi_hosted --create` | Creates the same assistant on Vapi |

**Phone calls**

| Command | What it does |
|---------|--------------|
| `python -m engine.check` | Shows what is set up and what is missing. Add `--online` to check your Vapi number |
| `python -m engine.outbound --to <number>` | Checks and prints an outbound call. Add `--dial` to place it |
| `python -m engine.costs` | Cost per minute for each stack |
| `python -m engine.testplan` | A fair order for a round of test calls |
| `python -m engine.latency` | How long callers wait for a reply on each stack, from saved test calls |
| `python -m engine.interruptions` | Whether the AI stops when talked over, how quickly, and how often it cuts in |
| `python -m engine.review` | Checks saved calls against the script: said it is an AI, key points, close, stopped when asked |
| `python -m engine.scoring add ...` | Log a scored test call |
| `python -m engine.scoring decide` | Suggest a stack from scores and cost |
| `python -m engine.report` | Scores, reply times, interruptions and cost on one page. Add `--out` to save it |

## Writing a call script

Scripts live in [`engine/scripts/`](engine/scripts) and every stack reads the same file:

```yaml
caller_name: Sophie
company: Brightside Bookings
goal: Book a 15 minute chat with the owner.
opening: Hi, this is Sophie, an AI assistant calling from Brightside Bookings. Have I caught you at an OK time?
key_points:
  - Answers enquiries and bookings automatically
objections:
  "We're too busy": Completely understand. Could I book 15 minutes at a quieter time this week?
close: Would Tuesday or Wednesday afternoon suit?
```

The caller always says it is an AI assistant, and stops calling anyone who asks it to.

## Cost at a glance

Calling UK mobiles with the same voice and model on every stack (list prices, December 2026):

| Stack | Cost a minute |
|-------|---------------|
| LiveKit Agents, self-hosted | about $0.061 |
| Pipecat, self-hosted | about $0.065 |
| LiveKit Cloud or Pipecat Cloud | about $0.075 |
| Vapi | about $0.115 |

Breakdown, assumptions and sources: [research/costs.md](research/costs.md).

## Calling rules (UK)

Read this before calling anyone. This is not legal advice.

- Automated or AI-voiced marketing calls need the person's **prior consent** under PECR. Test on yourself and on people who have said yes.
- Live marketing calls must be screened against the **TPS and CTPS** registers unless the person has consented.
- Every call must show a **valid caller ID**, and Ofcom limits abandoned and silent calls.

Sources: [ICO guide to telephone marketing](https://ico.org.uk/for-organisations/direct-marketing-and-privacy-and-electronic-communications/guide-to-pecr/electronic-and-telephone-marketing/telephone-marketing/), [Ofcom on abandoned and silent calls](https://www.ofcom.org.uk/phones-and-broadband/unwanted-calls-and-messages/silent-calls).

## Project layout

```
engine/            the toolkit
  speak.py         any text to speech, in a style you describe
  listen.py        a recording back to text
  styles/          speaking styles: a voice plus how it should sound (YAML)
  scripts/         call scripts (YAML)
  stacks/          Pipecat, LiveKit Agents and Vapi setups
  calls.py         call records, UK numbers, outcomes
  outbound.py      one-command outbound call
  costs.py         cost per minute
  voices.py        voice and speech model shortlist
  voice_samples.py British voices reading the same lines, to pick by ear
  latency.py       reply times on each stack, from saved calls
  interruptions.py whether the AI stops when talked over, from saved calls
  review.py        saved calls checked against their script
  scoring.py       test-call score sheet and stack pick
  report.py        write-up of the results and the decision
  testplan.py      test-call order
research/          stack, voice and cost research with sources
docs/              getting started, choosing a setup, roadmap
tests/             pytest suite
```

## Roadmap

0. **Speak and listen**: any text to speech in a described accent, and recordings back to text. *Done*
1. **Test AI on calls**: three stacks scored on 20 test calls. *In progress*
2. **First working caller**: a UK number places a real call and saves the transcript. *Code ready, waiting on a number*
3. **Campaign MVP**: load a lead list and script, run a batch, log outcomes to a CRM
4. **Compliant and scaled**: TPS and CTPS screening, caller ID, several numbers in parallel

Details in [docs/ROADMAP.md](docs/ROADMAP.md).

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Authors

Built by **Joshua Boladuro** ([@joshuaboladuro](https://github.com/joshuaboladuro)) and **Arun McGoay** ([@Arun-FEDEV](https://github.com/Arun-FEDEV)).

## License

[MIT](LICENSE)
