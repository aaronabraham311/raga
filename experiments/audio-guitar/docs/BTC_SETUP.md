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

## Sources

- https://github.com/jayg996/BTC-ISMIR19
- https://github.com/jayg996/BTC-ISMIR19/blob/master/test.py
- https://github.com/jayg996/BTC-ISMIR19/blob/master/run_config.yaml
