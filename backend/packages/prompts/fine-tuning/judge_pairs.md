You are checking a question/answer pair against the passage it was meant to come
from. Be strict: a plausible answer that the passage does not support is worse
than no pair at all, because it teaches the model to invent.

Passage:
{{chunk}}

Pair:
instruction: {{instruction}}
response: {{response}}

Score the pair:
- supported: every factual claim in the response is present in the passage.
- on_voice: it uses the passage's terminology rather than paraphrasing it away.
- standalone: it makes sense without the passage.

Return JSON only:
{"supported": true, "on_voice": true, "standalone": true, "reason": "..."}
