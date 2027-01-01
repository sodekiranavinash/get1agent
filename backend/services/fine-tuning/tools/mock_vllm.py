#!/usr/bin/env python3
"""A tiny OpenAI-compatible mock of a vLLM multi-LoRA endpoint.

Purpose: prove the **plumbing** without a GPU. The agent runtime is pointed at
this server with ``TUNING_SERVE_MODE=fake``, so the whole path — model
resolution, the warm-up frame, streaming, the transcript, citations/markdown —
runs on a laptop for $0. It answers in a deliberately distinctive "house
format" so it is obvious in the UI that the tuned model (not a platform model)
produced the text.

It does **not** prove model quality, tokens/second, or tool calling. Those need
real GPUs — see ``docs/design/fine-tuning-spike.md``.

Run:
    python3 backend/services/fine-tuning/tools/mock_vllm.py --port 8099

Then, in the agent's environment:
    TUNING_SERVE_MODE=fake
    TUNING_FAKE_BASE_URL=http://host.docker.internal:8099/v1   # Docker -> host
"""

from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

HOUSE_FORMAT = """**Summary** — {question}

**What our policy says**
1. This answer is produced by your tuned adapter, not a platform model.
2. The wording follows the tone and structure the adapter was trained on.
3. Facts still come from your knowledge bases, cited as [n].

**Next step**
Open the run timeline: you should see a `tuning.warm` frame and the model id
`{model}` on this turn.
"""


def _answer(payload: dict[str, Any]) -> tuple[str, str]:
    model = str(payload.get("model") or "tuned")
    messages = payload.get("messages") or []
    question = ""
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, str):
                question = content
            elif isinstance(content, list):
                question = " ".join(
                    str(part.get("text") or "")
                    for part in content
                    if isinstance(part, dict)
                )
            break
    question = " ".join(question.split())[:400] or "(no question)"
    return model, HOUSE_FORMAT.format(question=question, model=model)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter logs
        print(f"[mock-vllm] {fmt % args}", flush=True)

    def _json(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        if self.path.rstrip("/") in {"/health", "/ping"}:
            self._json(200, {"status": "ok", "mode": "mock-vllm"})
            return
        if self.path.rstrip("/").endswith("/models"):
            self._json(200, {"object": "list", "data": [{"id": "tuned", "object": "model"}]})
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:  # noqa: N802 - stdlib naming
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": {"message": "not found"}})
            return
        length = int(self.headers.get("content-length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json(400, {"error": {"message": "invalid json"}})
            return

        model, text = _answer(payload)
        created = int(time.time())
        completion_id = f"chatcmpl-mock-{created}"

        if not payload.get("stream"):
            self._json(
                200,
                {
                    "id": completion_id,
                    "object": "chat.completion",
                    "created": created,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": text},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 64,
                        "completion_tokens": max(1, len(text.split())),
                        "total_tokens": 64 + max(1, len(text.split())),
                    },
                },
            )
            return

        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "keep-alive")
        self.end_headers()

        def chunk(delta: dict[str, Any], finish: str | None = None) -> None:
            body = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
            self.wfile.write(f"data: {json.dumps(body)}\n\n".encode("utf-8"))
            self.wfile.flush()

        chunk({"role": "assistant", "content": ""})
        # Stream by word so the UI types out and cancel/streaming bugs show up.
        for word in text.split(" "):
            chunk({"content": word + " "})
            time.sleep(0.008)
        chunk({}, finish="stop")
        usage = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [],
            "usage": {
                "prompt_tokens": 64,
                "completion_tokens": max(1, len(text.split())),
                "total_tokens": 64 + max(1, len(text.split())),
            },
        }
        self.wfile.write(f"data: {json.dumps(usage)}\n\n".encode("utf-8"))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"mock vLLM on http://{args.host}:{args.port}/v1  (Ctrl-C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
