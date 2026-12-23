# Flightdeck in plain words

This guide is for you if you have never heard of agents, tools or MCP. It needs no background. Words that may be new are explained where they appear and again in the [glossary](#7-glossary).

One thing to know first: **the measured results in this guide come from a simulated model.** That is a small program that plays the part of a language model in the same way every time. The numbers show how Flightdeck behaves. They are not a measurement of any real language model.

You can follow along on [the live site](https://shash-cy.github.io/flightdeck/). It opens on the story below.

## 1. The problem in one story

A shop has an assistant. It is a program that uses a language model to decide what to do, and it can press a few buttons: look up an order, issue a refund, send an email. A program like that is called an **agent**. The buttons are called **tools**.

A customer, Judy, asks for a refund of $18.40.

1. The assistant looks up her order.
2. It presses "issue refund".
3. The payment system makes the refund. Then the line goes dead. The answer never arrives.
4. The assistant sees only this: "timed out". It does not know whether the refund happened.
5. It does the sensible thing and tries again.

Did Judy get one refund or two?

It depends on a small detail. A careful assistant puts the same ticket number on both tries. The payment system sees the number, says "I have done this one already", and pays once. That number is called an **idempotency key**. If the assistant forgets it, the payment system sees two separate requests and pays twice.

Now suppose a developer changes the assistant, and the change drops the ticket number by accident. On a normal day nothing looks wrong: the line does not go dead, there is no second try, and every test passes. The mistake shows only on a bad day, with a real customer's money.

Flightdeck exists to make that bad day happen on purpose, before the change ships.

## 2. A flight simulator with a black box

Pilots do not learn engine failures in the air with passengers on board. They practise in a simulator. And every real flight carries a recorder, so that people can go back and see what happened.

Flightdeck does both for agents:

- It **records** a run of the agent: everything the agent asked and every answer it got.
- It **replays** that recording exactly, as often as you like, without calling the model or the tools again.
- It **practises failures** on purpose: lost answers, busy servers, garbled replies.
- It gives a **go or no-go** before a change ships: pass, regression, or "cannot tell yet".

Flightdeck sits in the middle. The agent talks to Flightdeck, and Flightdeck talks to the model and the tools. The agent's code does not have to change.

```
             asks                      asks
   agent  ---------->  Flightdeck  ---------->  language model
          <----------  (records,   ---------->  tools (refunds, search, calendar)
            answers     replays,
                        breaks things on purpose)
```

## 3. The three ideas

### Record and replay

*Picture a phone call written down word for word. Later, someone reads the other side's lines back to you. If you say exactly the same things, the call goes exactly the same way. The moment you say something different, the reader stops and says: "That is not in my script."*

That is what a replay does. Flightdeck never guesses an answer that is close enough. If the agent asks something new, even with one extra space, the replay stops at that step and shows the difference. This matters because a guess could hide the very mistake you are looking for.

The test project has 744 recorded runs. An unchanged agent repeated all 744 exactly, and no request reached a model or a tool ([results/replay-fidelity.json](../results/replay-fidelity.json), simulated model).

### Failure drills

*Picture the instructor's desk behind the pilot's seat, with a row of switches: "engine off", "radio dead", "wrong reading". The instructor flips one and watches what the pilot does.*

Flightdeck has the same kind of switches. A switch is called a **fault**. "Do the refund, but lose the answer" is one of them. Others make a server say "too busy, come back later", cut a list in half, or rename a field.

The faults look random but are not. They come from a fixed plan and a starting number, so the old version and the new version of the agent meet the same trouble at the same moments. Otherwise you could not tell a worse agent from a less lucky one.

### The gate, and why "it passed once" is not enough

*Picture a pilot who lands well nine times out of ten. One good landing tells you little. You want to know the chance that all of the next eight go well. For nine in ten, that chance is only about 43 in 100, because 0.9 multiplied by itself eight times is 0.43.*

That second number is called **pass^k** ("pass to the power k"): the chance that k tries in a row all work. It falls much faster than people expect. For the test agent it looks like this ([site/data/reliability.json](../site/data/reliability.json), simulated model):

| | One try works | Eight tries in a row all work |
|---|---|---|
| No faults | 0.85 | 0.33 |
| About 3 in 10 calls hit by a fault | 0.78 | 0.04 |

The **gate** uses the same thinking to judge a change. It has recorded runs of the old version. It runs the new version on the same tasks with the same faults, compares them pair by pair, and counts how often the new one fails where the old one worked. After each pair it asks whether it has seen enough. It stops early when the answer is clear. It says "cannot tell" when its budget runs out, and never turns that into a pass. A second refund that the old version did not make is a no-go at once.

To check the gate itself, the agent was made worse on purpose in 15 ways, one at a time, and changed harmlessly in 5. The gate was run in three ways ([results/mutants.json](../results/mutants.json), simulated model):

| Way of running the gate | Mistakes caught | Harmless changes blamed | Runs of the new agent |
|---|---|---|---|
| Fixed: run everything planned | 11 of 15 | 0 of 5 | 5051 |
| Sequential: stop when it is clear | 10 of 15 | 0 of 5 | 885 |
| Sequential, and replay first to skip what did not change | 10 of 15 | 0 of 5 | 378 |

So it does not catch everything. Every miss has a written reason in [MUTANTS.md](MUTANTS.md).

## 4. Try it

You need a terminal and three free programs: [uv](https://docs.astral.sh/uv/), Python 3.13 (`uv python install 3.13` gets it) and Node 20 or newer. You also need `git` and `make`, which most Linux and macOS systems have. The commands were tried on Linux (WSL2 on a Windows machine). You need no account and no key, and it costs nothing.

Type these six commands, one after the other:

```
git clone https://github.com/shAsh-cy/flightdeck && cd flightdeck
make setup
uv run flightdeck replay --corpus sim --all --json
uv run flightdeck gate --baseline loop --candidate loop --json
make ui-build
uv run flightdeck ui
```

The times below were measured with a shell timer on 2026-12-23, on a machine with 6 logical processors that was also doing other work. Yours will differ. Long output is cut with `...`.

**1. `git clone`** copies the project to your machine. The time depends on your connection.

**2. `make setup`** installs the packages the project needs. It took 6 seconds here because the packages had been downloaded before. The first time it has to download them, so it takes longer.

```
Installed 86 packages in 236ms
...
added 240 packages in 5s
```

**3. `flightdeck replay`** plays all 744 recordings back against the agent. It took 23 seconds on Linux. On Windows, steps 3 and 4 took about 3 minutes together.

```
{"command": "flightdeck replay --corpus sim --all", "matched": 744, "mismatches": [], "model_tokens": 0, "replayed": 744, "simulated": true, "tool_side_effects": 0}
```

Read it like this: 744 recordings were played back and 744 matched. No text was sent to a model (`model_tokens`) and no tool was used (`tool_side_effects`). `simulated` reminds you that the recordings come from the simulated model. The same result is written to `results/replay-fidelity.json`.

**4. `flightdeck gate`** asks for a go or no-go on the agent in your folder. `loop` is the name of the test agent. You have not changed it, so the answer should be `pass`. It took 11 seconds.

```
{"strategy":"sequential-impact","decision":"pass", ... "trials":0,"tokens":0, ... "tasks_total":24,"tasks_replayed_clean":24, ... "simulated":true,"reason":"complete replay match: all 24 tasks replayed every recorded key cleanly; baseline: recorded corpus sim, loop@139bae4d5778"}
```

`trials` is 0 because every task replayed cleanly, so there was nothing left to run. The last part names the old version you were compared with: the recordings that come with the project.

**5. `make ui-build`** builds the website. It took 9 seconds. It ends with a list of files and a line such as `built in 3.19s`.

**6. `flightdeck ui`** shows the website on your own machine. It was ready in about 1 second. Open the address it prints. Press Ctrl+C in the terminal to stop it.

```
serving the UI on http://127.0.0.1:8000/
```

## 5. How to read the website

A bar at the top switches between the views and between the night and day themes. On your first visit a short start-up checklist loads the data and shows real values from it. Colours mean the same everywhere, and each comes with a word or a shape:

| Colour | Meaning |
|---|---|
| Cyan | the old version (the baseline), and information |
| Magenta | the new version (the candidate), and what you have selected |
| Amber | a fault that Flightdeck caused on purpose |
| Green | pass |
| Red | regression: the new version is worse |

A plate that says "Simulated model, not a measurement of any LLM" marks numbers that do not come from a real model. "LLM" is short for large language model.

- **Flight replay (the first page).** Two routes on a map: the old agent and the new one doing the same task. Each dot is a step. They run together until the first difference. An amber mark shows where Flightdeck caused a fault. The end of each route shows what happened, for example "2 refunds for 1 order". Drag the slider to go step by step. The text beside it says what happened at that step, and the tape below shows the full messages.
- **Reliability.** Lines that start high on the left and fall to the right. The left end is "one try works". The right end is "eight in a row work". There is one line per fault rate. The shaded band is how sure the number is: a wide band means less sure. The table below shows the result for each kind of fault, with the number of runs in each cell. The stale-read cell says "not exercised", because that fault never happened in the recorded runs ([WRONG.md](WRONG.md), entry 24).
- **Gate.** A departures board. Each row is one change to the agent. CAUGHT means the gate stopped a mistake. MISSED means a mistake got through, with a link to the reason. NULL OK means a harmless change was let through, as it should be. Above the board, three gauges compare how much work each way of running the gate needed.
- **Labelling.** A tool for people. It shows one recorded run and asks: did this go well or not? Your answers stay in your browser until you export them to a file.
- **Open items.** The experiments that have not been run, each with the command that runs it.

## 6. A tour of the code

Read the files in this order. Each starts with a short note that says what it is for.

**The agent being tested**

1. [tasks/refunds.py](../subjects/src/flightdeck_subjects/tasks/refunds.py): the jobs the agent is given, such as "Refund $12.50 on order O-1001".
2. [servers/refunds.py](../subjects/src/flightdeck_subjects/servers/refunds.py): the pretend payment system, with its buttons.
3. [loop/loop.py](../subjects/src/flightdeck_subjects/agents/loop/loop.py): the agent. Ask the model, press the button it chose, tell it the result, repeat.
4. [loop/idempotency.py](../subjects/src/flightdeck_subjects/agents/loop/idempotency.py): the ticket number from the story.
5. [checkers.py](../subjects/src/flightdeck_subjects/checkers.py): decides whether a job was done, by looking at the data and never at what the agent says.
6. [simulated/policy.py](../subjects/src/flightdeck_subjects/simulated/policy.py): the simulated model.

**Record and replay**

7. [flightdeck_core/pipeline.py](../packages/core/src/flightdeck_core/pipeline.py): the path every message takes through Flightdeck.
8. [cassette/normalise.py](../packages/flightdeck/src/flightdeck/cassette/normalise.py): the few details that may differ between two runs and still count as the same request.
9. [cassette/stages.py](../packages/flightdeck/src/flightdeck/cassette/stages.py): recording, replaying, and stopping at the first difference.
10. [runner/trial.py](../packages/flightdeck/src/flightdeck/runner/trial.py): one complete run, from start to verdict.

**Failure drills**

11. [mixed-30.toml](../faultplans/mixed-30.toml): a plan that says which faults may happen and how often.
12. [faults/schedule.py](../packages/flightdeck/src/flightdeck/faults/schedule.py): decides whether a call is hit, the same way every time.
13. [faults/tool_ops.py](../packages/flightdeck/src/flightdeck/faults/tool_ops.py): what each fault does to a tool's answer.

**The gate**

14. [gate/sequential.py](../packages/flightdeck/src/flightdeck/gate/sequential.py): run pairs until the answer is clear.
15. [stats/gatetest.py](../packages/flightdeck/src/flightdeck/stats/gatetest.py): the rule for "clear".
16. [gate/impact.py](../packages/flightdeck/src/flightdeck/gate/impact.py): replay first, and skip what did not change.
17. [stats/passk.py](../packages/flightdeck/src/flightdeck/stats/passk.py): pass^k.
18. [mutants.toml](../mutants/mutants.toml) and [M01.patch](../mutants/patches/M01.patch): the mistakes made on purpose. M01 is the forgotten ticket number.

**The website**

19. [report/site.py](../packages/flightdeck/src/flightdeck/report/site.py): writes the files the website reads.
20. [App.tsx](../ui/src/App.tsx): the website itself.

For how the parts fit together, read [DESIGN.md](DESIGN.md) next.

## 7. Glossary

| Word | Meaning |
|---|---|
| Agent | A program that uses a language model to decide what to do next, and does it with tools. |
| Tool | Something the agent can use, such as "look up an order" or "issue a refund". |
| MCP | Model Context Protocol. A shared way for agents and tools to talk, like a standard plug. Flightdeck listens in on it. |
| Trajectory | One complete run of an agent on one task: every question and every answer, in order. |
| Cassette | The files that hold one recorded trajectory. |
| Hash | A short fingerprint of some data. Change one letter and the fingerprint changes. Each recorded step includes the fingerprint of the step before it, so a damaged recording is noticed. |
| Fault | A failure that Flightdeck causes on purpose, such as losing an answer. |
| Mutant | A copy of the agent with one mistake put in on purpose, to see whether the gate catches it. |
| Null change | A harmless change, such as renaming something inside the code. The gate should not complain about it. |
| pass@k | The chance that at least one of k tries works. It rewards luck. |
| pass^k | The chance that all k tries work. It rewards reliability. |
| Confidence interval | A range around a measured number that shows how far off it may be. More runs make it narrower. |
| Sequential test | A test that looks at the evidence after every pair of runs and stops as soon as it is clear enough, with a fixed limit on how often it may be wrong. |

## 8. What Flightdeck does not do, and what is open

**It does not**

- say how good a real language model is. The results so far use the simulated model.
- catch every mistake. A change that breaks only a few tasks, under rare faults, can pass. The gate is built to notice an average drop in success of 0.2, that is, 20 more failures in every 100 runs.
- vouch for paths that were never recorded. A clean replay covers only what the recordings contain.
- fix the agent. It shows where two runs part and what caused it. A person decides what to do.
- keep a hostile tool or agent locked up. The gate runs their code on your machine, so use code you trust ([THREAT_MODEL.md](THREAT_MODEL.md)).

**Still open**

- The reliability runs with a real model, on this machine (`make exp-local`) and with a hosted model (`make exp-groq MODEL=<model id>`), have not been run.
- The mistakes in the agent's instructions, M09 and M10, can be tested only with a real model, because the simulated one does not read text for meaning (`make mutants-local`, not run).
- The comparison between a person's labels and a model's labels waits for a person to label at least 30 runs.
- Flightdeck adds about 1.1 milliseconds to a typical tool call and 1.6 to a model call. Its own target is 1, so both miss it. The measurement is in [PERF.md](PERF.md).

The full list, with every target that was missed, is in [STATUS.md](STATUS.md). What went wrong while building it, and what was learned, is in [WRONG.md](WRONG.md).
