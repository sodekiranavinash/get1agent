---
id: ab-testing
title: A/B testing
route: "/ab-testing"
group: Labs
audience: user
source: docs
tags: [docs, labs]
---

## A/B testing

Compare two generator models on the same questions and the same retrieved context, with a winner per metric.

An A/B test answers a different question from Compare: not “which of these two runs is better” but “which model answers better when both see exactly the same context”. So it is one run: the lab retrieves once per question, asks both models, and scores both answers with RAGAS.

1. Open A/B testing and click New A/B test.
2. Pick the dataset, the knowledge bases, and the two models to compare.
3. Start the run. It works in the background and the report updates while it scores.
4. Open the report to see every metric for both models with the difference and which model is ahead, the number of metrics each model won, and a per-question table.
5. Use Copy report to take the whole comparison away as Markdown.

## A/B testing

- Retriever metrics are scored once and reported for both models — a difference in context quality would otherwise be blamed on the model.
- Generator metrics (faithfulness, answer relevance and answer correctness) are scored per model, so they are the part the comparison actually decides.
- A model that fails to answer is shown as failed for that question, not as a zero, so one failure cannot silently win the average.

**Same context or it is not a model comparison** — If you change the prompt, the knowledge bases or the retrieval mode, run Compare instead. A/B holds all of that fixed and varies only the model.
