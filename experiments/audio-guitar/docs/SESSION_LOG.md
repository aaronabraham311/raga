> Historical record captured before the repository reorganization. Paths and commands below use the old repository root; their working directory is now `experiments/audio-guitar/`. The existing environment remains at `../../.venv`. See the relevant task and PR for current status.

# Current handoff

Latest session: December 21, 2026 UTC (December 20 evening in New York).

## Radhimaa vocal melody revision

- Aaron found the first tab missed the vocal line. Added a hand-arranged single-note lead in examples/radhimaa_lead.py using centered harmonic peaks, slowed listening and comparison to the mix. The hook starts at 43.489 s. The lead uses 12/8 at dotted quarter 68 (GP quarter 102), sharing 74 bar boundaries with the existing backing. The choir and dense layers are approximate, some phrases repeat, and the dance break rests. Slides and microtiming are simplified. No independent pitch or guitar check.
- Rebuild via `.venv/bin/python -m examples.radhimaa` then `.venv/bin/python -m examples.repertoire`. artifacts/radhimaa-review.html defaults to Vocal melody with a hook shortcut and a switch to Accompaniment. Added radhimaa-lead.atex, radhimaa-lead.gp, ignored solo and mix WAVs and a local 14-second hook preview. The one-page PDF still covers chords.
- Listened to the hook, chorus and second verse against the recording and revised the first response. 19 tests passed. Both GP files round-tripped through alphaTab (1019 lead / 416 backing entries). Muted Chrome verified switching, note seek, corrected string labels, loop wrap, solo gain, 0.75× and mobile hook rendering. Dense bars compress at 390 px. git diff --check passed.
- Next action is to check if Aaron recognizes bars 10–13 with Guitar only, then refine the first missed syllable.

## Gm diagram fix

- Fixed the four-fret limit in examples/sakhi.html. Kizhakku Pookkum now shows all of xx5333 in a five-fret grid without changing the voicing. Rebuilt the player and one-page PDF. Verified Gm dot positions in both the live display and chord list at 390 and 1200 px, inspected the PDF, and passed 18 tests and the 697-beat GP round trip.
- Next action is to try the Bb to Gm change in bars 28–29.

## Radhimaa

