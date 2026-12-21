# Day one — December 13, 2026

## Observable outcome

Run a local 30-second audio excerpt through a reproducible chord baseline. The first build/evaluate cycle is complete: runnable output, a fixed smoothing comparison, five partial timing checks, and two user-reviewed accompaniment fits.

Aaron selected **Summer — Calvin Harris** and supplied a local MP3. The first 0–30 seconds were used as an assistant default. Original/decoded source hashes and provenance are in `artifacts/summer-manifest.json`. No audio was uploaded. Audio and third-party binaries are not included in Git.

## What to understand today

The pipeline is waveform → short-window frequency spectrum → twelve pitch-class energies (chroma) → similarity to major/minor triads → timed labels.

Chroma groups notes by pitch class across octaves: C2, C3, and C4 contribute to C. A C-major template selects C, E, and G; C minor selects C, D-sharp/E-flat, and G. This representation discards octave and instrument identity. It cannot determine guitar string/fret positions. Bass, vocal melody, overtones, and other sounds can confuse the template match.

The gap between the best and runner-up templates indicates ambiguity within this candidate set, not probability of being right. A confidently ranked candidate can still be wrong. `N` currently detects low energy only; nonmusical sound can still receive a chord label.

## Checks and observed output

- Python 3.12.0 on arm64 macOS. Package installation failed because the shell could not resolve/reach the package server; no librosa was installed. An unused `.venv` is ignored by Git.
- macOS `afconvert` failed with `ExtAudioFileSetProperty ('cfmt') failed ('fmt?')`. Existing Zoom libmpg123 decoded the MP3 to 44.1 kHz stereo PCM WAV successfully. This fallback is machine-specific; production packaging remains unresolved.
- `python3 -m unittest discover -s tests -v`: **4 tests passed**, including all 24 isolated major/minor sine triads, a 44.1 kHz input, silence with absolute offset, and C–G–Am–F progression boundaries. Synthetic test data is generated in code, not a held-out benchmark.
- Real-song command in README completed in **4.61 seconds**, including WAV loading and analysis; excluding earlier MP3 decode. Output: **46 merged segments in 30 seconds**. This frequent label switching and small margins warrant review; neither accuracy nor a correct progression has been established.
- JSON and local HTML review artifacts generated. Following Aaron’s unsupported-source report, the review generator now embeds only the audio excerpt instead of referencing a sibling WAV. A fifth regression test verifies embedded PCM content, crop duration, and nonzero source timestamp conversion. All five tests pass. Actual browser playback awaits user verification.

No manually checked reference, chord accuracy, timing error, or playability result exists yet. Do not equate synthetic checks with performance on recorded songs. No numeric quality target is selected.

## Five-minute listening task

Open `artifacts/summer-review.html` and review 20–30 seconds first. Click timestamps to compare predictions with the audio. Listen for repeated harmony and whether changes happen where the labels change. If you have a guitar handy, try only the chords you can identify confidently; unfamiliar shapes need not block listening.

Record one clear disagreement with an approximate time, or mark a section uncertain. We will turn that into a manually reviewed reference rather than treating internet chord sheets or these predictions as ground truth. Chord identity, boundary timing, and ease of playing will be assessed separately.

## Next experiment (proposal)

After the listening review, fix a short reference excerpt, inspect the errors, and choose at most one better baseline or smoothing experiment. No training or RL work is justified by today's results alone.

## Primary references inspected

These informed representation and decoder choices; the baseline implements its own FFT/template pipeline and does not call librosa.

- https://librosa.org/doc/0.11.0/generated/librosa.feature.chroma_stft.html
- https://librosa.org/doc/0.11.0/auto_examples/plot_chroma.html
- https://www.mpg123.org/api/group__mpg123__input.shtml
- https://www.mpg123.org/api/group__mpg123__output.shtml
- https://www.mpg123.org/api/group__mpg123__enc.shtml

## End-of-session checkpoint

- The fixed 0.10 transition penalty meets 5/5 user timing observations; the original baseline meets 3/5. These are partial constraints on one excerpt, not broad accuracy estimates.
- Aaron reports D major fits 18–20s and Am fits 20–21s on guitar. Saved prompted accompaniment references are provisional, separate from timing checks.
- Eight tests pass. The listening page compares original/smoothed results; its audio-embedded HTML, source audio, environment, and caches are ignored by Git. Code, small JSON outputs, annotations and documentation form the checkpoint.
- Local Git staging is blocked by .git/index.lock write permissions. The configured GitHub origin returns 404 through the connected GitHub account. No new commit or remote push completed in this session.
- Next session: second short clip with unchanged settings, preserving this example for comparison.
