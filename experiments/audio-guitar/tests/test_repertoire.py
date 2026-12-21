import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from examples.repertoire import catalog

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


class RepertoireTests(unittest.TestCase):
    def test_discover_new_chart_without_player(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "artifacts").mkdir()
            (root / "artifacts/new-chart.json").write_text(
                json.dumps(
                    dict(title="New Song", artist="Test", capo=0, quarter_bpm=90)
                )
            )
            (root / "artifacts/new.gp").touch()
            (song,) = catalog(root)["songs"]
            self.assertEqual(song["gp"], "artifacts/new.gp")
            self.assertNotIn("player", song)
            self.assertNotIn("pdf", song)

    @unittest.skipUnless(
        importlib.util.find_spec("scipy"), "requires optional audio dependencies"
    )
    def test_kizhakku_score(self):
        from examples.picked_guitar import pitches
        from examples.sakhi import arrange, expand
        from examples.sakhi_tab import alpha_tex

        chart = json.loads((ARTIFACTS / "kizhakku-chart.json").read_text())
        bars = expand(chart)
        self.assertEqual(len(bars), 129)
        self.assertAlmostEqual(bars[10]["start"], 16.6825)
        self.assertAlmostEqual(bars[123]["start"], 201.89515)
        part = arrange(chart, bars, 211)
        self.assertEqual(part.strokes[0][0], bars[10]["start"])
        self.assertEqual(part.strokes[-1][0], bars[123]["start"])
        expected = {
            "Am": {9, 0, 4},
            "E": {4, 8, 11},
            "F": {5, 9, 0},
            "D": {2, 6, 9},
            "Dm": {2, 5, 9},
            "Bb": {10, 2, 5},
            "Gm": {7, 10, 2},
            "C": {0, 4, 7},
            "G": {7, 11, 2},
            "E7": {4, 8, 11, 2},
            "Asus2": {9, 11, 4},
        }
        for chord, frets in chart["shapes"].values():
            self.assertEqual(
                {m % 12 for _, m in pitches(frets, chart["capo"])}, expected[chord]
            )
        self.assertEqual(
            alpha_tex(chart, bars, part.strokes),
            (ARTIFACTS / "kizhakku.atex").read_text(),
        )
