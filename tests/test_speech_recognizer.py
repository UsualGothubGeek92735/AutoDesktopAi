import importlib.util
import unittest
from pathlib import Path


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "packaging"
    / "linux"
    / "speech_recognizer.py"
)
SPEC = importlib.util.spec_from_file_location("speech_recognizer", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"Could not load {MODULE_PATH}")
speech_recognizer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(speech_recognizer)


class WakePhraseTests(unittest.TestCase):
    def test_extracts_request_after_assistant_name(self):
        self.assertEqual(
            speech_recognizer.wake_request_text(
                "Hey, Nova! Open the browser.",
                "Nova",
            ),
            "open the browser",
        )

    def test_accepts_assistant_names_with_multiple_words(self):
        self.assertEqual(
            speech_recognizer.wake_request_text(
                "hey ai buddy what time is it",
                "AI Buddy",
            ),
            "what time is it",
        )

    def test_wake_phrase_without_request_returns_empty_text(self):
        self.assertEqual(
            speech_recognizer.wake_request_text("Hey Nova", "Nova"),
            "",
        )

    def test_rejects_nonmatching_or_nonleading_name(self):
        self.assertIsNone(
            speech_recognizer.wake_request_text("Hey assistant", "Nova")
        )
        self.assertIsNone(
            speech_recognizer.wake_request_text("Nova, hey", "Nova")
        )


if __name__ == "__main__":
    unittest.main()
