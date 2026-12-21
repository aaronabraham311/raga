import importlib.util
import json
import unittest
from pathlib import Path

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


@unittest.skipUnless(
    importlib.util.find_spec("scipy"), "requires optional audio dependencies"
)
class LeadTests(unittest.TestCase):
    def test_lead_and_backing_share_bar_boundaries(self):
        from examples.picked_guitar import OPEN
        from examples.radhimaa_lead import LINES, NOTES, beats
        from examples.sakhi import expand

        chart = json.loads((ARTIFACTS / "radhimaa-chart.json").read_text())
        bars = expand(chart)
        self.assertEqual(len(LINES), len(bars))
        for i, line in enumerate(LINES):
            slots = sum(n for _, n in beats(line))
            self.assertEqual(slots, 24)
            if i + 1 < len(bars):
                self.assertAlmostEqual(
                    bars[i]["start"] + slots * 10 / chart["quarter_bpm"],
                    bars[i + 1]["start"],
                    places=4,
                )
        hook = next(
            i for i, b in enumerate(bars) if b["section"] == chart["hook_section"]
        )
        self.assertAlmostEqual(bars[hook]["start"], 43.489, places=3)
        attacks = []
        for symbol, length in beats(LINES[hook]):
            if symbol != "-":
                string, fret = NOTES[symbol]
                attacks.append((OPEN[6 - string] + chart["capo"] + fret, length))
        self.assertEqual(attacks[:5], [(50, 1), (55, 1), (55, 2), (57, 1), (55, 1)])
