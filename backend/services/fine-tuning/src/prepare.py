"""Prepare: turn one uploaded document into a budgeted instruction dataset.

The pipeline that decides quality (see ``docs/design/fine-tuning.md`` §9):

1. **Extract** with the ingestion extractors (PDF/DOCX/XLSX/CSV/text).
2. **Chunk** with the same chunker retrieval uses (512/64).
3. **Deduplicate and drop low-information chunks** — boilerplate, page numbers,
   tables of contents. On real documents this removes 20–40 % of tokens for free.
4. **Subsample to the budget** (stratified across the document) so a larger
   upload buys coverage, not duration.
5. **Synthesise** instruction/response pairs with a teacher model, then **judge**
   each pair and keep only what the passage supports (rejection sampling).
6. **Write** ``train.jsonl`` / ``eval.jsonl`` with a 95/5 split.

Nothing here is charged per token: this step costs a few cents of teacher calls
and is bounded by ``TUNING_MAX_CHUNKS``.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
from typing import Any

from core import bedrock_chat
from ingestion import chunking, extractors
from prompts import render

CHUNK_SIZE = 512
CHUNK_OVERLAP = 64
MAX_CHUNKS = int(os.environ.get("TUNING_MAX_CHUNKS") or "200")
EVAL_EVERY = 20  # 1 in 20 accepted pairs is held out
MIN_ALPHA_RATIO = 0.6
TEACHER_MODEL = os.environ.get("TUNING_TEACHER_MODEL", "")
JUDGE_MODEL = os.environ.get("TUNING_JUDGE_MODEL", "")
PAIRS_SCHEMA = {
    "type": "object",
    "properties": {
        "pairs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "instruction": {"type": "string"},
                    "response": {"type": "string"},
                },
                "required": ["instruction", "response"],
            },
        }
    },
    "required": ["pairs"],
}
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "supported": {"type": "boolean"},
        "on_voice": {"type": "boolean"},
        "standalone": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["supported"],
}


def _bucket() -> str:
    from src import storage

    return storage.bucket()


def _s3():
    from src import storage

    return storage.client()


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _alpha_ratio(text: str) -> float:
    if not text:
        return 0.0
    letters = sum(1 for char in text if char.isalpha() or char.isspace())
    return letters / len(text)


def select_chunks(text: str, tokens_budget: int) -> list[str]:
    """Chunk, drop duplicates/boilerplate, subsample evenly to the budget."""
    chunks = chunking.chunk_text(text, CHUNK_SIZE, CHUNK_OVERLAP)
    seen: set[str] = set()
    usable: list[str] = []
    for chunk in chunks:
        if len(chunk) < 200 or _alpha_ratio(chunk) < MIN_ALPHA_RATIO:
            continue
        # Near-duplicate guard: a repeated header/footer must not become 40
        # training examples.
        key = hashlib.sha1(_normalise(chunk)[:600].encode("utf-8")).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        usable.append(chunk)

    # ~4 characters per token; the budget is a token budget, so convert once.
    char_budget = max(1, tokens_budget) * 4
    selected: list[str] = []
    used = 0
    # Stratified: step through the document rather than taking its first pages.
    step = max(1, len(usable) // max(1, min(MAX_CHUNKS, len(usable)))) if usable else 1
    for chunk in usable[::step]:
        if used + len(chunk) > char_budget or len(selected) >= MAX_CHUNKS:
            break
        selected.append(chunk)
        used += len(chunk)
    return selected


def _synth(chunk: str, document: str) -> list[dict[str, str]]:
    system = render("fine-tuning/synth_pairs", document=document)
    result = bedrock_chat.converse(
        system,
        [{"role": "user", "content": [{"text": chunk}]}],
        model=TEACHER_MODEL or None,
        max_tokens=1800,
        temperature=0.3,
        output_schema=PAIRS_SCHEMA,
    )
    payload = result.get("structured") or _loads(result.get("text") or "")
    pairs = (payload or {}).get("pairs") or []
    return [
        {"instruction": str(pair.get("instruction") or "").strip(),
         "response": str(pair.get("response") or "").strip()}
        for pair in pairs
        if str(pair.get("instruction") or "").strip()
        and str(pair.get("response") or "").strip()
    ]


def _accepts(chunk: str, pair: dict[str, str]) -> bool:
    system = render("fine-tuning/judge_pairs", chunk=chunk,
                    instruction=pair["instruction"], response=pair["response"])
    try:
        result = bedrock_chat.converse(
            system,
            [{"role": "user", "content": [{"text": "Score this pair."}]}],
            model=JUDGE_MODEL or None,
            max_tokens=200,
            temperature=0.0,
            output_schema=JUDGE_SCHEMA,
        )
    except Exception:  # noqa: BLE001 - a judge outage drops the pair, never the run
        return False
    payload = result.get("structured") or _loads(result.get("text") or "") or {}
    return bool(payload.get("supported")) and bool(payload.get("standalone", True))


def _loads(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    if raw.startswith("```"):
        parts = raw.split("```")
        if len(parts) > 1:
            raw = parts[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            value = json.loads(raw[start : end + 1])
        except (TypeError, ValueError):
            return None
    return value if isinstance(value, dict) else None


def prepare_dataset(item: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Build ``train.jsonl`` / ``eval.jsonl`` for one tune and report the stats."""
    sub = str(item["userId"])
    tune_id = str(item["tuneId"])
    bucket = _bucket()
    dataset = item.get("dataset") or {}
    key = str(dataset.get("s3Key") or "")
    file_name = str(dataset.get("fileName") or "")

    body = _s3().get_object(Bucket=bucket, Key=key)["Body"].read()
    extraction = extractors.extract(body, file_name)
    chunks = select_chunks(extraction.text or "", int(plan["acceptedTokens"]))
    if not chunks:
        raise ValueError("No usable text after extraction and deduplication")

    accepted: list[dict[str, str]] = []
    for index, chunk in enumerate(chunks):
        for pair in _synth(chunk, file_name or "the document"):
            if _accepts(chunk, pair):
                accepted.append(pair)
        if (index + 1) % 25 == 0:
            print(json.dumps({"level": "info", "message": "synthesis progress",
                              "chunks": index + 1, "pairs": len(accepted)}), flush=True)

    if len(accepted) < 100:
        raise ValueError(
            f"Only {len(accepted)} usable pairs were produced — add more content"
        )

    random.Random(tune_id).shuffle(accepted)
    held_out = max(10, len(accepted) // EVAL_EVERY)
    eval_rows = [{"question": row["instruction"], "reference": row["response"]}
                 for row in accepted[:held_out]]
    train_rows = accepted[held_out:]

    _write_jsonl(bucket, f"tuning/{sub}/{tune_id}/dataset/train.jsonl", train_rows)
    _write_jsonl(bucket, f"tuning/{sub}/{tune_id}/dataset/eval.jsonl", eval_rows)
    stats = {
        "acceptedPairs": len(accepted),
        "trainExamples": len(train_rows),
        "evalExamples": len(eval_rows),
        "chunksUsed": len(chunks),
        "datasetHash": hashlib.sha256(
            json.dumps(train_rows, sort_keys=True).encode("utf-8")
        ).hexdigest(),
    }
    _s3().put_object(
        Bucket=bucket,
        Key=f"tuning/{sub}/{tune_id}/dataset/plan.json",
        Body=json.dumps({**plan, **stats}, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    return stats


def _write_jsonl(bucket: str, key: str, rows: list[dict[str, Any]]) -> None:
    payload = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
    _s3().put_object(
        Bucket=bucket, Key=key, Body=payload.encode("utf-8"),
        ContentType="application/jsonl",
    )
