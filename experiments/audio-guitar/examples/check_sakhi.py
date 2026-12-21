"""Same-recording diagnostics only. No annotated chord or beat truth here."""

import json
import platform
import re
from hashlib import sha256

import numpy as np
from scipy.io import wavfile

from .sakhi import CHART, ROOT, expand


def root(chord):
    if chord == "N":
        return None
    name = re.match(r"[A-G][b#]?", chord).group()
    natural = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    return (natural[name[0]] + name.count("#") - name.count("b")) % 12


def main():
    chart = json.loads(CHART.read_text())
    baseline = json.loads((ROOT / "sakhi-baseline.json").read_text())
    path = ROOT / "audio/sakhi.wav"
    assert sha256(path.read_bytes()).hexdigest() == baseline["source"]["sha256"]
    sr, data = wavfile.read(path)
    x = data.mean(axis=1) / 32768
    step = 30 / chart["quarter_bpm"]
    bars = expand(chart)
    result = dict(
        machine=platform.machine(),
        python=platform.python_version(),
        chart_sha256=sha256(CHART.read_bytes()).hexdigest(),
        source=baseline["source"],
        metric="Dominant 38-100 Hz pitch class at eighth-note centers vs chord root only. "
        "The arrangement used bass information. No ground truth or accuracy score.",
        method="0.36 s mono Hann window, 0.5 Hz bins, amplitude >= 0.03, A4=440 Hz, "
        "one count per retained center, including percussion and bass slides.",
        groups={},
    )
    window = np.hanning(round(sr * 0.36))
    for bar in bars:
        name = chart["sections"][bar["section"]][0]
        stats = result["groups"].setdefault(
            name, dict(pulses=0, retained=0, baseline=0, arrangement=0)
        )
        for k in range(7):
            t = bar["start"] + step * (k + 0.5)
            i = round(t * sr) - len(window) // 2
            sp = abs(np.fft.rfft(x[i : i + len(window)] * window, 2 * sr))[76:201]
            stats["pulses"] += 1
            if 2 * max(sp) / window.sum() < 0.03:
                continue
            freq = (np.argmax(sp) + 76) / 2
            pitch = int(round(69 + 12 * np.log2(freq / 440))) % 12
            raw = next(c for c in baseline["segments"] if c["start"] <= t < c["end"])
            shape = next(c for c in reversed(bar["changes"]) if c["time"] <= t)
            stats["retained"] += 1
            stats["baseline"] += int(pitch == root(raw["chord"]))
            stats["arrangement"] += int(pitch == root(shape["chord"]))
    result["total"] = {k: sum(r[k] for r in result["groups"].values()) for k in stats}
    (ROOT / "sakhi-checks.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result["total"], result["groups"])


if __name__ == "__main__":
    main()
