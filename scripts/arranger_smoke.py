import json
import secrets
from pathlib import Path

from runner.arranger import run_arrangement
from runner.arranger_batch import load_key
from scripts.sandbox_smoke import synthetic_wav


def main():
    load_key()
    codes = iter(
        [
            """import numpy as np
from scipy.io import wavfile
sr, audio = wavfile.read('song.wav')
assert sr == 8000 and len(audio) == 8000
saved = 42
listen('song.wav',0,1)
""",
            """assert saved == 42
import json, os, socket
assert 'OPENROUTER_API_KEY' not in os.environ
assert 'MODAL_TOKEN_SECRET' not in os.environ
try:
    socket.create_connection(('1.1.1.1',443),timeout=2)
except OSError:
    pass
else:
    raise RuntimeError('Network was not blocked')
from arrangement.free_render import render
events = [[i*.09,1,0,.05,.5] for i in range(10)]
render(events,1,'preview.wav')
open('part.json','w').write(json.dumps(dict(capo=0,guide='Synthetic validation only',events=events)))
listen('preview.wav',0,1)
""",
            "assert saved == 42\nsubmit('part.json')",
        ]
    )

    def request(prompt, packet, limit):
        assert limit == 16384 and "interpreter persists" in prompt
        if packet:
            assert packet.startswith(b"RIFF")
        return next(codes), "synthetic-no-inference"

    folder = Path("runs/new-songs") / ("modal-smoke-" + secrets.token_hex(4))
    result = run_arrangement(synthetic_wav(), "synthetic", folder, request)
    assert result["status"] == "complete" and result["actions"] == 3
    print(json.dumps(result))


if __name__ == "__main__":
    main()
