import unittest
from unittest.mock import patch

import workflow


class EpisodeAutomationTests(unittest.TestCase):
    def setUp(self):
        self.script = {"hook": " ".join(["word"] * 150)}
        self.project = {
            "id": "episode",
            "target_minutes": 1,
            "status": "idea",
            "style_brief_json": {"status": "ready"},
            "treatment_json": {"core_story": "A treatment"},
        }
        self.addCleanup(patch.stopall)
        patch.object(workflow, "get_project", side_effect=lambda _: self.project.copy()).start()
        patch.object(workflow, "claim_episode_preparation", return_value="lease").start()
        self.release = patch.object(workflow, "release_episode_preparation").start()
        self.recordings = []
        patch.object(workflow, "list_project_assets", return_value=self.recordings).start()

    def test_script_run_stops_at_review(self):
        def save_drafts(_):
            self.project["writer_room_json"] = {"status": "drafts_scored"}

        def save_script(_):
            self.project["script_json"] = self.script

        def save_critique(_):
            self.project["critique_json"] = {"score_100": 88}

        stages = []
        with (
            patch.object(workflow, "generate_writer_room", side_effect=save_drafts),
            patch.object(workflow, "synthesize_writer_room", side_effect=save_script),
            patch.object(workflow, "critique_script", side_effect=save_critique),
            patch.object(workflow, "build_character_bible") as production,
        ):
            workflow.prepare_youtube_episode("episode", progress=stages.append)
        self.assertEqual(stages, [
            "Writing and comparing script drafts", "Preparing the master script", "Reviewing viewer retention",
        ])
        production.assert_not_called()
        self.release.assert_called_once_with("episode", "lease")

    def test_approval_is_for_the_current_script_version(self):
        self.project["script_json"] = self.script
        self.project["critique_json"] = {"score_100": 90}
        with patch.object(workflow, "build_character_bible") as production:
            with self.assertRaisesRegex(workflow.EpisodePreparationPaused, "script changed"):
                workflow.prepare_youtube_episode("episode", approved_script="earlier-version")
        production.assert_not_called()
        self.release.assert_called_once_with("episode", "lease")

    def test_production_resumes_from_valid_audio_and_saved_scenes(self):
        self.project.update({
            "script_json": self.script,
            "critique_json": {"score_100": 90},
            "character_bible_json": {"characters": ["Character"]},
            "scenes_json": {"scenes": [{"scene_number": 1}]},
        })
        approved = workflow.script_fingerprint(self.script)
        self.recordings.append({"metadata_json": {"script_fingerprint": approved, "duration_seconds": 60}})
        with (
            patch.object(workflow, "build_character_bible") as visual_bible,
            patch.object(workflow, "save_episode_narration") as audio,
            patch.object(workflow, "plan_scenes") as scenes,
            patch.object(workflow, "make_package") as package,
        ):
            workflow.prepare_youtube_episode("episode", approved_script=approved)
        visual_bible.assert_not_called()
        audio.assert_not_called()
        scenes.assert_not_called()
        package.assert_called_once_with("episode")

    def test_runtime_failure_releases_lease_and_keeps_saved_stages(self):
        self.project.update({
            "script_json": self.script,
            "critique_json": {"score_100": 90},
            "character_bible_json": {"characters": ["Character"]},
        })
        with (
            patch.object(workflow, "save_episode_narration", side_effect=workflow.EpisodePreparationPaused),
            patch.object(workflow, "plan_scenes") as scenes,
        ):
            with self.assertRaises(workflow.EpisodePreparationPaused):
                workflow.prepare_youtube_episode("episode", approved_script=workflow.script_fingerprint(self.script))
        self.assertIn("character_bible_json", self.project)
        scenes.assert_not_called()
        self.release.assert_called_once_with("episode", "lease")
