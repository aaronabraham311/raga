# Day-two bass experiment

Aaron authorized this experiment after reviewing failures at 31/32/37/38.5s.
The settings and success criterion were saved before execution in
artifacts/bass-experiment-spec.json. No sweep was run.

## Method

Reuse the existing FFT windows/peaks, adding a separate 40–250 Hz pitch-class
feature. The original full-range 65–2000 Hz feature and original predictions are
unchanged. Normalize the bass feature by its L2 norm. For each chord, compute
cosine similarity against a bass template weighted root:third:fifth = 2:1:1.
Combine 75% original template similarity with 25% bass similarity. If bass
evidence is zero, use the original score. Decode with the same 0.05 change penalty
as the existing candidate. Same crops, source hash, vocabulary, half-second
blocks and 0.25s positive-boundary tolerance. The rejected 37s boundary is checked
at the exact displayed time, as previously recorded.

This is low-frequency evidence, not isolated bass or fundamental tracking.
Root weighting can harm inversions; percussion/harmonics can contaminate it.
Keeping a numeric penalty fixed does not guarantee equal effective smoothing
after score distributions change. Silent or partial-block clips are not supported
by this particular comparison runner; the default estimator still supports silence.

## Results

| Method | Day one | Day two | Total |
| --- | --- | --- | --- |
| Original independent baseline | 3/5 | 2/4 | 5/9 |
| Original scores + 0.05 penalty | 5/5 | 1/4 | 6/9 |
| Bass-aware scores + 0.05 penalty | 5/5 | 1/4 | 6/9 |

The bass candidate misses 31s and 38.5s and retains the rejected 37s boundary.
It preserves 32s, the five day-one constraints, D at 18–20s, and Am at 20–21s.
It changes 11 of 60 decoded blocks in the first crop and 15 of 60 in the second;
the unchanged pass count does not mean its predictions are identical. In
particular, it holds C at 31.5s instead of the existing candidate's Am.

Runtime was 4.417s and 4.428s per crop, including baseline reproduction, extraction
and both decoders, excluding initial shared source hashing. Detailed scores,
paths and checks are in artifacts/summer-000-030-bass-0.25.json,
artifacts/summer-030-060-bass-0.25.json and artifacts/bass-experiment-results.json.
Report includes implementation hashes, Python/platform and base Git revision;
the implementation was uncommitted when executed, so revision alone is insufficient.

The prespecified improvement criterion failed. Do not adopt this candidate.
Two same-song development excerpts and partial timing checks cannot establish
broad accuracy. Guitar usability was not evaluated. This negative result does
not rule out better bass extraction or other score combinations.

## Reproduce and checks

```sh
python3 -m examples.compare_bass
python3 -m unittest discover -s tests -v
python3 examples/make_review.py artifacts/summer-030-060.json artifacts/audio/summer.wav artifacts/summer-bass-review.html --smoothing artifacts/summer-030-060-bass-0.25.json
```

Both original baseline outputs reproduced exactly with optional bass extraction
enabled. Eleven tests pass, including low/high octave separation, controlled
bass-driven chord preference, zero-weight/missing-bass fallback, silence, and the
eight existing checks. Direct result assertions verify 6/9 versus 6/9 and all
five day-one passes; comparison-page validation succeeds. git diff --check passes.
No browser playback review was performed. The separate experimental HTML stays
local and ignored; the existing day-two listening page is unchanged.

## Handoff

Day two is complete. Aaron need not annotate more today. Recommended day-three
work: inspect primary documentation, license, local requirements and weights for
one pretrained chord recognizer; run it on these same two excerpts if feasible;
compare all nine timing constraints and the two provisional accompaniment
references separately. Protect the January 9 prototype goal. No pretrained model
has been selected, researched or run yet; no paid compute or audio uploads authorized.
