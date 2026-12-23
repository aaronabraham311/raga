import argparse
import math
import struct
import tempfile
import wave
from pathlib import Path

from runner.arrangement.performance import publish_result
from studio.store import Library


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import a synthetic offline player fixture"
    )
    parser.add_argument("--data-dir", type=Path, required=True)
    arguments = parser.parse_args()
    library = Library(arguments.data_dir)
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "source.wav"
        with wave.open(str(source), "wb") as stream:
            stream.setparams((1, 2, 22050, 22050, "NONE", "not compressed"))
            stream.writeframes(
                b"".join(
                    struct.pack(
                        "<h", round(4000 * math.sin(2 * math.pi * 220 * n / 22050))
                    )
                    for n in range(22050)
                )
            )
        bundle = Path(temporary) / "song_version"
        publish_result(
            b'{"guide": "Synthetic offline fixture", "events": [[0.1, 1, 0, 0.3, 0.5]], "measures": [{"start": 0, "end": 1, "numerator": 4, "denominator": 4}]}',
            1,
            bundle,
        )
        receipt = library.import_song_version(
            source, bundle, "Synthetic offline fixture"
        )
    print(receipt.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
