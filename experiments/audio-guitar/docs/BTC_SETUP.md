# BTC feasibility and next run

Inspected December 13, 2026 (America/New_York). No BTC inference has run.
The prior-chat reader failed; project handoff and MODEL_CANDIDATES supplied
continuity. Official inference code was inspected through web retrieval.

## Current blockers

- Git reads work; `git add README.md` fails creating `.git/index.lock` with
  `Operation not permitted`. The session profile explicitly makes `.git`
  read-only. A successful `git update-index --refresh` was not a write test.
  Day-two work is already committed at `8ae482f`; remote sync unverified.
- Shell `git ls-remote https://github.com/jayg996/BTC-ISMIR19.git HEAD` fails
  resolving github.com. Downloads/installations cannot proceed here.
- Python 3.12 / arm64 is present; the existing `.venv` has pip only.
- Checkpoint availability and separate checkpoint terms remain unverified:
  the browser retrieval of the test directory failed. No model downloaded.

Use a session whose effective permissions allow repository metadata writes
and outbound package/repository downloads. Validate with an actual staging
command and `git ls-remote` before retrying setup. Those are two independent
permissions; filesystem ownership changes will not fix this profile.

## Proposed local setup (not executed)

Keep a BTC checkout and environment outside versioned Raga source, for example
under `/tmp/raga-btc/`. Clone the official repository, record its commit, and
verify that `test/btc_model.pt` is present and is actual checkpoint bytes.
If absent, resolve its official distribution before continuing. Record its
SHA-256 and any checkpoint-specific terms; repository MIT code licensing
does not establish separately distributed weight terms.

Create a separate Python environment. The authors list torch, numpy, pandas,
pyrubberband, librosa, PyYAML, mir_eval and pretty_midi. Resolve compatible
versions for this arm64/Python combination; no working dependency lock exists
yet. Start on CPU. Avoid installing the obsolete minimum versions blindly.
Inspect imported utilities before deciding which training-only packages can
be omitted.

Review compatibility failures against the actual checkout: checkpoint device
mapping on CPU, current torch checkpoint loading, YAML loading, and old
NumPy/librosa APIs. These are inspection targets, not observed BTC failures.
Preserve preprocessing/model/decoding behavior when making compatibility fixes.

## Prepared input and inference

Two local PCM WAV crops exist, each verified as exactly 30 seconds:

- `artifacts/audio/btc-input/summer-000-030.wav`
- `artifacts/audio/btc-input/summer-030-060.wav`

They preserve the source WAV rate/channels; let BTC do its own preprocessing.
They are ignored by Git. No audio uploads are needed.

After setup, run from the BTC checkout (because config/checkpoint paths are
relative to the working directory), substituting the environment path:

```sh
/tmp/raga-btc/venv/bin/python test.py \
  --audio_dir /Users/aaronabraham/code/aaronabraham311/raga/experiments/audio-guitar/artifacts/audio/btc-input \
  --save_dir /Users/aaronabraham/code/aaronabraham311/raga/experiments/audio-guitar/artifacts/btc \
  --voca False
```

Create the output directory first. Explicit `--voca False` matters: the inspected
script defaults to the large vocabulary despite the README's stated default.
The major/minor branch expects `./test/btc_model.pt`, including normalization
statistics and model state. It selects CUDA when available and CPU otherwise.
Config uses 22,050 Hz, 144 CQT bins, 24 bins/octave, a 2,048-sample hop and
108-frame model windows. CPU compatibility is still untested on this machine.

## Acceptance checks after inference

Record checkout revision, dependency versions, checkpoint hash, patches and
per-crop runtime. Validate lab coverage, final endpoint, finite/increasing
timestamps and label vocabulary before adapting outputs. Retain native labels
and times; add 30 seconds to the second crop for project comparisons. Apply
no extra smoothing. Compare the nine saved timing checks at the existing
0.25-second tolerance and the two D/Am accompaniment references separately.
These are development checks, not broad accuracy or playability evidence.

## Sources

- https://github.com/jayg996/BTC-ISMIR19
- https://github.com/jayg996/BTC-ISMIR19/blob/master/test.py
- https://github.com/jayg996/BTC-ISMIR19/blob/master/run_config.yaml
