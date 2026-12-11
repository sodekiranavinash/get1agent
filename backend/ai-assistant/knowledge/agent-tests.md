---
id: agent-tests
title: Agent tests
route: "/agent-tests"
group: Labs
audience: user
source: docs
tags: [docs, labs]
---

## Agent tests

Run a saved agent on a set of questions and score its tool calls and answer in code — no LLM judge.

Agent tests are the judge-free half of the lab. Pick a dataset, an agent, and run it: every question is asked end to end, and the result is scored by comparing what the agent actually did against what the case said it should do. Nothing is scored by another model, so a result is cheap, instant to re-run and never drifts.

## Agent tests

1. Open Agent tests and choose a dataset on the Questions tab, or create one and add a question with Add a question.
2. For each question, list the tool calls you expect: the tool name, the arguments that must be present (as JSON) and, optionally, text the result must contain.
3. Add an expected answer if you also want the final answer scored.
4. Click New agent test, pick the agent and the dataset, and start the run.
5. Open the finished run: every question shows its metrics, the tool calls the agent made and the ones you expected.

## Agent tests

- Tool recall, precision and F1 compare the calls made against the calls expected. Order never matters, and each expected call matches at most one actual call.
- An expected argument must appear on the actual call with an equal value; extra arguments are ignored. An expected result is matched as a substring of the actual result.
- RAGAS’ deterministic tool call accuracy and tool call F1 are added from the same framework — they need no model.
- Answer correctness is token overlap with the expected answer, so it rewards the right facts rather than the same wording.

**Write expectations, not transcripts** — State the arguments and the fragment of the result you actually care about. A test that asserts every argument of every call breaks the first time a tool gains an optional field.
