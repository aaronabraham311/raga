import itertools
import unittest

from raga.smoothing import decode


class SequenceChecks(unittest.TestCase):
    def test_matches_exhaustive_sequence_objective(self):
        scores = [{'C': .8, 'Am': .7}, {'C': .75, 'Am': .78}, {'C': .85, 'Am': .2},
                  {'C': .3, 'Am': .9}, {'C': .3, 'Am': .9}]
        penalty = .1
        def objective(path):
            return sum(row[label] for row, label in zip(scores, path, strict=True)) - penalty * sum(
                a != b for a, b in itertools.pairwise(path))
        result = decode(scores, penalty)
        candidates = itertools.product(('C', 'Am'), repeat=len(scores))
        self.assertAlmostEqual(objective(result), max(map(objective, candidates)))
        self.assertEqual(result, ['C', 'C', 'C', 'Am', 'Am'])

    def test_zero_penalty_matches_independent_winners(self):
        scores = [{'C': .9, 'Am': .8}, {'C': .7, 'Am': .8}]
        self.assertEqual(decode(scores, 0), ['C', 'Am'])

    def test_invalid_penalty(self):
        with self.assertRaises(ValueError):
            decode([{'C': .5}], -1)
