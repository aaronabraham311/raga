import base64
import io
import json
import re
import tempfile
import unittest
import wave
from pathlib import Path

from examples.make_review import make_review


class ReviewChecks(unittest.TestCase):
    def test_audio_is_embedded_and_cropped_with_source_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio, result, output = [
                root / name for name in ("audio.wav", "result.json", "review.html")
            ]
            with wave.open(str(audio), "wb") as wav:
                wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                wav.writeframes(b"\x01\x00" * 24000)
            result.write_text(
                json.dumps(
                    {
                        "excerpt": {"start": 1, "end": 2},
                        "segments": [
                            {
                                "start": 1,
                                "end": 2,
                                "chord": "C",
                                "similarity": 0.8,
                                "margin": 0.1,
                            }
                        ],
                    }
                )
            )
            make_review(result, audio, output)
            page = output.read_text()
            encoded = re.search(r'src="data:audio/wav;base64,([^"]+)"', page).group(1)
            with wave.open(io.BytesIO(base64.b64decode(encoded))) as wav:
                self.assertEqual(wav.getnframes(), 8000)
                self.assertEqual(wav.getframerate(), 8000)
                self.assertEqual(wav.readframes(1), b"\x01\x00")
            self.assertIn("const excerptStart = 1;", page)
            self.assertIn("audio.currentTime=time-excerptStart", page)
            self.assertNotIn('src="audio.wav"', page)
