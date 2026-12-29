# Audio-to-guitar experiments

Historical generic analysis tools. For the current Studio application, setup and product scope, see the [project README](../../README.md).

## Run the baseline

Run from `experiments/audio-guitar/` with a local WAV you have permission to process:

```sh
mkdir -p artifacts
../../.venv/bin/python -m raga path/to/audio.wav --start 0 --duration 30 --output artifacts/chords.json
../../.venv/bin/python -m unittest discover -s tests -v
```

The baseline estimates major/minor triads in half-second blocks. Its similarity scores are not calibrated probabilities. It does not generate guitar voicings or tablature.

For a local listening page:

```sh
../../.venv/bin/python -m examples.make_review artifacts/chords.json path/to/audio.wav artifacts/review.html
```

The page embeds the selected audio excerpt. Keep it private unless you have permission to redistribute that recording. Local audio, analysis results and generated listening pages belong outside contributions.

The [historical repertoire](index.html) starts empty. Song-specific arrangements, notation, analysis artifacts and regeneration examples are no longer included in this checkout. Git history and historical PR attachments are separate publication-review surfaces.
