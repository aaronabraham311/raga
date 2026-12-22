import base64
import json
import secrets
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[3]
SONGS = {
    "sakhi": "Santhatha Sakhiye",
    "kizhakku": "Kizhakku Pookkum",
    "pavazha": "Pavazha Malli",
    "radhimaa": "Radhimaa",
}
MODELS = ("carbon", "helium", "deep")


def mono(path):
    rate, raw = wavfile.read(path)
    if raw.dtype != np.int16:
        raise ValueError(f"Expected PCM16: {path}")
    samples = raw.astype(np.float32) / 32768
    if samples.ndim == 2:
        samples = samples.mean(axis=1)
    if rate != 22050:
        from math import gcd

        divisor = gcd(rate, 22050)
        samples = resample_poly(samples, 22050 // divisor, rate // divisor)
    return samples


def build(assets, finals, name="blind", models=MODELS, balanced=False):
    output = assets / name
    if output.exists():
        print("Existing listening set preserved.")
        return
    with tempfile.TemporaryDirectory(dir=assets) as tmp:
        stage = Path(tmp) / "blind"
        stage.mkdir()
        songs, key = [], {}
        random = secrets.SystemRandom()
        astra_first = (
            {
                model: set(random.sample(list(SONGS), len(SONGS) // 2))
                for model in models
            }
            if balanced
            else {}
        )
        for slug in SONGS:
            source = mono(assets / "audio" / f"{slug}.wav")
            backing = secrets.token_hex(12) + ".wav"
            guides = []
            for p in [
                assets / f"{slug}-guitar.wav",
                *(finals / m / f"{slug}.wav" for m in models),
            ]:
                x = mono(p)[: len(source)]
                x = np.pad(x, (0, len(source) - len(x)))
                rms = float(np.sqrt(np.mean(x * x)))
                if rms <= 0:
                    raise ValueError(f"Silent guide: {p}")
                guides.append(x / rms)
            scale = min(0.08, 0.94 / max(float(np.max(np.abs(x))) for x in guides))
            source_rms = float(np.sqrt(np.mean(source * source)))
            if not source_rms:
                raise ValueError(f"Silent backing: {slug}")
            guide_ratio = 10 ** (-2 / 20)
            source *= 1 / (source_rms * guide_ratio)
            scale = min(scale, 0.94 / float(np.max(np.abs(source))))
            wavfile.write(
                stage / backing, 22050, (source * scale * 32767).astype("int16")
            )
            rounds = []
            for i, model in enumerate(models, 1):
                pair = []
                for name, signal in (("Astra", guides[0]), (model, guides[i])):
                    token = secrets.token_hex(12) + ".wav"
                    wavfile.write(
                        stage / token, 22050, (signal * scale * 32767).astype("int16")
                    )
                    pair.append(token)
                    key[token] = name
                if balanced:
                    if slug not in astra_first[model]:
                        pair.reverse()
                else:
                    random.shuffle(pair)
                rounds.append(pair)
            songs.append(dict(title=SONGS[slug], backing=backing, rounds=rounds))
        (stage / "set.json").write_text(
            json.dumps(dict(id=secrets.token_hex(12), songs=songs))
        )
        (stage / "reveal.json").write_text(json.dumps(key))
        for path in list(stage.iterdir()):
            if path.suffix == ".json":
                payload = path.read_text()
            else:
                payload = json.dumps(
                    base64.b64encode(path.read_bytes()).decode("ascii")
                )
            path.with_suffix(path.suffix + ".js").write_text(
                "document.currentScript.payload=" + payload + ";"
            )
        stage.rename(output)


if __name__ == "__main__":
    build(
        *(
            map(Path, sys.argv[1:])
            if len(sys.argv) > 1
            else (
                ROOT / "experiments/audio-guitar/artifacts",
                ROOT / "runs/arrange/final",
            )
        )
    )
