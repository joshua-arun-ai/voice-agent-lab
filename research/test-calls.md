# Test calls (issues #3 and #4)

Test calls only go to people who have agreed first, and their numbers go on `CONSENTED_NUMBERS`.

## Scripts

Each script lives in `engine/scripts/` as YAML so every stack runs the same one.

- `restaurant_cafe.yaml`: pitching AI automation to a café or restaurant owner, goal is booking a meeting
- `music_school.yaml`: calling a parent who asked about at-home piano lessons for their child

## Scoring sheet

Score each call 1 to 5. Add a row to `research/scores.csv`.

| Field | What it means |
|-------|---------------|
| latency | 5 = replies feel instant, 1 = awkward pauses |
| voice | 5 = natural British voice, 1 = obviously robotic |
| interruptions | 5 = handles being talked over, 1 = talks over the person |
| on_script | 5 = stays on goal and handles objections, 1 = goes off track |

## Running the 20 calls

1. Print the call order: `python -m engine.testplan --out research/test-plan.csv`. It spreads the calls evenly across Pipecat, LiveKit and Vapi, swaps tester each round, and never runs the same stack twice in a row, so the stack tested last does not look better just because the testers have warmed up. Scripts still marked TODO are left out until they are written.
2. After each call, log it straight away so nothing is lost:

   ```
   python -m engine.scoring add --stack pipecat --llm claude --script restaurant_cafe \
       --tester alex --latency 4 --voice 3 --interruptions 4 --on-script 5 --notes "paused after objection"
   ```

   It refuses scores outside 1 to 5, unknown stacks and scripts that do not exist, so the sheet stays clean. Stacks are `pipecat`, `livekit` and `vapi`.
3. `python -m engine.latency` shows how long people really waited for a reply on each stack, to check the latency scores against. See below.
4. `python -m engine.review` checks each saved call against its script, to back up the on-script scores. See below.
5. `python -m engine.scoring` shows averages per stack and model.
6. `python -m engine.scoring decide` puts each stack's average next to its cost a minute (calling UK mobiles, from `engine/costs.py`) and makes a pick once every stack has at least 5 scored calls:
   - if the best stack leads the next by 0.3 or more overall, it wins;
   - if not, the cheapest of the close ones wins, because the calls could not tell them apart.

   Use `--to landline` for landline prices or `--min-calls` to change the bar. The pick is a suggestion; listen back to the calls before you commit.
7. Write it up. `python -m engine.report` puts the scores, reply times and costs on one page, without testers' names, notes, numbers or transcripts. Once you have listened back and decided, save it:

   ```
   python -m engine.report --choose livekit --why "Your reason here." --out research/decision.md
   ```

   Until you pass `--choose`, the page says "Not decided yet", whatever the numbers suggest.

## Checking calls against the script

`python -m engine.review` reads the transcripts in `calls/` and lists what went wrong on each call, then counts it up per stack. It looks at what the AI caller said:

| Check | Passes when |
|-------|-------------|
| Said AI, said company | Both are in its first turn |
| Key points | It used at least half of the main words in each point. Points left out are listed |
| Offered the close | One turn uses at least half of the main words in the script's close |
| Stopped when asked | After "don't call again" or similar, it takes two turns at most and does not pitch |
| Turn length | No single turn is over 60 words, about 25 seconds of speech |

Key points and the close are not expected once someone says they are not interested or asks not to be called. The check matches words, not meaning, so a point made in a very different way can show as missed. Listen back before you score. Phone numbers and transcripts are never printed.

## Measured reply times

Checked 29 December 2026. A tester's latency score is a feeling, so each call also saves the real wait for every reply. All three stacks time the same thing: from the person going quiet to the AI's voice starting.

| Stack | Where the number comes from | Starts | Stops |
|-------|-----------------------------|--------|-------|
| Pipecat | `UserBotLatencyObserver` | When the person went quiet, with the silence the bot waits to be sure taken into account | The bot starts speaking |
| LiveKit Agents | `e2e_latency` on each reply | When the person finished speaking | The agent begins responding |
| Vapi | `turnLatency` in `artifact.performanceMetrics` | The caller's last voice activity | Vapi starts sending the reply audio |

Things to keep in mind when reading the table:

- None of these include the time sound takes to travel down the phone line, so a real call feels a little slower than the number.
- Pipecat and LiveKit tests run in the browser or through a microphone, and Vapi can run over a real phone line. Compare like with like before choosing on speed alone.
- "Typical" is the middle reply (the median). "Slow (1 in 10)" is the wait that one reply in ten goes beyond, which is what people remember.
- Vapi's own average counts turns it recorded as zero. Those are left out here.
- Calls placed from the Vapi dashboard are not saved to `calls/`. Use `python -m engine.outbound` for the ones you want timed.

Sources: [Vapi, understanding latency](https://docs.vapi.ai/assistants/model-intelligence/understanding-latency), [Vapi changelog, performance metrics](https://docs.vapi.ai/whats-new/2025/8/9), and the docstrings in Pipecat 1.19 (`pipecat/observers/user_bot_latency_observer.py`) and LiveKit Agents 1.9 (`livekit/agents/llm/chat_context.py`).
