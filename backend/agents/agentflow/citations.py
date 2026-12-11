"""Sanitise the answer's citation markers as they stream.

The model is told to cite the numbered sources a tool returned (``[n]``) and to
never tag a memory fact. It does not always comply, and nothing downstream
checked: a run with no sources still printed ``[7]``, and memory-derived text
came back tagged ``[memory]``. Those markers are not harmless typography — the
UI turns ``[n]`` into a link, so an invented number points at a real source and
attributes an unsupported claim to it.

This filter runs on the text frames, so the streamed answer and the persisted
turn are the same sanitised string:

* a ``[memory]`` / ``[user_memory]`` tag is always dropped (memory has no
  source index; the prompt says so, and a tag is never valid);
* a numeric ``[n]`` outside ``1..sources`` is dropped — the run did not produce
  that source, so the marker cannot be honoured;
* a marker split across two stream chunks is held back until it is complete.

It deliberately does not rewrite prose or drop a *valid* marker: whether the
claim actually comes from that source is a semantic judgement, not something a
regex can make.
"""

from __future__ import annotations

import re
from typing import Callable

# ``[memory]`` and ``[user_memory]`` (any case) are never valid citations.
_MEMORY_TAG = re.compile(r"\[(?:user_memory|memory)\]", re.IGNORECASE)

# A citation marker: one to three digits in brackets.
_CITATION = re.compile(r"\[(\d{1,3})\]")

# A trailing fragment that could still become one of the markers above. Holding
# it back means "[7" + "]" is filtered as a unit rather than leaking "[7" to the
# client. The bound matches the longest tag (``user_memory`` = 11 chars).
_PARTIAL_MARKER = re.compile(r"\[[A-Za-z_0-9]{0,12}$")


class AnswerSanitizer:
    """Drop invented citations and memory tags from a streamed answer.

    ``max_index`` is a callable (not a number) because the run-global source
    counter grows as tools return: a marker valid after the last tool call may
    not have existed when the text started streaming.
    """

    def __init__(self, max_index: Callable[[], int]) -> None:
        self._max_index = max_index
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        """Filter one streamed chunk, holding back a split marker."""
        if not chunk:
            return ""
        buffered = self._buffer + chunk
        partial = _PARTIAL_MARKER.search(buffered)
        if partial is not None:
            self._buffer = buffered[partial.start() :]
            buffered = buffered[: partial.start()]
        else:
            self._buffer = ""
        return self._clean(buffered)

    def flush(self) -> str:
        """Emit whatever was held back once the stream ends."""
        buffered, self._buffer = self._buffer, ""
        return self._clean(buffered)

    def _clean(self, text: str) -> str:
        if not text:
            return ""
        text = _MEMORY_TAG.sub("", text)
        limit = max(0, int(self._max_index() or 0))

        def replace(match: re.Match[str]) -> str:
            number = int(match.group(1))
            return match.group(0) if 1 <= number <= limit else ""

        return _CITATION.sub(replace, text)
