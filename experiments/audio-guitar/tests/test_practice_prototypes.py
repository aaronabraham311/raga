import json
import unittest
from pathlib import Path

from examples.practice_prototypes import tab_rows
from examples.sakhi import expand

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


class PracticePrototypeTests(unittest.TestCase):
    def test_bar_alignment(self):
        for path in sorted(ARTIFACTS.glob("*-chart.json")):
            chart = json.loads(path.read_text())
            score = path.with_name(path.name.replace("-chart.json", ".atex"))
            with self.subTest(song=score.stem):
                rows = tab_rows(score.read_text(), 2 * sum(chart["grouping"]))
                self.assertEqual(len(rows), len(expand(chart)))
                for row in rows:
                    self.assertEqual(row[0][0], 0)
                    for _, strings in row:
                        self.assertRegex(strings, "^[0-9-]{6}$")

    def test_sakhi_first_bar_high_string_first(self):
        rows = tab_rows((ARTIFACTS / "sakhi.atex").read_text(), 14)
        self.assertEqual(rows[0], [[0, "000220"], [6, "000---"], [10, "---22-"]])

    def test_triplet_melody_matches_accompaniment_length(self):
        lead = tab_rows((ARTIFACTS / "radhimaa-lead.atex").read_text(), 24)
        guitar = tab_rows((ARTIFACTS / "radhimaa.atex").read_text(), 16)
        self.assertEqual(len(lead), len(guitar))
        self.assertEqual(lead[0], [[i, "------"] for i in (0, 6, 12, 18)])
        self.assertEqual(lead[1][0], [0, "--0---"])

    def test_incomplete_bar_rejected(self):
        with self.assertRaises(ValueError):
            tab_rows("0.6.4 2.5.4 |", 14)
