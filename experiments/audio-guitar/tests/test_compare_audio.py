import json
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from examples.compare_audio import (
    _chord,
    _notes,
    _shape,
    _strum_times,
    guide_pcm,
    render,
)
from examples.picked_guitar import OPEN


class CompareAudioChecks(unittest.TestCase):
    def test_guide_can_play_the_displayed_open_chord_shape(self):
        shapes = {"G": [3, 2, 0, 0, 0, 3]}
        self.assertEqual(
            _notes("G", shapes),
            [(0, 43), (1, 47), (2, 50), (3, 55), (4, 59), (5, 67)],
        )
        events = [{"start": 0, "end": 0.5, "chord": "G"}]
        audio = guide_pcm(4000, 8000, events, shapes=shapes)
        self.assertEqual(len(audio), 4000)
        self.assertGreater(np.ptp(audio), 100)
        with self.assertRaises(KeyError):
            guide_pcm(4000, 8000, events, shapes={})

    def make_source(self, path, frames=8000, rate=8000, value=0):
        samples = np.full(frames, value, dtype="<i2")
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(samples.tobytes())

    def test_output_is_mono_pcm_at_exact_source_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "source.wav", root / "guide.wav"
            self.make_source(source, frames=3701, rate=8000, value=12345)
            render(
                source,
                output,
                [
                    {"start": 0.0, "end": 0.18, "chord": "Cmaj7"},
                    {"start": 0.18, "end": 0.3, "chord": "N"},
                    {"start": 0.3, "end": 3701 / 8000, "chord": "F#m7"},
                ],
                chart={"first_bar": 0.1, "eighth_seconds": 0.25, "grouping": [3, 2, 2]},
            )
            with wave.open(str(output), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getframerate(), 8000)
                self.assertEqual(wav.getnframes(), 3701)
                rendered = np.frombuffer(wav.readframes(3701), dtype="<i2")
            self.assertGreater(np.ptp(rendered), 100)
            self.assertFalse(np.all(rendered == 12345))

    def test_rest_only_chart_is_silent_and_keeps_exact_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "source.wav", root / "guide.wav"
            self.make_source(source, frames=4410, rate=11025)
            render(source, output, [{"start": 0, "end": 0.4, "chord": ""}])
            with wave.open(str(output), "rb") as wav:
                data = wav.readframes(wav.getnframes())
                self.assertEqual(wav.getnframes(), 4410)
            self.assertFalse(any(data))

    def test_common_extensions_have_voicings_with_exact_chord_tones(self):
        for symbol in ("Cmaj7", "Am7", "D7", "Bm7b5", "G9", "G5", "C#5"):
            with self.subTest(symbol=symbol):
                shape = _shape(symbol)
                expected, _ = _chord(symbol)
                sounding = [
                    (OPEN[index] + fret) % 12
                    for index, fret in enumerate(shape)
                    if fret is not None
                ]
                self.assertEqual(set(sounding), expected)

    def test_all_bundled_chart_shapes_and_major_minor_roots_have_voicings(self):
        artifacts = Path(__file__).resolve().parents[1] / "artifacts"
        labels = set()
        for path in artifacts.glob("*-chart.json"):
            chart = json.loads(path.read_text())
            labels.update(chart.get("shapes", {}))
        roots = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
        labels.update(roots)
        labels.update(root + "m" for root in roots)
        for label in sorted(labels):
            with self.subTest(label=label):
                self.assertIsNotNone(_shape(label))

    def test_grouped_pulse_uses_first_bar_and_omits_nearby_double_triggers(self):
        events = [(0.0, 3.0, "C"), (3.0, 5.0, "G")]
        chart = {"first_bar": 0.1, "eighth_seconds": 0.25, "grouping": [3, 2, 2]}
        self.assertEqual(
            _strum_times(events, 5.0, chart),
            [0.0, 0.85, 1.35, 1.85, 2.6, 3.0, 3.6, 4.35, 4.85],
        )

    def test_quarter_bpm_fallback_and_no_chart_attack_changes_only(self):
        events = [(0.0, 3.0, "C"), (3.0, 5.0, "G")]
        self.assertEqual(_strum_times(events, 5.0, None), [0.0, 3.0])
        chart = {"first_bar": 0.0, "quarter_bpm": 120, "grouping": [2, 2, 2, 2]}
        self.assertEqual(
            _strum_times(events, 5.0, chart),
            [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5],
        )

    def test_unsupported_quality_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / "source.wav", root / "guide.wav"
            self.make_source(source)
            with self.assertRaisesRegex(ValueError, "Unsupported chord quality"):
                render(source, output, [{"start": 0, "end": 1, "chord": "C13"}])


if __name__ == "__main__":
    unittest.main()
