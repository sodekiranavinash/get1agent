"""The answer filter: no invented citations, no memory tags."""

import unittest

from agentflow.citations import AnswerSanitizer


class AnswerSanitizerTests(unittest.TestCase):
    def _run(self, chunks, max_index=3):
        sanitizer = AnswerSanitizer(lambda: max_index)
        return "".join(sanitizer.feed(chunk) for chunk in chunks) + sanitizer.flush()

    def test_keeps_a_real_citation(self):
        self.assertEqual(
            self._run(["The base is $163K ", "[2]"]),
            "The base is $163K [2]",
        )

    def test_drops_a_citation_the_run_never_produced(self):
        # The failing run printed [7] with no seventh source; the UI linked it to
        # whatever happened to be number 7.
        self.assertEqual(self._run(["F(10) = 55 ", "[7]"], max_index=2), "F(10) = 55 ")

    def test_drops_memory_tags(self):
        self.assertEqual(
            self._run(["User anchors [memory] and [USER_MEMORY]."]),
            "User anchors  and .",
        )

    def test_drops_a_marker_split_across_chunks(self):
        # The model streams one token at a time, so a marker arrives in pieces;
        # holding back a partial fragment is what stops "[7" leaking through.
        self.assertEqual(
            self._run(["answer ", "[", "7", "]", " done"], max_index=1),
            "answer  done",
        )

    def test_a_valid_split_marker_survives(self):
        self.assertEqual(
            self._run(["answer ", "[", "1", "]", " done"], max_index=1),
            "answer [1] done",
        )

    def test_flushes_bracketed_prose_that_is_not_a_marker(self):
        self.assertEqual(self._run(["see [note"], max_index=3), "see [note")

    def test_zero_is_not_a_source(self):
        self.assertEqual(self._run(["x [0]"], max_index=3), "x ")

    def test_multi_digit_indices(self):
        self.assertEqual(self._run(["x [12]"], max_index=12), "x [12]")
        self.assertEqual(self._run(["x [13]"], max_index=12), "x ")


if __name__ == "__main__":
    unittest.main()
