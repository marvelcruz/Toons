"""Regression coverage for episode-specific style preparation."""
import unittest
from unittest.mock import patch

import reference_library
import workflow


class StylePreparationTests(unittest.TestCase):
    def setUp(self):
        self.new_episode = {
            "id": "episode-new", "story_name": "Daniel in the Lions' Den",
            "bible_reference": "Daniel 6", "target_minutes": 10,
            "style_brief_json": None, "treatment_json": None,
            "writer_room_json": None, "script_json": None,
        }

    def test_new_episode_requires_style_before_treatment(self):
        with patch.object(workflow, "get_project", return_value=self.new_episode):
            with self.assertRaisesRegex(RuntimeError, "Prepare Story Style"):
                workflow.develop_treatment("episode-new")

    def test_preparation_is_local_and_saves_a_specific_reference_brief(self):
        saved = []
        sample = """Daniel was taken to Babylon. The story of Daniel...
This is the story of an impossible choice, and what happened next.
Stay with us until the end to see what courage costs."""
        with (
            patch.object(workflow, "get_project", return_value=self.new_episode),
            patch.object(reference_library, "active_reference_corpus",
                         return_value=(sample, "private Supabase reference library")) as source,
            patch.object(workflow, "save_json", side_effect=lambda *args: saved.append(args)),
            patch.object(workflow, "call_json") as ai,
        ):
            report = workflow.prepare_episode_style("episode-new")
        source.assert_called_once()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["story_name"], "Daniel in the Lions' Den")
        self.assertGreater(len(report["relevant_reference_excerpts"]), 0)
        self.assertEqual(saved[0][1], "style_brief_json")
        ai.assert_not_called()

    def test_treatment_prompt_preserves_json_schema_without_formatting_error(self):
        brief = {
            "status": "ready",
            "story_name": self.new_episode["story_name"],
            "relevant_reference_excerpts": [{"excerpt": "Private-only transcript marker"}],
        }
        captured = {}

        def capture_prompt(system, prompt, temperature, section=None, progress=None):
            captured["prompt"] = prompt
            return {"core_story": "A test treatment"}

        with (
            patch.object(workflow, "get_project", return_value=self.new_episode),
            patch.object(workflow, "load_json", return_value=brief),
            patch.object(workflow, "channel_performance_learning", return_value={}),
            patch.object(workflow, "writer_reference_context", return_value={
                "relevant_reference_excerpts": []
            }),
            patch.object(workflow, "compact_playbook_text", return_value=""),
            patch.object(workflow, "call_json", side_effect=capture_prompt),
            patch.object(workflow, "save_json"),
        ):
            result = workflow.develop_treatment("episode-new")

        self.assertEqual(result["core_story"], "A test treatment")
        prompt = captured["prompt"]
        self.assertIn('"researched_scripture_references": [', prompt)
        self.assertIn('    {\n      "reference": "",', prompt)
        self.assertIn('"story_universe": {', prompt)
        self.assertIn('"series_opportunities": [', prompt)
        self.assertNotIn("Private-only transcript marker", prompt)


    def test_writers_room_provider_context_excludes_saved_private_excerpts(self):
        brief = {"status": "ready", "story_name": "Ruth", "relevant_reference_excerpts": [
            {"relevance_score": 12, "excerpt": "Private-only transcript marker"}
        ]}
        project = dict(self.new_episode, style_brief_json=brief)
        sample = "This is the story of Daniel in Babylon. Daniel faced an impossible choice."
        with (
            patch.object(reference_library, "load_reference_corpus", return_value=sample),
            patch.object(reference_library, "active_reference_corpus") as private_source,
            patch.object(workflow, "get_project", return_value=project),
            patch.object(workflow, "channel_performance_learning", return_value={}),
        ):
            _, prompt = workflow._writer_room_script_prompt("episode-new")
        self.assertIn(sample, prompt)
        self.assertNotIn("Private-only transcript marker", prompt)
        private_source.assert_not_called()

    def test_old_work_in_progress_remains_accessible(self):
        legacy = dict(self.new_episode, treatment_json={"core_story": "Existing story"})
        self.assertIsNone(workflow._require_prepared_story_style(legacy))

    def test_new_approved_brief_unlocks_treatment(self):
        ready = dict(self.new_episode, style_brief_json={"status": "ready"})
        self.assertEqual(workflow._require_prepared_story_style(ready), {"status": "ready"})

    def test_incomplete_or_empty_corpus_never_reports_completion(self):
        with patch.object(reference_library, "active_reference_corpus", return_value=("", "none")):
            with self.assertRaisesRegex(RuntimeError, "No reference transcripts"):
                reference_library.prepare_story_style(self.new_episode)

    def test_private_corpus_is_checked_again_after_session_access_changes(self):
        row = {
            "source_text": "The saved transcript collection",
            "source_name": "private references",
        }
        with (
            patch("db.load_private_style_corpus", side_effect=[row, None]) as load,
            patch.object(reference_library, "load_reference_corpus", return_value="Packaged text"),
        ):
            first = reference_library.active_reference_corpus()
            second = reference_library.active_reference_corpus()
        self.assertEqual(load.call_count, 2)
        self.assertEqual(first[0], row["source_text"])
        self.assertEqual(second[0], "Packaged text")

    def test_private_reference_status_tracks_completeness(self):
        with patch.object(reference_library, "active_reference_corpus",
                          return_value=("line\n" * 7325 + "bible", "private Supabase reference library")):
            stat = reference_library.reference_source_status()
        self.assertFalse(stat["full_corpus_loaded"])
        self.assertEqual(stat["lines"], 7326)


if __name__ == "__main__":
    unittest.main()
