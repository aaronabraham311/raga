# Project Raga

Turn song audio into accurate, timestamped, playable guitar accompaniment, especially for Malayalam songs whose arrangements are hard to find. Target: a usable prototype by **January 9, 2027**.

## Repository layout

- [`experiments/audio-guitar/`](experiments/audio-guitar/README.md): the existing baseline, smoothing and bass experiments, song arrangements, local repertoire, tests, and results.
- [`docs/CONTEXT.md`](docs/CONTEXT.md): goals, decisions, proposals, and open questions.
- [`docs/PLAN.md`](docs/PLAN.md): milestones and completion criteria.
- [`docs/STATE.md`](docs/STATE.md): current handoff and next action.
- [`skills/`](skills/): project workflows; [`AGENTS.md`](AGENTS.md) explains session routing.

Future application code can be added alongside `experiments/` when its scope is established. The experimental code remains usable and is not yet a general audio-to-arrangement application.

## Run the existing experiment

From the repository root:

```sh
cd experiments/audio-guitar
python3 -m raga path/to/audio.wav --start 0 --duration 30 --output artifacts/chords.json
python3 -m unittest discover -s tests -v
```

The chord baseline uses standard Python. Song rendering has optional dependencies; see the [experiment README](experiments/audio-guitar/README.md) and [arrangement setup](experiments/audio-guitar/docs/SAKHI.md). The existing local virtual environment stays at `.venv/` in the repository root: from the experiment folder, use `../../.venv/bin/python`.

Open [the local repertoire](experiments/audio-guitar/index.html) in Chrome. Recordings and players that embed them stay local, so a fresh GitHub checkout requires rebuilding the players from matching local audio. Commands inside the experiment and its notes run from `experiments/audio-guitar/`.

## What goes to GitHub

[`.gitignore`](.gitignore) keeps environments, dependencies, caches, local secrets, recordings, model weights, embedded-audio players, scratch files, and generated PDF exports local. Source, tests, documentation, small JSON results/annotations, alphaTex, and Guitar Pro scores are retained. The HTML player template is source and remains versioned.

Ignoring a file does not remove it from Git if it was already tracked. Before committing, inspect `git status --short` and `git diff --cached --stat`. Keep new large or private data outside versioned source; extend the artifact rules when adding experiments.

## Resume work

Read `AGENTS.md`, then the context, plan, and state linked above. Plan around roughly one hour per day. Evaluate harmony, timing, and playability separately; training and full tablature are not MVP dependencies.
