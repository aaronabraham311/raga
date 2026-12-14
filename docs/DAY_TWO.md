# Day two: fresh-passage review

Started December 13, 2026, America/New_York, after Aaron offered extra time.

## Goal and hypothesis

Test the unchanged day-one baseline and 0.10 change penalty on Summer at
30–60 seconds. Before generation, stated hypothesis: smoothing may remove
false switches, but could erase real changes. Review both. This is a new passage
of the same song, not independent-song generalization. No new musical annotations
were supplied before these predictions were generated.

## Reproduce

```sh
python3 -m raga artifacts/audio/summer.wav --start 30 --duration 30 --output artifacts/summer-030-060.json
python3 -m examples.review_fixed_smoothing artifacts/summer-030-060.json artifacts/audio/summer.wav artifacts/summer-030-060-smoothing-0.10.json
python3 examples/make_review.py artifacts/summer-030-060.json artifacts/audio/summer.wav artifacts/summer-day-two-review.html --smoothing artifacts/summer-030-060-smoothing-0.10.json
```

Local audio is the same decoded WAV recorded in the day-one manifest. Outputs
record the source hash, crop, configuration, runtime and baseline code revision.
The new runner uses the existing estimator and decoder without parameter changes,
requires exact baseline reproduction, and rejects missing scored/partial blocks.
It does not support low-energy passages yet. HTML embeds audio and stays local,
ignored by Git.

## Executed results and limits

- Baseline: 40 label changes, 4.28 seconds including load/hash/output preparation.
- Fixed smoothing: 21 changes, 4.596 seconds for reproduction and decoding.
- Counts describe behavior only; musical accuracy is unmeasured on this passage.
- Eight existing tests pass. Generated-output checks confirm 30 seconds of
  embedded WAV, absolute source offset 30s, and 22 comparison rows.
- Review generator now derives its title/range from the excerpt rather than
  referring every clip to the first day's 20–30s listening task.
- Agent browser playback/visual review not performed. User review pending.

## Listening step

Start with source time 30–40s. First listen for steady harmony and real changes,
without trying to validate chord names. Supply one steady interval and one clear
change if audible; mark uncertainty rather than forcing a judgment. Keep the
0.25s timing tolerance and fixed predictions. Then check a small number of chord
identities on guitar. Harmony, timing, and accompaniment fit remain separate.

## Review follow-up and experimental candidate

Aaron rejects constant harmony at 30–33s and reports changes at approximately
31s and 32s. Saved observations: artifacts/summer-030-060-review-observations.json.
Original 0.10 smoothing misses both. Full block scores are in
artifacts/summer-030-033-diagnostic.json; independent winners gain 0.2189 similarity
over constant Em but cost 0.4 in internal transitions. Chord names are unverified.

One lower penalty, 0.05, was proposed before testing on both unchanged crops.
Diagnostics reproduced each saved baseline exactly; decode(template_scores, 0.05)
was applied independently to each full 30s crop. Timing checks use unchanged
strict-interior continuity tests and 0.25s boundary tolerance. Full paths/checks
are saved in artifacts/summer-smoothing-0.05-comparison.json. Day one passes 5/5;
day two restores 32s but changes at 31.5s rather than 31s (fails tolerance).
The complete hypothesis therefore failed. No further penalty sweep was run.

The local listening page now displays the experimental 0.05 candidate with a
visible note about this remaining failure. Rebuild that view with:

```sh
python3 examples/make_review.py artifacts/summer-030-060.json artifacts/audio/summer.wav artifacts/summer-day-two-review.html --smoothing artifacts/summer-030-060-smoothing-0.05.json
```

Eight tests pass, and output checks confirm both candidate boundaries, missing
31s boundary and visible review note. Next inspect the 31/31.5s evidence and
review C versus Am at 30–32s before choosing the next change. All reviewed
passages are now development data for subsequent experiments.

## Additional review: false 37s boundary and missed 38.5s boundary

Aaron rejects the displayed G-to-C change at 37s and explicitly confirms a real
change around 38.5s (8.5s into the excerpt). Neither chord name is confirmed.
This does not imply the entire 36.5–39.5s interval is constant.

Saved-output checks in artifacts/summer-day-two-temporal-checks.json cover the
three positive boundaries (31/32/38.5s, tolerance 0.25s) and rejection of the exact
displayed boundary at 37s. Baseline passes 2/4, penalty 0.10 passes 0/4, and 0.05
passes 1/4. All methods miss 38.5s and retain the rejected 37s change. No model
rerun, tuning or label override performed. Page review note now flags these
failures. Next inspect acoustic evidence at 36–40s before another algorithm change.

That inspection is complete: artifacts/summer-036-040-diagnostic.json records
full-context scores. G leads at 36.5s, C strongly leads at 37s, and C remains the
top label at 38/38.5/39s. Thus the missed 38.5s change is present in the template
matching output before smoothing. The feature shift at false boundary 37s is
larger than at 38.5s, so a simple chroma-distance threshold is not a demonstrated
fix. Acoustic cause remains unknown. Proposed next work: compare one alternate
acoustic representation against all nine partial timing checks on the two crops;
user listening can pause until a concrete candidate is ready.
