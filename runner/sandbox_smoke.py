import io
import json
import logging
import math
import struct
import wave

from runner.modal_sandbox import ModalSandbox
from runner.sandbox import CLIP_PATH, open_clip

PROBE_PATH = "/tmp/raga/probe.json"

PROBE = f"""
import json
import os
import socket
from pathlib import Path

import numpy as np
from scipy.io import wavfile

clip = Path({CLIP_PATH!r})
assert {{p.name for p in clip.parent.iterdir()}} == {{'clip.wav'}}
assert not any(name in os.environ for name in (
    'MODAL_TOKEN_ID', 'MODAL_TOKEN_SECRET', 'MODAL_ACCESS_TOKEN',
    'MODAL_IDENTITY_TOKEN', 'MODAL_IDENTITY_TOKEN_FILE',
    'OPENAI_API_KEY', 'ANTHROPIC_API_KEY',
))
try:
    with socket.create_connection(('1.1.1.1', 443), timeout=3):
        raise AssertionError('outbound connection succeeded')
except OSError:
    pass

rate, samples = wavfile.read(clip)
assert rate == 8000 and len(samples) == rate
peak = np.argmax(np.abs(np.fft.rfft(samples)))
assert peak == 440
Path({PROBE_PATH!r}).write_text(json.dumps({{
    'sample_rate': rate, 'peak_hz': int(peak), 'network_blocked': True,
}}))
"""


def synthetic_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        wav.writeframes(
            b"".join(
                struct.pack("<h", int(10000 * math.sin(2 * math.pi * 440 * i / 8000)))
                for i in range(8000)
            )
        )
    return buffer.getvalue()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    clip = synthetic_wav()
    with open_clip(ModalSandbox.create, clip) as first:
        if first.run("python", "-c", PROBE) != 0:
            raise RuntimeError("audio, credentials or network probe failed")
        if first.run("test", "-f", PROBE_PATH) != 0:
            raise RuntimeError("probe file disappeared within the attempt")
        probe = json.loads(first.read(PROBE_PATH, max_bytes=1024))
        print(json.dumps(probe))

    with open_clip(ModalSandbox.create, clip) as second:
        if first.sandbox_id == second.sandbox_id:
            raise RuntimeError("sandbox reused across attempts")
        if second.run("test", "!", "-e", PROBE_PATH) != 0:
            raise RuntimeError("probe file persisted across attempts")
        if second.run("test", "-f", CLIP_PATH) != 0:
            raise RuntimeError("fresh clip was not staged")

    print("Sandbox smoke test passed")


if __name__ == "__main__":
    main()
