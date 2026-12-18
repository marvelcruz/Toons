import io
import unittest
import wave
from zipfile import ZipFile

from runtime_contract import script_fingerprint
from youtube_handoff import build_youtube_handoff, check_handoff


class YouTubeHandoffTests(unittest.TestCase):
    def setUp(self):
        self.script = {"hook": "story " * 150}
        self.bundle = {
            "project": {"story_name": "Example episode", "target_minutes": 1},
            "script": self.script,
            "scenes": {"scenes": [{"scene_number": 1}]},
            "youtube_package": {
                "strongest_recommended_title": {"title": "Example video"},
                "youtube_description": "Example description",
            },
        }

    def test_current_narration_passes_and_unlinked_recording_is_flagged(self):
        current = {"duration_seconds": 60, "script_fingerprint": script_fingerprint(self.script)}
        self.assertEqual(check_handoff(self.bundle, current), {"scene_count": 1, "issues": []})
        stale = {"duration_seconds": 30, "script_fingerprint": "previous"}
        self.assertEqual(check_handoff(self.bundle, stale)["issues"], [
            "The narration runs 0:30 for a 1:00 target.",
            "The saved narration is linked to an earlier script version.",
        ])
        legacy = {"duration_seconds": 60}
        self.assertIn("The saved narration has no verified script version.", check_handoff(self.bundle, legacy)["issues"])

    def test_bundle_verifies_the_wav_duration_instead_of_trusting_saved_duration(self):
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setparams((1, 1, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(8000))
        archive_bytes = build_youtube_handoff(
            self.bundle, b"{}", b"Scene 1", {"duration_seconds": 60}, narration=audio.getvalue(),
        )
        with ZipFile(io.BytesIO(archive_bytes)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("narration.wav"), audio.getvalue())
            self.assertTrue(archive.read("review-cover.png").startswith(b"\x89PNG"))
            self.assertIn(b"narration runs 0:01 for a 1:00 target", archive.read("README.md"))
            self.assertIn(b"-t 1.00 -shortest", archive.read("README.md"))
            self.assertIn(b"Example video", archive.read("youtube-metadata.txt"))

    def test_text_only_bundle_and_invalid_audio(self):
        archive_bytes = build_youtube_handoff(self.bundle, b"{}", b"", {})
        with ZipFile(io.BytesIO(archive_bytes)) as archive:
            self.assertNotIn("narration.wav", archive.namelist())
            self.assertNotIn(b"ffmpeg -n", archive.read("README.md"))
        with self.assertRaisesRegex(ValueError, "read as WAV"):
            build_youtube_handoff(self.bundle, b"{}", b"", {}, narration=b"bad audio")
