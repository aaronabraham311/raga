import unittest

from raga.baseline import NOTES, estimate
from raga.bass import combine_scores
from test_baseline import tone_chord


class BassChecks(unittest.TestCase):
    def test_same_harmony_scores_different_bass(self):
        scores = {"C": 0.7, "Am": 0.7}
        c = dict.fromkeys(NOTES, 0.0)
        a = dict(c)
        c["C"], a["A"] = 1.0, 1.0
        self.assertGreater(
            combine_scores(scores, c)["C"], combine_scores(scores, c)["Am"]
        )
        self.assertGreater(
            combine_scores(scores, a)["Am"], combine_scores(scores, a)["C"]
        )
        self.assertEqual(combine_scores(scores, a, weight=0), scores)
        self.assertEqual(combine_scores(scores, dict.fromkeys(NOTES, 0.0)), scores)

    def test_octaves_are_separated_and_baseline_unchanged(self):
        for midi, present in ((33, True), (69, False)):
            with self.subTest(midi=midi):
                signal = tone_chord([midi], seconds=1)
                bass = []
                actual = estimate(signal, 11025, offset=30, bass_diagnostics=bass)
                self.assertEqual(actual, estimate(signal, 11025, offset=30))
                self.assertEqual([b["start"] for b in bass], [30, 30.5])
                # Interior-centered windows dominate these blocks; only low A
                # should contribute meaningful bass evidence.
                self.assertEqual(bass[-1]["bass_chroma_l2"]["A"] > 0.9, present)

    def test_silence_has_no_bass(self):
        bass = []
        self.assertEqual(
            estimate([0.0] * 11025, 11025, bass_diagnostics=bass)[0]["chord"], "N"
        )
        self.assertEqual([b["start"] for b in bass], [0, 0.5])
        self.assertTrue(all(b["low_energy"] for b in bass))
        self.assertTrue(all(not any(b["bass_chroma_l2"].values()) for b in bass))
