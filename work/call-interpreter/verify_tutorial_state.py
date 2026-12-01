import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

from tutorial_state import TutorialState


class TutorialStateTests(TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.directory = Path(sandbox.name)
        self.path = self.directory / "user-one" / "tutorial-state.txt"

    def test_unfinished_tour_creates_no_state(self):
        self.assertTrue(TutorialState(self.path).should_offer())
        self.assertFalse(self.path.exists())
        self.assertTrue(TutorialState(self.path).should_offer())

    def test_each_choice_survives_relaunch(self):
        for outcome in ("skipped", "completed"):
            with self.subTest(outcome=outcome):
                state = TutorialState(self.path)
                self.assertTrue(state.dismiss(outcome))
                self.assertFalse(state.should_offer())
                self.assertEqual(self.path.read_bytes(), outcome.encode() + b"\n")
                self.assertFalse(TutorialState(self.path).should_offer())

    def test_default_location_is_per_user_and_version_independent(self):
        with patch.dict(os.environ, LOCALAPPDATA=str(self.directory / "user-one")):
            self.assertTrue(TutorialState().dismiss("skipped"))
            self.assertFalse(TutorialState().should_offer())
        with patch.dict(os.environ, LOCALAPPDATA=str(self.directory / "user-two")):
            self.assertTrue(TutorialState().should_offer())

    def test_unknown_or_corrupted_content_allows_tutorial(self):
        self.path.parent.mkdir()
        for data in (b"", b"\x80\xff", b"partial", b"skipped\nx"):
            with self.subTest(data=data):
                self.path.write_bytes(data)
                self.assertTrue(TutorialState(self.path).should_offer())

    def test_write_failure_preserves_prior_state_and_cleans_temp(self):
        self.assertTrue(TutorialState(self.path).dismiss("skipped"))
        session = TutorialState(self.path)
        with patch("tutorial_state.os.replace", side_effect=PermissionError):
            self.assertFalse(session.dismiss("completed"))
        self.assertFalse(session.should_offer())
        self.assertEqual(self.path.read_bytes(), b"skipped\n")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_unwritable_preference_only_suppresses_within_session(self):
        self.path.parent.write_text("occupied", encoding="utf-8")
        session = TutorialState(self.path)
        self.assertTrue(session.should_offer())
        self.assertFalse(session.dismiss("skipped"))
        self.assertFalse(session.should_offer())
        self.assertTrue(TutorialState(self.path).should_offer())
        self.assertEqual(self.path.parent.read_text(encoding="utf-8"), "occupied")

    def test_invalid_outcome_leaves_first_run_available(self):
        state = TutorialState(self.path)
        with self.assertRaises(ValueError):
            state.dismiss("next")
        self.assertTrue(state.should_offer())
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    main()
