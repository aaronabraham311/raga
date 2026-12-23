import io
import math
import sys
import wave
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly


def listening_excerpt(raw: bytes, duration: float, start: float, end: float) -> bytes:
    if not 0 <= start < end <= duration or end - start > 25:
        raise ValueError("invalid listening interval")
    with wave.open(io.BytesIO(raw), "rb") as source:
        rate = source.getframerate()
        width = source.getsampwidth()
        if width not in (1, 2, 3, 4) or source.getnchannels() not in (1, 2):
            raise ValueError("listening WAV must be mono or stereo integer PCM")
        first, last = round(start * rate), round(end * rate)
        if source.getnframes() != round(duration * rate) or first >= last:
            raise ValueError("listening WAV must preserve the full clip timeline")
        source.setpos(first)
        pcm = source.readframes(last - first)
        channels = source.getnchannels()
        if len(pcm) != (last - first) * channels * width:
            raise ValueError("truncated listening WAV")
    if width == 1:
        decoded = (np.frombuffer(pcm, dtype=np.uint8).astype(float) - 128) * 256
    elif width == 3:
        octets = np.frombuffer(pcm, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        packed = octets[:, 0] | octets[:, 1] << 8 | octets[:, 2] << 16
        decoded = ((packed ^ 0x800000) - 0x800000) / 256
    else:
        decoded = np.frombuffer(pcm, dtype="<i" + str(width)).astype(float) / (
            2 ** (8 * (width - 2))
        )
    samples = decoded.reshape(-1, channels).mean(axis=1)
    target_rate = min(rate, 16000)
    if target_rate != rate:
        divisor = math.gcd(rate, target_rate)
        samples = resample_poly(samples, target_rate // divisor, rate // divisor)
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setparams((1, 2, target_rate, 0, "NONE", "not compressed"))
        target.writeframes(
            np.clip(np.rint(samples), -32768, 32767).astype("<i2").tobytes()
        )
    return output.getvalue()


if __name__ == "__main__":
    source, destination, duration, start, end = sys.argv[1:]
    raw = Path(source).read_bytes()
    Path(destination).write_bytes(
        listening_excerpt(raw, float(duration), float(start), float(end))
    )
