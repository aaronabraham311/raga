import math
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from examples import sparse_full


class SparseFullTests(unittest.TestCase):
    def make_wav(self, root, seconds, rate=100):
        path = Path(root) / "source.wav"
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(rate)
            stream.writeframes(b"\0\0" * round(seconds * rate))
        return path

    def test_overlap_trim_and_weighted_merge(self):
        calls = []

        def fake(model, path, start, duration):
            calls.append((start, duration))
            chord, margin = [("C", 0.1), ("C", 0.3), ("G", 0.8)][len(calls) - 1]
            return {
                "events": [{"start": 0.0, "end": duration, "chord": chord}],
                "review": {"events": [{"index": 0, "margin": margin}]},
            }

        with tempfile.TemporaryDirectory() as root:
            path = self.make_wav(root, 123.37)
            with (
                patch.object(sparse_full, "offline_model"),
                patch.object(sparse_full, "_predict_window", side_effect=fake),
            ):
                result = sparse_full.transcribe(path)
        self.assertEqual(calls, [(0.0, 55.0), (45.0, 60.0), (95.0, 28.37)])
        self.assertEqual(
            [(x["start"], x["end"], x["chord"]) for x in result],
            [(0.0, 100.0, "C"), (100.0, 123.37, "G")],
        )
        self.assertAlmostEqual(result[0]["margin"], 0.2)
        self.assertAlmostEqual(result[1]["margin"], 0.8)

    def test_short_final_core_uses_valid_context(self):
        calls = []

        def fake(model, path, start, duration):
            calls.append((start, duration))
            return {
                "events": [{"start": 0.0, "end": duration, "chord": "Am"}],
                "review": {"events": [{"index": 0, "margin": 0.2}]},
            }

        with tempfile.TemporaryDirectory() as root:
            path = self.make_wav(root, 50.1)
            with (
                patch.object(sparse_full, "offline_model"),
                patch.object(sparse_full, "_predict_window", side_effect=fake),
            ):
                result = sparse_full.transcribe(path)
        self.assertEqual(calls, [(0.0, 50.1), (45.0, 5.1)])
        self.assertEqual(result[0]["start"], 0.0)
        self.assertEqual(result[-1]["end"], 50.1)
        self.assertEqual(len(result), 1)

    def test_reject_short_audio_and_invalid_window(self):
        with tempfile.TemporaryDirectory() as root:
            short = self.make_wav(root, 3.99)
            with self.assertRaisesRegex(ValueError, "at least four"):
                sparse_full.transcribe(short)
            path = self.make_wav(root, 6.0)
            bad = {
                "events": [{"start": 0.0, "end": 6.0, "chord": "C"}],
                "review": {"events": [{"index": 0, "margin": math.nan}]},
            }
            with (
                patch.object(sparse_full, "offline_model"),
                patch.object(sparse_full, "_predict_window", return_value=bad),
            ):
                with self.assertRaisesRegex(ValueError, "invalid window"):
                    sparse_full.transcribe(path)
            bad["events"][0]["start"] = 0.5
            bad["review"]["events"][0]["margin"] = 0.1
            with (
                patch.object(sparse_full, "offline_model"),
                patch.object(sparse_full, "_predict_window", return_value=bad),
            ):
                with self.assertRaisesRegex(ValueError, "invalid window"):
                    sparse_full.transcribe(path)


if __name__ == "__main__":
    unittest.main()
