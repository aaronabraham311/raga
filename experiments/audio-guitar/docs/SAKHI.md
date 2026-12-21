# Santhatha Sakhiye practice arrangement

[Source selected by Aaron](https://www.youtube.com/watch?v=5ZhgFwAznBs) · Sahasam · 195.592 s of local audio. The download metadata of the MP3 contained the exact video ID. The player follows that decoded file. Web retrieval could not play the link and the timing of another upload could differ. Keep the recording, practice mixes and embedded page local.

## Play

Open `artifacts/sakhi-review.html` in Chrome. Select the verse at 0:39, set 0.75× and choose Loop section. Use Guitar only to learn the picking, Song + guitar to compare and Song only to play along. Click any note to start there. First guess switches to the raw 30-second strum comparison, with concert labels and N for low energy. The full tab returns with Back to arrangement.

Use standard tuning and capo 1. Read fret numbers from the capo. Count **1** 2 3 **4** 5 **6** 7. The tab shows which strings to pick or brush together. Let them ring until the next pluck on that string or a change of shape. The chart gives the full shapes. A raised number is the count for the change. In bar 23, move from Cmaj7 to D on count 3. The B7 brushes omit the bass strings. The quick Gm7 in the bridge uses an F#m7 shape with the A and high E strings muted.

## Listening decisions and checks

- Started with `fft-triad-v0` at commit 8ae482f, 0–30 s (32 intervals, including opening silence) and then the full recording (266 intervals). The first pass strummed its chord labels. The initial chord at 0.5 s precedes the vocal. Some later strums followed individual melody notes.
- Hypothesis was that a pulse grid and sustained bass would reduce stray changes. The recurring attacks fit an eighth every 3/11 s beginning at 1.026 s. I used 7/8 at quarter = 110. The F bass persists through much of 16.30–39.21 s. Hold an Em shape there. At 39.21 s the low line moves to Db, C, then Db to Eb and F. The first refrain begins at 54.48 s and its repeat at 146.12 s.
- After playing the arranged guitar with the song, I thinned the picking under the solo at 23.94–39.21 s, softened the B7 brush, varied the picked notes and moved the last Em from 191.94 s to 191.66 s to meet the final sung F. The voice-only opening, extensions, Gsus4 and optional B7 color are accompaniment choices. The two exposed vocal breaks have written rests.
- Harmony diagnostic in `artifacts/sakhi-checks.json` checks root pitch class only. On equally spaced eighth-note centers with sufficiently strong low frequencies, 440/567 match the arrangement versus 296/567 for the original estimator. The final voices section was slightly worse at 21/37 versus 22/37. Bass informed these same choices. Percussion, slides, non-root bass and missing bass affect the proxy. No verified accuracy or independent timing score. No user guitar feedback yet.
- All nine shapes spell their indicated chords with capo 1. The 100 bars of alphaTex come from the same string attacks as the rendered guide. Each brushed chord is written as a single attack. The synth adds small timing offsets and decay. The exported [Guitar Pro score](../artifacts/sakhi.gp) was round-tripped with alphaTab. Guitar Pro itself was not tested. No claim of recovering an isolated original guitar performance.

## Rebuild

Run from `experiments/audio-guitar/` within the repository. This example uses Python 3.12, arm64 macOS, Node 20 and the project MP3 decoder. The optional packages apply only to the song example. The baseline still works with standard Python.

```sh
python3 -m venv ../../.venv
uv pip install --python ../../.venv/bin/python numpy==2.5.5 scipy==1.18.1
npm install --prefix artifacts/audio/notation --ignore-scripts --no-audit --no-fund @coderline/alphatab@1.9.0
mp3="$HOME/Downloads/Santhatha Sakhiye (From Sahasam ).mp3"
python3 examples/decode_mp3.py "$mp3" artifacts/audio/sakhi.wav --library /Applications/zoom.us.app/Contents/Frameworks/libmpg123_mac.bundle/Contents/MacOS/libmpg123_mac
python3 -m raga artifacts/audio/sakhi.wav --duration 30 --output artifacts/sakhi-000-030.json
python3 -m raga artifacts/audio/sakhi.wav --duration 196 --output artifacts/sakhi-baseline.json
../../.venv/bin/python -m examples.sakhi "$mp3"
../../.venv/bin/python -m examples.check_sakhi
../../.venv/bin/python -m unittest discover -s tests -v
```

The manually arranged source is `artifacts/sakhi-chart.json`. Rebuilding renders that arrangement. The code does not automatically infer a new arrangement from a different song. The synthesizer writes the guitar, first-pass mix and final stereo mix as 22.05 kHz WAVs. The page embeds mono song and guitar on separate channels and uses one playback clock. The Print chart control generated the single-page Letter PDF. The browser review used an isolated, muted Chrome session with Playwright Core 1.66.1, checking rendered cursor position, controls and Web Audio levels.

[alphaTab](https://alphatab.net/docs/getting-started/installation-web/) 1.9.0 renders [alphaTex](https://alphatab.net/docs/alphatex/document-structure/) and exports the GP file. The local page embeds its JS with the package notice and [source reference](https://github.com/CoderLine/alphaTab), plus Bravura WOFF2 with its font license. It preserves the on-score attribution. Raga synchronizes its own audio to alphaTab's rendered beat positions.
