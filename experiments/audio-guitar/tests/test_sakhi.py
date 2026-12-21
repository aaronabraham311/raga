"""Score checks use the saved chart, without access to Aaron's audio."""

import importlib.util
import json
import unittest
from pathlib import Path

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"

if importlib.util.find_spec("numpy") and importlib.util.find_spec("scipy"):
    from examples.picked_guitar import pitches
    from examples.sakhi import arrange, expand
    from examples.sakhi_tab import alpha_tex


@unittest.skipUnless(
    importlib.util.find_spec("numpy") and importlib.util.find_spec("scipy"),
    "Sakhi score checks need the optional NumPy and SciPy packages",
)
class SakhiTests(unittest.TestCase):
    def setUp(self):
        self.chart = json.loads((ARTIFACTS / "sakhi-chart.json").read_text())
        self.bars = expand(self.chart)

    def test_all_sounding_chords(self):
        # Pitch classes with C=0, independent of the fret encoding.
        expected = {
            "Fm": {5, 8, 0},
            "C7": {0, 4, 7, 10},
            "Bbm7": {10, 1, 5, 8},
            "Dbmaj7": {1, 5, 8, 0},
            "Cm7": {0, 3, 7, 10},
            "Eb": {3, 7, 10},
            "Ab": {8, 0, 3},
            "Absus4": {8, 1, 3},
            "Gm7": {7, 10, 2, 5},
        }
        self.assertEqual(len(self.chart["shapes"]), len(expected))
        for label, frets in self.chart["shapes"].values():
            self.assertEqual(
                {m % 12 for _, m in pitches(frets, self.chart["capo"])}, expected[label]
            )

    def test_timing_and_rests(self):
        self.assertEqual(len(self.bars), 100)
        self.assertAlmostEqual(self.bars[28]["changes"][1]["time"], 55.29873)
        self.assertAlmostEqual(self.bars[-1]["changes"][-1]["time"], 191.66236)
        self.assertEqual(
            [b["changes"][0]["chord"] for b in self.bars[42:44]], ["N", "N"]
        )
        self.chart["phrases"]["call"] = "Em+B7@8"
        with self.assertRaises(ValueError):
            expand(self.chart)

    def test_score_matches_attacks(self):
        guitar = arrange(self.chart, self.bars, 195.592)
        for t, notes in guitar.strokes:
            b = self.bars[round((t - self.chart["first_bar"]) * 110 / 30) // 7]
            c = next(c for c in reversed(b["changes"]) if c["time"] <= t + 0.0001)
            self.assertIsNotNone(c["frets"])
            self.assertTrue(set(notes) <= set(pitches(c["frets"], 1)))
        tex = alpha_tex(self.chart, self.bars, guitar.strokes)
        self.assertEqual(tex, (ARTIFACTS / "sakhi.atex").read_text())
        self.assertEqual(tex.count("|"), 99)
        self.assertIn('(0.6 2.5 2.4 0.3 0.2 0.1).4{d txt "Em"}', tex)
        self.assertIn("r.4{d} r.4 r.4", tex)
