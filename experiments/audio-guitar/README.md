# Audio-to-guitar experiments

Turn song audio into **accurate, timestamped, playable guitar accompaniment**, especially for Malayalam songs whose arrangements are hard to find. Learn modern ML through building, with a tangible prototype by **January 9, 2027**.

## [Open the guitar repertoire](index.html)

Open index.html in Chrome directly. Search by song, artist or film. Select Open player, then use Repertoire to return. The full charts have PDFs and Guitar Pro downloads. Summer has only short listening studies. The embedded players contain recordings and stay local.

For [Kizhakku Pookkum](artifacts/kizhakku-review.html), use standard tuning without a capo. Count 1 2 3 · 4 5 · 6 7. Enter on Am at 0:16.68. Try the first refrain at 0:42.90 at 0.75×. [PDF](output/pdf/Kizhakku-Pookkum.pdf) · [Guitar Pro](artifacts/kizhakku.gp).

For [Radhimaa](artifacts/radhimaa-review.html), use standard tuning and capo 3. The player opens on Vocal melody. Try Play hook at 0:43 with Guitar only. Switch to Accompaniment for the backing. [Melody GP](artifacts/radhimaa-lead.gp) · [PDF](output/pdf/Radhimaa.pdf) · [Guitar Pro](artifacts/radhimaa.gp).

For [Pavazha Malli](artifacts/pavazha-review.html), use standard tuning and capo 2. Try the hook at 1:46 at 0.75× with Em, D, Cmaj7 and D. [PDF](output/pdf/Pavazha-Malli.pdf) · [Guitar Pro](artifacts/pavazha.gp).

### Add a song

1. Save the reviewed arrangement as `artifacts/<slug>-chart.json` using a lowercase hyphenated ID. Follow the Kizhakku chart for a 7/8 example. Record the title, artist or film, source, key, tuning, capo, meter, tempo and sections.
2. Render the matching `<slug>-review.html`, `<slug>.gp` and `<slug>.atex`. Save the printed Letter chart under `output/pdf/` with spaces in the title replaced by hyphens. The full `<slug>-baseline.json` supplies the duration.
3. Run `python3 -m examples.repertoire` and reload the site. This refreshes repertoire/library.js using available local files. Repeat after rebuilding ignored players on another machine. No server required.

To regenerate Kizhakku, use the [Sakhi dependencies](docs/SAKHI.md) and the matching 44.1 kHz stereo PCM16 file at `artifacts/audio/kizhakku.wav`. Run `../../.venv/bin/python -m examples.kizhakku` with the stored baseline. The renderer checks the recording hash. New recordings need their own arrangement.

## Play Flower In A Hurricane

Open [the interactive tab](artifacts/flower-review.html) in Chrome. Standard tuning, capo 2. Choose Vocal hook at 1:04 and try 0.75×. [One-page chart](output/pdf/Flower-In-A-Hurricane.pdf) · [Guitar Pro](artifacts/flower.gp). This is an arranged accompaniment. The song and player stay local.

## Play Santhatha Sakhiye

Open [the local interactive tab](artifacts/sakhi-review.html) in Chrome. Use standard tuning and capo 1. Click a fret to start, loop a bar or a section, slow down, or switch to the chord chart. The [one-page chart](output/pdf/Santhatha-Sakhiye.pdf) and [Guitar Pro file](artifacts/sakhi.gp) are independent of the local player.

This is a song-specific accompaniment arranged by ear and spectral analysis. The default estimator still produces timed triads. See [how to rebuild the player](docs/SAKHI.md) from the matching local recording. Audio and the standalone HTML are ignored by Git.

## First deliverable

Proposed MVP: load local audio, estimate chord changes, and display timestamped chords with playable guitar voicings. Begin with a 20–30 second excerpt, then support a complete song. Include a small manually reviewed benchmark and repeatable evaluation.

Exact note-for-note transcription, full tablature, URL ingestion, source separation, training, and RL remain later possibilities. Validate the accompaniment scope through the first reviewed example.

## Project context

The project [README](../../README.md), [context](../../docs/CONTEXT.md), [plan](../../docs/PLAN.md), and [current handoff](../../docs/STATE.md) remain at the repository root. Historical session details are in [the session log](docs/SESSION_LOG.md).

## Working rhythm

Plan around roughly one hour per day: a brief checkpoint, a little relevant learning, most time building/evaluating, and a saved handoff. Aaron contributes hypotheses and musical judgment; the agent supports research, implementation, debugging, and records. Adjust this division together.

Reusable workflows are in `../../skills/`; routing is in `../../AGENTS.md`. A first local diagnostic baseline now runs. It has five user-reviewed timing constraints and two provisional accompaniment references on one clip; broader accuracy remains unmeasured.

## Run the first baseline

Python 3.12 was used; no Python packages are required. Run all commands below from `experiments/audio-guitar/` (use `cd experiments/audio-guitar` from the repository root):

```sh
python3 -m raga path/to/audio.wav --start 0 --duration 30 --output artifacts/chords.json
python3 -m unittest discover -s tests -v
```

Input: 16-bit PCM WAV, mono or stereo. Output: merged major/minor chord guesses with absolute start/end seconds, template similarities, and runner-up margins. `N` means low energy. Scores are not calibrated probabilities. Half-second output blocks are coarse timing estimates. The baseline uses FFT peaks, octave-folded pitch energy, and 24 triad templates; it is not a pretrained model. The baseline alone does not generate voicings or tab.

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