- Aaron requested the earlier interactive arrangement format for [Sai Abhyankkar’s recording](https://www.youtube.com/watch?v=jR3rWCBeO6M&vl=en). Decoded format 140 with FFmpeg to 44.1 kHz 16-bit stereo. Removed only zeros after 275 s of 347.347 s. Reran the unchanged 30 s and full baselines on the trimmed WAV.
- Reviewed onsets, bass and stereo difference peaks, original and playalong excerpts. Chose G minor, capo 3 and 68 BPM with the first bar at 11.724 s and a pickup on beat 4. Simplified the Echo passage and rechecked it and the ending by ear. No independent harmony or physical playability check.
- Rebuild from artifacts/audio/radhimaa.wav, artifacts/radhimaa-000-030.json and artifacts/radhimaa-chart.json with `.venv/bin/python -m examples.radhimaa` using Sakhi dependencies. Printed output/pdf/Radhimaa.pdf after widening four-bar rows in the shared template. Refreshed the local repertoire. Recording, player and WAVs remain local and ignored.
- 18 tests passed. GP round trip preserved 74 bars and 416 beat entries. Muted Chrome verified note seeking, speed, bar range, views and mix controls. Inspected the single-page PDF. Next action is to play Full hook at 0.75× and check the beat-4 return to Em in bar 18.

## Pavazha Malli

- Arranged [Aaron's linked recording](https://www.youtube.com/watch?v=b68HETiNO98) for capo 2, standard tuning. Decoded format 140 to stereo 44.1 kHz PCM with FFmpeg, retaining 0–258.2 s because the estimator marked 256.5–309.06 s as low energy. Preserved the opening scene. Ran the 30 s and full baselines again on the trimmed source. Repeating attacks about 0.432 and 1.727 s apart support the 139 BPM grid starting at 9.508 s. Bass and upper peaks informed the chords. Listened to selected mixed and isolated passages and raised the guide level through the louder sections.
- Rebuild from artifacts/audio/pavazha.wav and the matching baseline JSONs with `.venv/bin/python -m examples.pavazha` then `.venv/bin/python -m examples.repertoire`. Source is artifacts/pavazha-chart.json. Local player, first pass, guitar and playalong WAVs stay ignored. Exported alphaTex, GP and output/pdf/Pavazha-Malli.pdf (Letter at 91% scale, one page inspected).
- Checked 144 bars and 622 beats via alphaTab GP round trip, muted Chrome seek, speed, loop bounds, views, mixes and first guess. 18 unit tests passed. Harmony and fingerings remain interpretive. Next action is to play bars 57–64 at 0.75× and check the Cmaj7 to D change.

## Kizhakku Pookkum and local repertoire

- Aaron requested the same chart format for [this recording](https://www.youtube.com/watch?v=YrLRhuim5aM) and a growing website. Retrieved format 140 locally and decoded 211.000 seconds with FFmpeg. Ran the unchanged 30 s and full baselines. Audio and embedded players remain ignored. No deployment or upload.
- Reviewed onset intervals, low and midrange peaks, original excerpts and the rough and arranged mixes. Chose A minor, no capo, 7/8 grouped 3+2+2. A strict 128 BPM grid drifted by about 0.19 s near the end. The player and synth use 0.23415 s eighths from 0.292 s. GP uses nominal 128 BPM. Thinned verse picking, left opening claps exposed and held the final Am. Rechecked the entrance and ending by listening. Harmony and physical playability await independent feedback.
- Source and results in artifacts/kizhakku*, examples/kizhakku.py and output/pdf/Kizhakku-Pookkum.pdf. Library in index.html and repertoire/, generated catalog via examples/repertoire.py. See README for adding songs. Three full charts plus Summer studies. The catalog refresh requires a local command.
- All 18 tests passed. Verified 129 bars and 697 beats through the GP round trip. Inspected one-page Letter PDF. Muted Chrome checked search, all three player routes and return, 390 px layout, note seeking, loop, speed, chart, mix levels and first-pass switching.
- Next action is to play the first refrain at 0.75× (bars 27–34) and check Bb to Gm and the return to Am.

## Flower In A Hurricane

- Aaron requested the same player for [Justice's video](https://www.youtube.com/watch?v=5dPwBWvmcbQ). Used yt-dlp format 140 and FFmpeg to decode 224.932 s of stereo PCM locally. Audio, mixes and standalone artifacts/flower-review.html stay Git-ignored. No upload or model changes.
- Ran the unchanged 30 s and full baselines (artifacts/flower-000-030.json and flower-baseline.json). Recurring onset peaks 0.476 and 3.81 s apart informed a 126 BPM grid beginning at 0.163 s. Reviewed bass and upper spectral peaks, listened to original excerpts, rough mix and arranged passages, then left room for the drum break and revised the riff. Standard tuning, capo 2, 4/4 and chord colors are arrangement choices. No independent accuracy or physical guitar check.
- Rebuild with the Sakhi dependencies, matching artifacts/audio/flower.wav and saved baseline, then run `.venv/bin/python -m examples.flower`. The source chart is artifacts/flower-chart.json. Shared Sakhi player and tab exporter now support both meters. Outputs include flower.atex, flower.gp, flower-guitar.wav, flower-first-pass.wav and flower-playalong.wav. Printed and inspected output/pdf/Flower-In-A-Hurricane.pdf on one Letter page.
- All 16 tests passed. alphaTab round-tripped 118 bars through GP with matching timing, pitch, string and fret. Muted Chrome checked 715 beat positions, seek, speed, loop settings, section wrap, chart/tab views, first pass and channel levels. Next action is to play bars 35–42 at 0.75× and check the Gmaj7 to Esus2 move in bar 41.

## Santhatha Sakhiye full-song example

- Aaron requested a listening-led guitar arrangement and interactive tab. Reviewed Raga chats. Used the locally saved MP3 tied to the supplied YouTube ID by download metadata. No upload, spend or new model. [Method, commands and limits](SAKHI.md).
- Ran the unchanged estimator on 0–30 s and the full recording. Listened to the initial guitar mix, an arranged pass across the song and revised excerpts. Saved the chart, comparisons and 100 bars of picked tab in artifacts/sakhi*. The local player is artifacts/sakhi-review.html. The three WAV exports and page are ignored by Git. Guitar Pro, alphaTex and output/pdf/Santhatha-Sakhiye.pdf contain no recording.
- The new arrangement matched the strongest low peak at 440/567 retained pulse centers, versus 296/567 for the original estimator. The low register informed the arrangement. This is a diagnostic on the same track. There are no independent chord or boundary annotations. Capo 1 and the 3+2+2 pulse are agent choices.
- All 14 tests passed with the project venv. alphaTab reimported the GP with pitch, string, fret and duration equality. Headless Chrome verified 582 beat bounds, click seeking, loops, speed selection, both views, A/B switching and nonzero audio levels in the intended channels. Inspected the rendered single-page PDF. Opened the player in Chrome. No physical guitar test yet.
- Next action is to try bars 21–28 at 0.75× on guitar and flag the first uncomfortable transition or harmony clash. The BTC work below is separate and remains pending.

## Earlier Summer handoff (December 13)

## Completed

- Foundation docs and workflows established December 8.
- Aaron selected Summer by Calvin Harris and supplied a local MP3 in Downloads.
- Implemented standard-library Python baseline: PCM WAV → FFT peak chroma → 24 major/minor triad templates → merged timed guesses. No pretrained model or training.
- Added local libmpg123 decode fallback and listening-sheet generator in examples/.
- Ran first 0–30 seconds (assistant default crop). Saved artifacts/summer-000-030.json, artifacts/summer-manifest.json, artifacts/summer-review.html. Decoded WAV at artifacts/audio/summer.wav is ignored by Git. Audio stayed local.
- README documents commands; docs/DAY_ONE.md explains representation, results, limitations, and listening task.

## Checks actually run

- python3 -m unittest discover -s tests -v: 5 tests passed after the playback fix, covering all 24 isolated synthetic triads, 44.1 kHz input, silence/offset, a known C–G–Am–F progression with boundaries, and embedded WAV extraction/crop metadata with nonzero source-time offset. git diff --check passed.
- Real-song command in README completed in 4.611 seconds, excluding prior MP3 decode; 46 merged segments in 30 seconds. JSON includes config and source hash; manifest records original MP3 and decoder library hashes.
- Listening HTML generated. Aaron reported unsupported sources when clicking timestamps: the original page referenced a separate WAV. Rebuilt generator/page to embed only the excerpt as a WAV data URI, with source-to-excerpt timestamp conversion and visible load errors. Aaron subsequently loaded the page and supplied a listening observation, confirming the review workflow is usable.
- Package installation failed due shell network name resolution/connectivity; no librosa installed. Unused .venv is ignored.
- afconvert failed with ExtAudioFileSetProperty cfmt/fmt? error. Existing libmpg123 bundled with Zoom successfully decoded the audio. Machine-specific fallback path/hash recorded in manifest; no binary copied into project.
- Git exists with initial commit 713d3ad; historical initialization blocker is resolved. Session changes are uncommitted; no Git metadata changed.

- Local HTTP server verification was attempted, but sandbox rejected binding localhost (Operation not permitted). No server is running. Browser audio output has not been verified by the agent.

## Summer musical status and limits

Five partial user-reviewed temporal constraints now exist: steady 16–17s and 18–20s; real changes at 17, 20 and 21s. Saved comparisons show baseline meets 3/5, fixed smoothing 5/5. Aaron reports D major fits 18–20s and A minor fits 20–21s: two provisional user-reviewed accompaniment-fit references, supporting the D-to-Am transition at 20s. Other chord identities remain unknown. No broad recorded-song chord accuracy, comprehensive timing score, generated voicings, full arrangement playability evaluation, or full-song demo exists. Frequent label switching needs listening review; do not treat guesses as correct chords. Synthetic tests establish limited signal-level behavior only. Similarity/margin are not probabilities. Fixed half-second blocks limit timing precision. N detects low energy, not all nonmusical audio. Tuning assumes A4=440 Hz.

## Earlier Summer next action

Latest feasibility follow-up: see `docs/BTC_SETUP.md`. Day-two checkpoint exists
at `8ae482f`, but this new session still cannot stage: actual `git add README.md`
fails on `.git/index.lock`. Shell GitHub DNS also fails. Two ignored 30-second
BTC input WAVs are prepared and duration-checked. No BTC install/checkpoint/run
exists. Next concrete action: use a session with Git metadata write access and
outbound downloads, then clone BTC and verify its major/minor checkpoint.

Day two complete. Bass-aware experiment matched the existing 6/9 timing checks and was not adopted. Primary-source shortlist is now saved in docs/MODEL_CANDIDATES.md: recommend BTC first (PyTorch bidirectional Transformer), madmom CNN+CRF as backup, Chordino as optional diagnostic fallback. No model installed/run or final selection made. Next inspect BTC inference/checkpoint terms and local compatibility, then run the same two crops if feasible; compare nine timing checks plus D/Am references separately, using native model timestamps/decoding. No paid compute or audio uploads authorized; no more annotation required before a candidate exists.

## Learning record

User reports classical ML/probability/statistics background. Chroma and triad matching explained this session; independent mastery not assessed. Aaron asked what we did and why: explained first runnable audio-to-guess pipeline, synthetic checks versus song validation, and failure-driven next experiments. User then asked for the next step. Keep the next interaction collaborative and focused on listening, not more autonomous code.

## Session log

| Date | Outcome | Next action |
| --- | --- | --- |
| Dec 8 | Foundation docs/workflows | First baseline |
| Dec 13 | Real-audio baseline and listening artifact executed locally | Review 20–30s together |

Playback follow-up: Aaron supplied a screenshot showing raw HTML and embedded base64 audio in the app viewer. This establishes a rendering/viewer issue; embedding alone did not resolve delivery. Automatic opening in Safari and Chrome was attempted through macOS open, but Launch Services rejected both with kLSNoExecutableErr. User should open the existing local HTML from the browser’s Cmd+O dialog. Actual playback remains unverified.

## First musical error diagnosis

- Saved artifacts/summer-016-017-diagnostic.json with Aaron’s observation and exact full-context block scores/chroma. It records continuity only, not C or Am as ground truth.
- Added optional diagnostics collection to estimate(); reran the original 0–30s analysis and asserted all segments exactly match the saved baseline. All five existing tests and git diff --check passed.
- At 16.0s: C similarity 0.6642 versus Am 0.6464. At 16.5s: C 0.6739 versus Am 0.7717. C and Am templates share C/E; G versus A prominence changes the ranking. Normalized A/G chroma: 0.2798/0.3107 then 0.3589/0.1896. The implementation makes independent block decisions. Attribution to melody/vocals/overtones remains a hypothesis.
- User can now load the page and hear the excerpt; prior playback blocker is resolved from the user’s perspective. Earlier failed agent browser/server attempts are historical.

## First smoothing experiment

- Aaron confirmed a clear real chord change at approximately 17s. Saved both partial temporal observations in artifacts/summer-review-observations.json; exact chord identities remain unknown. Baseline already retained the 17s change.
- Prespecified hypothesis: a 0.10 change penalty removes the 16.5s false switch while retaining the 17s change. Boundary tolerance 0.25s declared before running, reflecting a coarse check on approximate user timing, not measured annotation precision.
- Implemented raga/smoothing.py sequence decoding: maximize summed cosine template similarities minus 0.10 per chord change, applied globally over unchanged 0–30s block scores. No interval-specific override. Existing baseline/UI unmodified.
- Ran python3 -m examples.compare_smoothing; results saved to artifacts/summer-smoothing-0.10.json. Original baseline labels reproduced exactly before comparison. Baseline: C at 16–16.5, Am at 16.5–17, Em at 17–18. Candidate: Am at 16–17, Em at 17–18. Both temporal constraints pass for candidate; baseline fails continuity only. Chord identities unverified.
- Changes across the 30s decrease from 45 to 26; reduction alone is not accuracy evidence. No claims about other boundaries, guitar playability, or generalization. One setting tested, no sweep. Development constraints only, not a held-out benchmark.
- Eight tests pass, including exhaustive sequence-objective validation, weak isolated-switch suppression with a real transition, zero penalty matching independent winners, and invalid penalty. The first test fixture initially expected a later switch despite its objective favoring an earlier switch; corrected the fixture to contain a genuinely isolated weak switch. Decoder did not change. git diff --check passed.

## Additional review: 18–21s

- Aaron reported no chord change from 18–20s, then real changes at 20s and 21s. Added these to artifacts/summer-review-observations.json, preserving approximate timing and unknown chord identity.
- Evaluated already-saved 0.10-penalty predictions with python3 -m examples.check_observations. No penalty adjustment, model rerun, or audio preprocessing change. New observations were supplied after candidate generation, but are on the same original excerpt rather than an independent test song.
- Baseline at 18–20: D → Gm → Bm → D (false switches at 18.5, 19, 19.5 per Aaron). Candidate holds D across 18–20, then Am at 20 and B at 21. Exact chord names unverified. Both methods preserve 20s and 21s changes.
- Saved artifacts/summer-temporal-checks.json: original baseline passes 3/5 temporal constraints; fixed candidate 5/5. Existing 0.25s boundary tolerance unchanged, all matched changes exactly on reported seconds. This is a tiny partial-annotation check, not chord accuracy or comprehensive segmentation evaluation.
- git diff --check passed. No audio/model code changed; evaluator executed and returned expected explicit boundaries and outcomes. Previous eight-test suite was not rerun because this turn only adds annotations and a small saved-output checker.

## Listening-page comparison added

- Aaron explicitly requested smoothed results in the HTML. Updated examples/make_review.py with optional --smoothing input and rebuilt artifacts/summer-review.html in place.
- Page now shows 27 merged smoothed intervals beside original guesses across each interval; active playback status displays both labels. Example: 18–20s shows smoothed D alongside original D → Gm → Bm → D. Existing embedded excerpt and absolute-to-relative seeking remain in place.
- Generator validates matching source hashes, continuous excerpt coverage, and consistency with original labels before comparison. No model settings, saved predictions, or evaluation results changed.
- Eight existing tests pass. Direct generated-output checks verify the 16–17s and 18–20s intervals, all 27 table rows, comparison playback data, embedded audio source, and source mismatch rejection. git diff --check passed. Browser visual/playback behavior of the new comparison layout has not been independently verified.
- Next action: Aaron refreshes the existing browser tab with Cmd+R and reviews the smoothed D guess at 18–20s against his guitar.

## First guitar accompaniment check

- Aaron reports: “Yeah, the D chord works for that segment,” referring to 18–20s after suggested D-major accompaniment with xx0232. Saved under chord_references in artifacts/summer-review-observations.json, separately from the five timing constraints.
- Evidence supports provisional D-major accompaniment fit. It is not an independent blind transcription, exact voicing/inversion identification, or proof of the full arrangement's playability. Tuning/capo were suggested, not separately confirmed. No label was forced into the model and predictions are unchanged.
- No tests rerun: annotations/handoff only. JSON parsed and its reference interval/label/source identity checked; git diff --check passed.

## Second guitar accompaniment check

- Aaron confirmed “Yes, that also matches” for Am at 20–21s after the D-major check. Saved the Am reference and suggested x02210 voicing in artifacts/summer-review-observations.json.
- We now have two user-reviewed accompaniment intervals and the D-to-Am transition at 20s, alongside five temporal constraints. References are prompted listening/playing judgments, not independent blind transcription. No model labels or parameters changed.
- Annotation JSON parsed and both reference intervals/labels checked. git diff --check passed. No tests rerun for data/documentation-only changes.
- Next action is a second clip next session, avoiding endless annotation of this one excerpt and preserving a concrete first-day stopping point.

## Git checkpoint preparation

Aaron authorized saving and pushing day-one work to the configured origin (aaronabraham311/raga, main). Prepared code, tests, JSON outputs/annotations, provenance and handoff docs. Generated review HTML is now ignored because it embeds audio; raw audio, .venv and bytecode stay local. Eight tests pass and git diff --check passes. Local staging failed: cannot create .git/index.lock (Operation not permitted). GitHub connector get_repo for the exact configured origin returned 404/Not Found; existence versus connection access cannot be distinguished from that response. No commit or push completed; no remote changes made. All source/results remain saved locally. User can finish from a regular terminal with git add ., git commit, and git push origin main.

## Day two started: fresh passage

- User offered extra time and requested day two. Prepared the adjacent 30–60s Summer passage as an assistant-selected local default; no second song was supplied.
- Day-one checkpoint is now committed at 36300b7 (observed clean worktree at session start); the previous Git blocker above is historical. Remote synchronization was not checked.
- Hypothesis stated before generation: unchanged smoothing may suppress false switches but can erase real changes. No musical references for this passage yet.
- Added examples/review_fixed_smoothing.py to reproduce saved baseline predictions and apply fixed 0.10 decoding to a new scored half-second excerpt. No estimator/decoder/settings changes. Rejects source mismatch, reproduction mismatch, and unsupported low-energy/partial blocks.
- Saved artifacts/summer-030-060.json (40 baseline changes, 4.28s), artifacts/summer-030-060-smoothing-0.10.json (21 smoothed changes, 4.596s reproduction/decoding), and ignored local artifacts/summer-day-two-review.html (22 comparison intervals). Counts are not accuracy evidence.
- Made listening-page headings/instructions excerpt-aware. Eight existing tests pass; direct output checks verify embedded audio duration, 30s offset and 22 rows. git diff --check passed before this documentation update. User playback and musical review pending.
- Reproduction commands and review task are in docs/DAY_TWO.md. Next concrete action: collect a steady interval and a real change from Aaron's listening at 30–40s, then check chords on guitar without changing the penalty.

## Day-two failure and one lower-penalty experiment

- Aaron hears several changes across 30–33s and subsequently places them at the first and second seconds of that excerpt, recorded as approximate source times 31s and 32s. Saved verbatim reports/interpretation in artifacts/summer-030-060-review-observations.json; chord identities remain unknown.
- Saved artifacts/summer-030-033-diagnostic.json with all 24 template scores per block. Original winners are Bm, Am, C, Am, Em, Em at 30/30.5/31/31.5/32/32.5s. Fixed 0.10 candidate holds Em throughout. Independent winners gain only 0.2189 in summed similarity over constant Em while incurring 0.4 in internal transition costs. This local comparison explains pressure toward smoothing; the decoder optimizes the entire 30–60s excerpt.
- Prespecified one new hypothesis after feedback: 0.05 may restore 31/32s changes while retaining all five day-one temporal constraints. Reran estimate with diagnostics on both original crops, asserted exact saved-baseline reproduction, and decoded each with 0.05. No acoustic, vocabulary or block-size changes; no sweep.
- Saved artifacts/summer-smoothing-0.05-comparison.json with full paths, changes and explicit checks. Day one passes 5/5. Day two passes 32s but fails 31s (nearest predicted change 31.5s, outside 0.25s tolerance). This is a negative result for the full hypothesis, with partial timing improvement. Original day-one 0.10 result remains 5/5; its day-two 31/32 checks both fail.
- Saved artifacts/summer-030-060-smoothing-0.05.json; rebuilt ignored artifacts/summer-day-two-review.html with this experimental candidate and a visible remaining-error note. Added optional escaped review_note to the generator. This changes the displayed candidate, not the default estimator or existing results. The fixed-0.10 command in DAY_TWO still regenerates the original comparison.
- Eight tests pass; direct output checks confirm 31.5/32 boundaries, missing 31 boundary, day-one passes and visible error note. User playback/acceptance of the new candidate pending. No corrected chord labels or broad accuracy claim established.

## Additional day-two review: 37s and 38.5s

- Aaron does not hear the displayed G-to-C change at 37s. Saved as rejection of that specific boundary, not as a claim of continuity across all 36.5–39.5s. G/C names have not been validated.
- Aaron then reports a real change at 8.5s into the excerpt; explicitly confirmed source time approximately 38.5s. Saved as a positive boundary with the existing 0.25s tolerance. User did not confirm the labels on either side.
- Updated artifacts/summer-030-060-review-observations.json and saved artifacts/summer-day-two-temporal-checks.json, checking existing predictions without rerunning or tuning. Four partial checks (31,32, rejected 37,38.5): baseline 2/4, 0.10 0/4, 0.05 1/4. Rejection check tests only the exact displayed 37s boundary; no broader negative interval inferred. The earlier qualitative multiple-change report is not double-counted.
- All three paths retain a change at 37s and lack a change within 0.25s of 38.5s. Baseline/0.05 next change is 39.5s; 0.10 next change is 40s. This establishes a failure before smoothing, not its acoustic cause.
- Updated the 0.05 candidate's review_note and regenerated the local HTML; predictions unchanged. Parsed JSON, asserted saved-path outcomes and verified visible review text. git diff --check run. No model or generator code changed, so no test-suite rerun. Next concrete action: inspect 36–40s block evidence to identify a justified acoustic experiment.

## Diagnostic completed; next work division

- Aaron asked what to do next. Told him he can pause listening; enough feedback exists for the next engineering step.
- Reran unchanged 30–60s estimator with diagnostics and asserted exact baseline reproduction. Saved artifacts/summer-036-040-diagnostic.json with all template scores/chroma for 36–40s and descriptive adjacent-chroma distances. No model changes.
- At 36.5s G leads at 0.7624; at 37s C leads at 0.8551. C remains top at 37.5/38/38.5/39s; 38.5s scores C 0.7439, Cm 0.6796, Em 0.6345. A genuine change reported by Aaron therefore does not change the top template label. Adjacent normalized-chroma distance is 0.5715 at the rejected 37s boundary versus 0.2879 at 38.5s. A simple feature-distance threshold is not established as a solution.
- This supports investigating acoustic features/template matching rather than only smoothing. It does not establish whether vocals, bass, spectral harmonics, vocabulary, or annotation differences cause the errors. No change should be forced to 38.5s in model code.
- New proposal for next build step: one local acoustic alternative retaining register/bass information, compared on both unchanged crops with all nine saved partial timing checks. No implementation or improvement claimed. Further user review can wait for a concrete candidate. JSON parsed during generation; exact baseline reproduction checked; git diff --check run. Existing suite not rerun for diagnostics/documentation only.

## Bass experiment completed; day two closed

- Aaron authorized implementation. Saved prespecified configuration/success criteria in artifacts/bass-experiment-spec.json before running: 40–250 Hz feature, L2-normalized 2:1:1 root/third/fifth bass template, 0.25 convex mixture weight, fixed 0.05 penalty, unchanged 0.25s tolerance. No sweep.
- Added opt-in bass_diagnostics to estimate(), raga/bass.py for score fusion, examples/compare_bass.py for reproducible same-crop comparison and tests/test_bass.py. Original estimator output/default CLI unchanged. Runner asserts exact reproduction of both saved baseline outputs and full scored-block coverage.
- Saved artifacts/bass-experiment-results.json and per-crop *-bass-0.25.json with scores, bass features, paths, all checks, provisional accompaniment agreement, runtime/platform and implementation hashes. Independent original baseline 5/9; original+0.05 6/9; bass+0.05 6/9. Candidate retains all five day-one checks and D/Am reference intervals, but misses 31s and 38.5s and retains rejected 37s. Prespecified hypothesis failed; candidate not adopted. This only tests one design, not the general usefulness of bass features.
- Runtimes 4.417s / 4.428s per crop. Eleven tests pass, including three new bass checks; both real baseline outputs reproduced exactly. Direct assertions verify totals/day-one retention and comparison-page consistency. Separate ignored artifacts/summer-bass-review.html generated with a visible negative-result note; existing day-two page unchanged. Browser playback untested. git diff --check passes.
- Aaron asked whether day two is complete and for next steps: yes, stop manual annotation for today. Recommended day three is one feasible local pretrained recognizer comparison after checking official docs/license/requirements; none researched or selected yet. Full writeup/reproduction: docs/BASS_EXPERIMENT.md. No commits/pushes made in this session.

## Pretrained shortlist researched after wrap-up

- Aaron asked which models come next. Inspected official BTC repository, paper abstract, madmom repository/API and Chordino authors' description. Saved rationale and URLs in docs/MODEL_CANDIDATES.md. BTC-first order is a recommendation, not a measured ranking or confirmed local compatibility.
- BTC provides PyTorch audio inference and vocabulary selection; old dependency minima warrant compatibility inspection. MIT code license observed; separate checkpoint terms/availability not fully checked. madmom CNN+CRF is a learned-feature/sequence alternative; BSD source and generally CC BY-NC-SA model/data terms documented. Chordino is a classical NNLS/template/temporal baseline, not a pretrained neural classifier.
- No installs, model downloads, audio uploads or inference in this research step. Next concrete action remains a bounded BTC local feasibility check before the comparison. Documentation-only update; git diff --check run.

## Day-two Git checkpoint attempt

- Aaron requested saving today's work in Git. Reviewed status/diff and confirmed raw WAV and both generated audio-embedded review pages are ignored. Eleven tests had already passed for the final code; git diff --check passes. No code changes since those tests.
- Attempted to stage the explicit day-two source/tests/docs/JSON artifact list. Git failed creating .git/index.lock with Operation not permitted; this session permits reading, but not writing, repository metadata. No files staged by this attempt, no commit or push created. All work remains saved in the working tree.
- Next action for Git checkpoint: run git add README.md docs examples raga tests artifacts/*.json followed by git commit -m "Add day-two review and bass-aware baseline experiment" in Aaron's regular terminal. Audio and generated HTML remain ignored. Model feasibility check is the next build task after checkpointing.

### Git restriction diagnosed

- Checked ownership, mode, ACL/flags, resolved paths, lock existence and effective access using ls -ldeO@, id, pathlib/stat and os.access. Process uid is 501, matching repository owner aaronabraham. .git is mode 0755, index 0644; no ACL entries or immutable flags reported, no symlinks and no existing index.lock.
- Effective access: repository root writable, .git and .git/index not writable despite matching owner/write bits. Session permission profile explicitly grants read access to this repository's .git directory while the working directory has write access. This matches the observed Operation not permitted on lock creation: session sandbox restriction, not a stale lock or ordinary Unix ownership problem.
- No chmod, lock deletion or Git metadata changes attempted during diagnosis. This session cannot change its own permission profile. Use a normal terminal or a session permitted to write Git metadata for the authorized checkpoint.

## Guitar notation research (December 21)

- Aaron asked whether Raga could generate guitar tablature programmatically. Checked primary documentation for MusicXML guitar notation, alphaTab's score rendering, MuseScore's MusicXML support, and Basic Pitch's note transcription. These were proposals, with no integration selected in that session.
- Suggested rendering chord diagrams for the existing accompaniment scope, with rhythmic tab as a later extension. No notation implementation, library install, score rendering test, model comparison, or scope change in this turn. Next build action remains the pretrained-recognizer feasibility check described above.
