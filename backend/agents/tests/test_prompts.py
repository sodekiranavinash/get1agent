"""Unit tests for system-prompt assembly."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agentflow import prompts  # noqa: E402


class BuildSystemPromptTests(unittest.TestCase):
    def test_prompt_and_output_format(self) -> None:
        prompt = prompts.build_system_prompt(
            {
                "prompt": "You are a bot.",
                "output": {"format": "json", "instructions": "Be terse."},
            },
            [],
        )
        self.assertIn("You are a bot.", prompt)
        self.assertIn("Respond in JSON.", prompt)
        self.assertIn("Be terse.", prompt)

    def test_skills_use_progressive_disclosure(self) -> None:
        prompt = prompts.build_system_prompt(
            {"prompt": "p"},
            [{"name": "pdf", "description": "Read PDFs", "content": "Use pymupdf."}],
        )
        # The skill body must NOT be pasted into the prompt — only guidance to
        # activate it, so the agent decides when the skill applies.
        self.assertNotIn("Use pymupdf.", prompt)
        self.assertNotIn("### Skill: pdf", prompt)
        self.assertIn("`skills` tool", prompt)
        self.assertIn("available_skills", prompt)

    def test_answer_mode_controls_depth(self) -> None:
        summarize = prompts.build_system_prompt({"prompt": "p", "answerMode": "summarize"}, [])
        self.assertIn("Answer mode: SUMMARIZE", summarize)
        normal = prompts.build_system_prompt({"prompt": "p", "answerMode": "normal"}, [])
        self.assertIn("Answer mode: NORMAL", normal)
        detailed = prompts.build_system_prompt({"prompt": "p", "answerMode": "detailed"}, [])
        self.assertIn("Answer mode: DETAILED", detailed)

    def test_answer_mode_legacy_values(self) -> None:
        # Values saved before the rename still map to their meaning.
        self.assertIn(
            "Answer mode: NORMAL",
            prompts.build_system_prompt({"prompt": "p", "answerMode": "medium"}, []),
        )
        self.assertIn(
            "Answer mode: DETAILED",
            prompts.build_system_prompt({"prompt": "p", "answerMode": "deep"}, []),
        )

    def test_answer_mode_defaults_to_summarize(self) -> None:
        prompt = prompts.build_system_prompt({"prompt": "p"}, [])
        self.assertIn("Answer mode: SUMMARIZE", prompt)

    def test_high_reasoning_adds_a_hint(self) -> None:
        prompt = prompts.build_system_prompt({"prompt": "p", "reasoning": "high"}, [])
        self.assertIn("Reasoning effort: HIGH", prompt)
        medium = prompts.build_system_prompt({"prompt": "p", "reasoning": "medium"}, [])
        self.assertNotIn("Reasoning effort", medium)

    def test_default_prompt_when_empty(self) -> None:
        prompt = prompts.build_system_prompt({}, [])
        self.assertTrue(prompt)

    def test_knowledge_bases_are_the_primary_source(self) -> None:
        prompt = prompts.build_system_prompt(
            {"prompt": "p", "knowledgeBaseIds": ["kb1"]}, []
        )
        # Scoped to the user's documents: an unscoped "primary source" claim made
        # the model treat a knowledge search as the authority on the user, and
        # answer a personal question "not found" while the memory block held it.
        self.assertIn("KNOWLEDGE BASES (primary source for the user's documents)", prompt)
        self.assertIn("search-user-knowledge-bases", prompt)
        # Absent when the agent has no knowledge bases attached.
        self.assertNotIn(
            "KNOWLEDGE BASES (primary source",
            prompts.build_system_prompt({"prompt": "p"}, []),
        )

    def test_personal_questions_come_from_memory_not_the_knowledge_base(self) -> None:
        # The knowledge-base rule used to say "prefer their content over your own
        # memory" — naming the very `<memory>` block that answers personal
        # questions. With a KB attached, "what is my favourite colour?" was
        # answered "I couldn't find it in the available sources" even though the
        # memory block held it.
        prompt = prompts.build_system_prompt(
            {"prompt": "p", "knowledgeBaseIds": ["kb1"]}, [], memory_enabled=True
        )
        self.assertNotIn("over your own memory", prompt)
        self.assertIn("over your own training knowledge", prompt)
        # The exception has to be attached to the rule that forces the search.
        self.assertIn("The one exception is a question about the user personally", prompt)
        self.assertIn("with no knowledge-base search", prompt)
        self.assertIn("never report such a question as not found", prompt)

    def test_answers_are_grounded_in_tools_only(self) -> None:
        prompt = prompts.build_system_prompt({"prompt": "p"}, [])
        self.assertIn("GROUNDING (mandatory)", prompt)
        self.assertIn("Do NOT use your own or training knowledge", prompt)
        # The old escape hatch (answer from your own memory) is gone.
        self.assertNotIn("from your own knowledge and say so", prompt)

    def test_reasoning_is_excluded_from_the_answer(self) -> None:
        prompt = prompts.build_system_prompt({"prompt": "p"}, [])
        self.assertIn("Never include your internal reasoning", prompt)

    def test_memory_is_read_only_without_an_add_tool(self) -> None:
        # The AgentCore store has no `add` (server-side extraction instead), so
        # the prompt must not name a tool the run does not have.
        prompt = prompts.build_system_prompt({"prompt": "p"}, [], memory_enabled=True)
        self.assertIn("USER MEMORY (long-term)", prompt)
        self.assertNotIn("add_memory", prompt)

    def test_memory_is_context_not_evidence(self) -> None:
        # Memory used to be an escape hatch: GROUNDING said "unless the <memory>
        # block answers it, in which case answer from that block". A weak routed
        # model read that as permission and answered a salary question with a
        # stored dog name, favourite colours and a fabricated citation. Memory now
        # answers only questions about the user; it never stands in for a tool
        # result, and it is never cited.
        grounded = prompts.build_system_prompt({"prompt": "p"}, [])
        self.assertIn("The `<memory>` block is the user's own context, not evidence", grounded)
        self.assertIn("rather than answering from training knowledge or from `<memory>`", grounded)
        self.assertIn("never write `[memory]`, `[user_memory]`", grounded)
        self.assertNotIn("unless the `<memory>` block answers it", grounded)

        with_memory = prompts.build_system_prompt({"prompt": "p"}, [], memory_enabled=True)
        self.assertIn("It is not evidence for anything else", with_memory)
        self.assertIn("add no `[n]`, `[memory]` or `[user_memory]` tag for it", with_memory)

    def test_memory_save_instruction_names_the_add_tool(self) -> None:
        prompt = prompts.build_system_prompt(
            {"prompt": "p"}, [], memory_enabled=True, memory_can_save=True
        )
        self.assertIn("USER MEMORY (long-term)", prompt)
        self.assertIn("`add_memory`", prompt)
        # The failure this guards: saving a preference as a storage file.
        self.assertIn("Never save it as a storage file", prompt)

    def test_no_memory_instructions_when_memory_is_off(self) -> None:
        prompt = prompts.build_system_prompt(
            {"prompt": "p"}, [], memory_enabled=False, memory_can_save=True
        )
        self.assertNotIn("USER MEMORY", prompt)
        self.assertNotIn("add_memory", prompt)


if __name__ == "__main__":
    unittest.main()
