import io
import wave

from examples.compare_audio import guide_pcm

from runner.revision import mix_guide


def overlay(wav: bytes, events: list[dict]) -> bytes:
    """Play the candidate chart against its source without any reference pulse."""
    with wave.open(io.BytesIO(wav)) as source:
        samples = guide_pcm(source.getnframes(), source.getframerate(), events)
    return mix_guide(wav, samples)
