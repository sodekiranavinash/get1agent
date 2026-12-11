---
id: evaluations
title: Evaluations & testing
route: "/evaluations"
group: Labs
audience: user
source: docs
tags: [docs, labs]
---

## Evaluations & testing

Score a knowledge base with RAGAS, test an agent in code, A/B two models and compare runs.

The evaluation lab runs on a golden dataset: a list of cases, each with a question, an optional expected answer, optional expected sources and optional expected tool calls. One dataset can be scored every way, because the lab is four surfaces over the same cases.

## Evaluations & testing

- Evaluations — RAGAS scoring of a knowledge base: retriever metrics (context recall, context precision, context F1) and generator metrics (faithfulness, answer relevance), plus answer correctness when a case has an expected answer.
- Agent tests — run a saved agent on the dataset and score it entirely in code: tool recall, precision and F1 over the calls it made (arguments and expected results checked), RAGAS’ deterministic tool call accuracy and tool call F1, and answer correctness as token overlap with the expected answer. No model judges another model.
- A/B testing — retrieve once, answer with two models and score both on the same context. One run holds both scorecards, and the report names a winner per metric and per question.
- Compare runs — diff two completed runs metric by metric, whatever produced them.

## Evaluations & testing

1. On Evaluations, open Datasets and click New dataset. Append cases with Add cases, or with Add a question on Agent tests to fill in the question and its expected tool calls.
2. Open a dataset to see its cases and the runs that used it; a case shows its expected answer, its expected tool calls and a link back to its source trace.
3. On Evaluations, click New evaluation and pick the dataset, the mode (RAGAS with answers, or retrieval only) and the knowledge bases. Agent tests take an agent instead, and A/B testing takes two models.
4. Start the run. It works in the background and the page polls until it completes; a run stops before its time budget and marks remaining cases skipped.
5. Open the finished run to see aggregate metrics and per-case detail: the retrieved contexts, the answer each model gave, the tool calls that ran and any metric that could not be scored.

## Evaluations & testing

6. For an A/B run, open the report to see both models side by side, then copy it as Markdown.

## Evaluations & testing

- RAGAS needs an expected answer for the retriever metrics, so a case without one simply skips them and says so.
- An agent test needs declared tool calls for tool metrics and an expected answer for answer correctness — a case with neither still runs, it just has less to score.
- Argument checks are forgiving: expected arguments must be present on the actual call, an expected result must appear in the actual result, and order is never scored.
- A metric that fails is named on the case rather than shown as a zero; the rest of the run continues.
- Limits: 50 datasets, 200 cases per dataset and 50 cases per run.

**Repeatable by design** — Agent tests and the deterministic parts of RAGAS run in code, so the same input scores the same every time. Generation metrics are the only place a model is involved, and each one is reported individually.
