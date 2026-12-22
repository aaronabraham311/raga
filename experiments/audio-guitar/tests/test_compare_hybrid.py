import unittest

from examples.compare_hybrid import matched, relative_symbol
from examples.compare_sparse import compare


def chart(*names):
    return [{"start": i, "end": i + 1, "chord": n} for i, n in enumerate(names)]


class HybridTests(unittest.TestCase):
    def test_shared_denominator(self):
        result = matched(
            chart("A", "Dm", "G", "N", "B7", "C"),
            offline=chart("Am", "D", "C", "C", "B", "N"),
            hybrid=chart("A", "Dm7", "N", "D", "B7", "C"),
        )
        self.assertEqual(result["seconds"], 3)
        self.assertAlmostEqual(result["offline"], 1 / 3)
        self.assertEqual(result["hybrid"], 1)
        self.assertIsNone(matched(chart("N"), hybrid=chart("C"))["hybrid"])

    def test_extension_and_bass(self):
        self.assertEqual(relative_symbol("Am7b5", 3), "F#m7b5")
        self.assertEqual(relative_symbol("Bb7/F", 1), "A7/E")
        self.assertEqual(relative_symbol("N", 2), "N")
        self.assertEqual(compare("Am7b5", "Am"), "other")
        self.assertEqual(compare("Bb7/F", "A#"), "match")
