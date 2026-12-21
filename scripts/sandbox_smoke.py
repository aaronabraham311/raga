import io
import json
import logging
import math
import os
import secrets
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
if {{p.name for p in clip.parent.iterdir()}} != {{'clip.wav'}}:
    raise RuntimeError('unexpected staged files')

if any(name in os.environ for name in (
    'RAGA_SMOKE_CONTROLLER_ONLY',
    'MODAL_TOKEN_ID', 'MODAL_TOKEN_SECRET', 'MODAL_ACCESS_TOKEN',
    'MODAL_IDENTITY_TOKEN', 'MODAL_IDENTITY_TOKEN_FILE',
    'OPENROUTER_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY',
    'GITHUB_TOKEN', 'GH_TOKEN',
    'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN',
)):
    raise RuntimeError('controller environment variable leaked into sandbox')
if any((Path.home() / path).exists() for path in (
    '.modal.toml', '.env', '.aws/credentials', '.config/gh/hosts.yml',
)):
    raise RuntimeError('credential file present in sandbox')

try:
    with socket.create_connection(('1.1.1.1', 443), timeout=3):
        raise RuntimeError('outbound TCP connection succeeded')
except OSError:
    pass

# Query the public DNS resolver for example.com (no private data).
query = bytes.fromhex('123401000001000000000000076578616d706c6503636f6d0000010001')
try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as dns:
        dns.settimeout(3)
        dns.sendto(query, ('1.1.1.1', 53))
        dns.recvfrom(512)
except OSError:
    pass
else:
    raise RuntimeError('outbound UDP DNS received a response')

rate, samples = wavfile.read(clip)
if rate != 8000 or len(samples) != rate:
    raise RuntimeError('unexpected audio input')
peak = np.argmax(np.abs(np.fft.rfft(samples)))
if peak != 440:
    raise RuntimeError('unexpected audio frequency')
Path({PROBE_PATH!r}).write_text(json.dumps({{
    'sample_rate': rate, 'peak_hz': int(peak), 'network_blocked': True,
    'udp_dns_blocked': True, 'credentials_absent': True,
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
    os.environ["RAGA_SMOKE_CONTROLLER_ONLY"] = secrets.token_hex(16)
    clip = synthetic_wav()
    with open_clip(ModalSandbox.create, clip) as first:
        if first.run("python", "-c", PROBE) != 0:
            raise RuntimeError("audio, credentials or network probe failed")
        if first.run("test", "-f", PROBE_PATH) != 0:
            raise RuntimeError("probe file disappeared within the attempt")
        probe = json.loads(first.read(PROBE_PATH, max_bytes=1024))
        if probe != {
            "sample_rate": 8000,
            "peak_hz": 440,
            "network_blocked": True,
            "udp_dns_blocked": True,
            "credentials_absent": True,
        }:
            raise RuntimeError("sandbox probe returned unexpected findings")
        print(json.dumps(probe))
        try:
            first.read(PROBE_PATH, max_bytes=1)
        except ValueError:
            pass
        else:
            raise RuntimeError("sandbox allowed an oversized file read")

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
