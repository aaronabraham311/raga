import importlib.util
import json
import unittest
from itertools import pairwise
from pathlib import Path

from examples.astra_timeline import arrangement

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"
SLUGS = ("flower", "kizhakku", "pavazha", "radhimaa", "sakhi")


@unittest.skipUnless(
    importlib.util.find_spec("numpy") and importlib.util.find_spec("scipy"),
    "Original arrangement grid requires the optional audio dependencies",
)
class AstraTimelineTests(unittest.TestCase):
    def test_all_five_charts_match_grid_and_frets(self):
        from examples.sakhi import expand

        for slug in SLUGS:
            with self.subTest(slug=slug):
                chart = json.loads((ARTIFACTS / f"{slug}-chart.json").read_text())
                duration = json.loads(
                    (ARTIFACTS / f"{slug}-baseline.json").read_text()
                )["excerpt"]["end"]
                bars = expand(chart)
                events, sections = arrangement(slug, duration)
                self.assertEqual(events[0]["start"], 0)
                self.assertEqual(events[-1]["end"], duration)
                self.assertTrue(
                    all(a["end"] == b["start"] for a, b in pairwise(events))
                )
                self.assertTrue(all(e["end"] > e["start"] for e in events))
                self.assertEqual(events[0]["chord"], "")
                self.assertEqual(events[0]["end"], chart["first_bar"])
                changes = [
                    c for bar in bars for c in bar["changes"] if c["time"] < duration
                ]
                actual = [e for e in events if e["chord"]]
                self.assertEqual(len(actual), len(changes))
                for event, change in zip(actual, changes, strict=True):
                    self.assertEqual(event["start"], change["time"])
                    self.assertEqual(event["chord"], change["chord"])
                    self.assertEqual(
                        event["shape"],
                        "—" if change["chord"] == "N" else change["shape"],
                    )
                    self.assertEqual(event["frets"], change["frets"] or "xxxxxx")
                    self.assertRegex(event["frets"], r"^[x0-9]{6}$")
                self.assertEqual(
                    [s["name"] for s in sections], [s[0] for s in chart["sections"]]
                )
                self.assertEqual(sections[0]["start"], chart["first_bar"])
                self.assertTrue(
                    all(a["end"] == b["start"] for a, b in pairwise(sections))
                )
                for section in sections:
                    self.assertTrue(0 <= section["start"] < section["end"] <= duration)
                    self.assertIn(section["start"], {e["start"] for e in events})
                chart_end = bars[-1]["start"] + sum(chart["grouping"]) * chart.get(
                    "eighth_seconds", 30 / chart["quarter_bpm"]
                )
                self.assertEqual(sections[-1]["end"], min(chart_end, duration))
                if chart_end < duration:
                    self.assertEqual(
                        events[-1],
                        dict(
                            start=chart_end,
                            end=duration,
                            chord="",
                            shape="—",
                            frets="xxxxxx",
                        ),
                    )

    def test_saved_timing_anchors_and_capo_names(self):
        events, _ = arrangement("kizhakku", 211)
        self.assertEqual(events[1]["chord"], "N")
        self.assertEqual(events[1]["shape"], "—")
        self.assertEqual(
            next(e for e in events if e["chord"] == "Am")["start"], 16.6825
        )
        events, _ = arrangement("sakhi", 195.5918)
        self.assertEqual(
            events[1],
            dict(start=1.026, end=2.93509, chord="Fm", shape="Em", frets="022000"),
        )
        self.assertEqual(events[-2]["start"], 191.66236)
        self.assertEqual(events[-2]["chord"], "Fm")
        self.assertEqual(events[-1]["chord"], "")

    def test_duration_clipping(self):
        events, sections = arrangement("radhimaa", 5)
        self.assertEqual(
            events, [dict(start=0.0, end=5.0, chord="", shape="—", frets="xxxxxx")]
        )
        self.assertEqual(sections, [])
        events, sections = arrangement("radhimaa", 12)
        self.assertEqual(
            events[-1],
            dict(start=11.724, end=12.0, chord="N", shape="—", frets="xxxxxx"),
        )
        self.assertEqual(
            sections, [dict(start=11.724, end=12.0, name="Opening voices")]
        )

    def test_invalid_duration_and_id(self):
        for duration in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                arrangement("flower", duration)
        with self.assertRaises(ValueError):
            arrangement("../flower", 20)


if __name__ == "__main__":
    unittest.main()
