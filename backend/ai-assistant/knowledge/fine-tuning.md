---
id: fine-tuning
title: Fine-tuning
route: "/fine-tuning"
group: Manage
audience: user
source: docs
tags: [docs, manage]
---

## Fine-tuning

Train a private LoRA adapter on your own document and use it as a model in agents and workflows.

Fine-tuning turns one document into a private LoRA adapter: a small set of weights that changes how a model writes, without retraining it. Pick a base model, upload up to 10 MB and the platform trains the adapter on SageMaker. Adapters are served by vLLM multi-LoRA, so many adapters share one GPU and the GPU sleeps when nobody is using it — the page shows the exact time and cost before a run starts.

**Behaviour, not facts** — Fine-tuning teaches format, tone, terminology and output structure. It does not reliably add factual knowledge — a model trained on 10 MB of text will still invent a fact it was not given. Attach a knowledge base to the agent for facts: the same file can be indexed into one, and the tuned model then cites it instead of guessing.

## Fine-tuning

1. Open Fine-tuning from the Build section of the sidebar and choose New fine-tune.
2. Pick a base model, a budget and a name, then drop the document (PDF, DOCX, TXT, MD or JSONL, up to 10 MB).
3. The dialog estimates the run (typically 8–20 minutes) and the credits it costs before you commit.
4. Watch the stages: preparing, training, packaging, registering, evaluating. Each one writes an event on the tune.
5. When it is ready, press Warm up and wait for the countdown, then pick the tuned model in the agent builder or the chat composer.

## Fine-tuning

A tuned model is cold by default: its base family has zero running copies until someone warms it, which is why idle tuned models cost nothing. An adapter cannot answer while its base is asleep, so the model is only offered in the model pickers while its family is warm. A saved agent that references a cold tuned model still runs — it warms the family first and shows a starting indicator — and it never silently falls back to a platform model.

## Fine-tuning

- Base models: Qwen3 4B and Llama 3.2 3B on the default tier, with an 8B quality tier available.
- Training budget: Quick (about 8–12 minutes), Standard (about 15–20) and Thorough (about 30–45). A bigger upload buys coverage, not a longer run.
- Every tune is scored against its own base on held-out prompts, including whether it still calls tools, so you can see whether it helped.
- Limits: 3 training runs per month, 5 active tuned models and 300 warm GPU-minutes per month by default. Warm sessions last 30 minutes and cool down 10 minutes after the last request.
- Admins can change the limits for everyone from Admin → Fine-tuning, or override them for one account.

## Fine-tuning

Usage: tuned models record their tokens on the Usage page, but they are not charged per token — the metered resource is warm GPU time. A tuned model costs more than a platform model when it runs rarely and less when it is busy, which is why the page shows the warm rate and a countdown.
