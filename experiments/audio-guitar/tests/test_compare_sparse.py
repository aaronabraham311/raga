import unittest

from examples.compare_sparse import compare, merge, summarize, triad


def events(*entries):
    return [dict(start=a, end=b, chord=c, shape=c) for a, b, c in entries]


class CompareSparseTests(unittest.TestCase):
    def test_pitch_class_and_quality(self):
        self.assertEqual(compare("A#m", "Bbm7"), "match")
        self.assertEqual(compare("F#", "Gbmaj7"), "match")
        self.assertEqual(compare("C", "C7"), "match")
        self.assertEqual(compare("C", "Cm7"), "quality")
        self.assertEqual(compare("D", "G"), "root")
        self.assertEqual(compare("F", "Fsus4"), "other")
        self.assertEqual(compare("C", "G5"), "other")
        self.assertEqual(compare("N", "N"), "rest")
        self.assertEqual(compare("N", "C"), "one-rest")
        self.assertEqual(compare("N", ""), "outside")
        with self.assertRaises(ValueError):
            triad("??")

    def test_duration_and_boundaries(self):
        a = events((0, 2, "C"), (2, 3, "D"), (3, 4, "Am"), (4, 5, "N"))
        b = events(
            (0, 1, ""), (1, 2.25, "C7"), (2.25, 3, "D"), (3, 4, "A"), (4, 5, "N")
        )
        spans, s = summarize(a, b)
        self.assertEqual(sum(s["seconds"].values()), 5)
        self.assertEqual(len(spans), 6)
        self.assertEqual(s["eligible"], 3)
        self.assertAlmostEqual(s["agreement"], 1.75 / 3)
        self.assertEqual(s["timing"], 1)
        self.assertEqual(s["matched_changes"], 3)

    def test_no_comparable_chords_and_no_duplicate_changes(self):
        a = events((0, 1, "N"), (1, 2, "N"))
        b = events((0, 1, "Csus4"), (1, 2, "Csus4"))
        self.assertEqual(merge(a), events((0, 2, "N")))
        _, s = summarize(a, b)
        self.assertIsNone(s["agreement"])
        self.assertIsNone(s["timing"])
        with self.assertRaises(ValueError):
            summarize(a, events((0, 0.4, "C"), (1, 2, "G")))

    def test_one_change_cannot_match_twice(self):
        a = events((0, 1, "C"), (1, 2, "Dm"))
        b = events((0, 0.85, "C"), (0.85, 1.05, "F"), (1.05, 2, "Dm"))
        _, s = summarize(a, b)
        self.assertEqual(s["matched_changes"], 1)
        self.assertAlmostEqual(s["timing"], 2 / 3)
