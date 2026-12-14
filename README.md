# Project Raga

Turn song audio into **accurate, timestamped, playable guitar accompaniment**, especially for Malayalam songs whose arrangements are hard to find. Learn modern ML through building, with a tangible prototype by **January 9, 2027**.

## First deliverable

Proposed MVP: load local audio, estimate chord changes, and display timestamped chords with playable guitar voicings. Begin with a 20–30 second excerpt, then support a complete song. Include a small manually reviewed benchmark and repeatable evaluation.

Exact note-for-note transcription, full tablature, URL ingestion, source separation, training, and RL remain later possibilities. Validate the accompaniment scope through the first reviewed example.

## Resume

Open this folder in a session that reads `AGENTS.md`. Read:

1. [Context](docs/CONTEXT.md): goals, earlier proposals, open decisions, and provenance.
2. [Plan](docs/PLAN.md): milestones, Gantt chart, and completion criteria.
3. [Current state](docs/STATE.md): completed work, evidence, blockers, and next action.

If files are not loaded automatically, say: **“Read AGENTS.md in the Project Raga folder and resume from docs/STATE.md.”** These files provide continuity for sessions with folder access; they do not automatically load into unrelated chats.

## Working rhythm

Plan around roughly one hour per day: a brief checkpoint, a little relevant learning, most time building/evaluating, and a saved handoff. Aaron contributes hypotheses and musical judgment; the agent supports research, implementation, debugging, and records. Adjust this division together.

Reusable workflows are in `skills/`; routing is in `AGENTS.md`. A first local diagnostic baseline now runs. It has five user-reviewed timing constraints and two provisional accompaniment references on one clip; broader accuracy remains unmeasured.

## Run the first baseline

Python 3.12 was used; no Python packages are required. From this folder:

```sh
python3 -m raga path/to/audio.wav --start 0 --duration 30 --output artifacts/chords.json
python3 -m unittest discover -s tests -v
```

Input: 16-bit PCM WAV, mono or stereo. Output: merged major/minor chord guesses with absolute start/end seconds, template similarities, and runner-up margins. `N` means low energy. Scores are not calibrated probabilities. Half-second output blocks are coarse timing estimates. The baseline uses FFT peaks, octave-folded pitch energy, and 24 triad templates; it is not a pretrained model. No voicings or tablature yet.

MP3 input tries macOS `afconvert`. That converter failed on this machine. Today's fallback uses an existing local libmpg123 installation without copying it into this project:

```sh
python3 examples/decode_mp3.py \
  '/Users/aaronabraham/Downloads/Calvin Harris - Summer (Official Video).mp3' \
  artifacts/audio/summer.wav \
  --library /Applications/zoom.us.app/Contents/Frameworks/libmpg123_mac.bundle/Contents/MacOS/libmpg123_mac
python3 -m raga artifacts/audio/summer.wav --start 0 --duration 30 --output artifacts/summer-000-030.json
python3 -m examples.compare_smoothing
python3 examples/make_review.py artifacts/summer-000-030.json artifacts/audio/summer.wav artifacts/summer-review.html --smoothing artifacts/summer-smoothing-0.10.json
```

Open `artifacts/summer-review.html` for playback and clickable predictions. The page embeds only the reviewed WAV excerpt, so it needs no sibling audio file. The standalone HTML now contains audio; keep it local. Aaron has loaded the page and supplied a listening observation. Open directly in Safari/Chrome if the app viewer shows source text. Full audio and generated review HTML (which embeds audio) are ignored by Git. The generator and small JSON results are versioned; rebuild the HTML using the commands above.

See [day-one notes](docs/DAY_ONE.md) for results, limits, and the listening task.

## Experimental smoothing

Day two is complete: an opt-in bass-aware score experiment matched the existing
candidate on 6/9 partial timing checks and was not adopted. Reproduce with
`python3 -m examples.compare_bass`; see [experiment results](docs/BASS_EXPERIMENT.md).
The default CLI remains the original baseline. Next proposed comparison is one
locally runnable pretrained recognizer, after checking requirements and license.

`python3 -m examples.compare_smoothing` reruns the fixed 0.10 change-penalty experiment on the same 30-second excerpt. Results are in `artifacts/summer-smoothing-0.10.json`; user observations are in `artifacts/summer-review-observations.json`. `python3 -m examples.check_observations` checks the saved predictions against the latest partial annotations: original baseline meets 3/5 temporal constraints, fixed smoothing 5/5; results are in `artifacts/summer-temporal-checks.json`. Aaron reports D-major accompaniment fits 18–20s and Am fits 20–21s; these provisional references are recorded separately from timing constraints. Broader chord accuracy remains unknown. The default baseline is unchanged. The listening page now displays merged smoothed intervals beside the original guesses, with both current labels shown during playback. Regenerate the smoothing JSON first if starting from a fresh checkout; omit --smoothing for the original-only view.
