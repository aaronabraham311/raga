"""Check the Justice score independently of the local recording."""

import importlib.util
import json
import unittest
from pathlib import Path

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"

if importlib.util.find_spec("numpy") and importlib.util.find_spec("scipy"):
    from examples.flower import arrange
    from examples.picked_guitar import pitches
    from examples.sakhi import expand
    from examples.sakhi_tab import alpha_tex


@unittest.skipUnless(
    importlib.util.find_spec("numpy") and importlib.util.find_spec("scipy"),
    "Optional arrangement dependencies unavailable",
)
class FlowerTests(unittest.TestCase):
    def setUp(self):
        self.chart = json.loads((ARTIFACTS / "flower-chart.json").read_text())
        self.bars = expand(self.chart)

    def test_pitch_classes(self):
        expected = {
            "C#m7": {1, 4, 8, 11},
            "Bsus4": {11, 4, 6},
            "Amaj7": {9, 1, 4, 8},
            "F#sus2": {6, 8, 1},
            "F#": {6, 10, 1},
            "C#5": {1, 8},
            "B": {11, 3, 6},
            "C#7": {1, 5, 8, 11},
            "D#7": {3, 7, 1},  # omit fifth
            "G#m": {8, 11, 3},
            "D": {2, 6, 9},
            "G": {7, 11, 2},
            "Cmaj7": {0, 4, 7, 11},
        }
        for name, frets in self.chart["shapes"].values():
            self.assertEqual(
                {m % 12 for _, m in pitches(frets, self.chart["capo"])},
                expected[name],
                name,
            )

    def test_score(self):
        self.assertEqual(len(self.bars), 118)
        self.assertEqual(self.bars[18]["changes"][0]["chord"], "N")
        self.assertAlmostEqual(self.bars[34]["start"], 64.9249)
        self.assertAlmostEqual(self.bars[86]["start"], 163.97252)
        part = arrange(self.chart, self.bars, 224.932)
        for t, notes in part.strokes:
            bar = self.bars[round((t - self.chart["first_bar"]) * 126 / 30) // 8]
            change = next(
                c for c in reversed(bar["changes"]) if c["time"] <= t + 0.0001
            )
            self.assertTrue(set(notes) <= set(pitches(change["frets"], 2)))
        self.assertEqual(
            alpha_tex(self.chart, self.bars, part.strokes),
            (ARTIFACTS / "flower.atex").read_text(),
        )
