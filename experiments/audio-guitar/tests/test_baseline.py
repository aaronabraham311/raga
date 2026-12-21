"""Signal-level checks; these do not measure performance on recorded music."""

import math
import unittest

from raga.baseline import estimate


def tone_chord(midis, seconds=2.0, rate=11025):
    return [
        sum(
            0.15 * math.sin(2 * math.pi * (440 * 2 ** ((m - 69) / 12)) * i / rate)
            for m in midis
        )
        for i in range(round(seconds * rate))
    ]


class SignalChecks(unittest.TestCase):
    def test_all_major_and_minor_triads(self):
        names = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
        for root, name in enumerate(names):
            for suffix, third in [("", 4), ("m", 3)]:
                with self.subTest(chord=name + suffix):
                    result = estimate(
                        tone_chord([48 + root, 48 + root + third, 55 + root]), 11025
                    )
                    self.assertTrue(
                        all(s["chord"] == name + suffix for s in result), result
                    )

    def test_silence_and_absolute_offset(self):
        result = estimate([0.0] * 11025, 11025, offset=12.5)
        self.assertEqual(
            [(s["start"], s["end"], s["chord"]) for s in result], [(12.5, 13.5, "N")]
        )

    def test_cd_rate_input(self):
        result = estimate(tone_chord([48, 52, 55], rate=44100), 44100)
        self.assertTrue(all(s["chord"] == "C" for s in result), result)

    def test_progression_and_boundaries(self):
        audio = sum(
            (
                tone_chord(notes)
                for notes in ([48, 52, 55], [43, 47, 50], [45, 48, 52], [41, 45, 48])
            ),
            [],
        )
        result = estimate(audio, 11025)
        self.assertEqual([s["chord"] for s in result], ["C", "G", "Am", "F"])
        self.assertEqual([s["start"] for s in result], [0, 2, 4, 6])
        self.assertEqual(result[-1]["end"], 8)


if __name__ == "__main__":
    unittest.main()
