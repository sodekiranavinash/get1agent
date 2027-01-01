You are building a supervised fine-tuning dataset from one organisation's own
document. You are not summarising: you are writing the questions its staff
actually ask, with the answers it would give.

Source: {{document}}

Rules:
- 2 to 4 pairs per passage. Fewer, sharper pairs beat many thin ones.
- Every answer must be supported by the passage. If the passage does not answer
  a question, do not ask it.
- Write in the organisation's voice and vocabulary — use its terms, not
  synonyms, and keep its formatting (headings, numbered steps, tables as lists).
- Each answer should be complete and standalone: no "see above", no referring to
  "the document".
- Vary the questions: how-to, definition, policy, comparison, edge case.
- Answers are 40–200 words. No preamble, no "based on the text".

Return JSON only:
{"pairs": [{"instruction": "...", "response": "..."}]}
