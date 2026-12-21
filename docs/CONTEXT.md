# Context and decisions

## Python environment, December 21, 2026

Aaron requested implementing [RAG-01](https://app.notion.com/p/43d60b35fbd581e4ab69de4bfdc3932a) with the latest stable Python, superseding the ticket's Python 3.12 suggestion. [Python.org](https://www.python.org/downloads/release/python-3153/) identifies 3.15.3 as the latest stable release checked this session. The root uv project pins 3.15.3, supports the 3.15 minor series, and locks NumPy/SciPy in the default development group. uv 0.14.0 is the validated minimum; the installed 0.10.4's bundled Python catalog predates this release. The experiment stays in place and is not packaged. See the [setup instructions](../README.md#python-setup).

Recorded December 8, 2026, America/New_York. Maintain as decisions change.

## Confirmed user direction

- Build Project Raga as a collaborative guitar transcription learning project, around one hour per day and winter break.
- Aaron knows classical ML, statistics, and probability; wants practical understanding of newer ML methods including Transformers, LoRA, supervised fine-tuning, RL, and inference-time compute.
- Avoid spending the whole period learning. Have something tangible by **January 9, 2027**.
- Investigate whether paired songs and guitar arrangements could support learning or a reward function. This is a research question, not a decision to use RL.
- Maintain a README, project context, and reusable skills for future chats. Aaron requested removing the separate plan and state documents on December 21; use the task tracker and PRs for planning and progress.

## Working product direction

Earlier assistant summaries describe audio files or links producing accurate, playable, timestamped chords/arrangements, especially for uncommon Malayalam songs. This is the working direction; available original user excerpts do not fully specify output representation.

Proposed first scope: local file → timed chord labels → playable guitar voicings. Chord recognition, accompaniment arrangement, and exact note/string/fret transcription are separate tasks. Validate scope by listening and playing the first example before investing in larger models/data.

“Santhatha Sakhiye” and “Kizhakkupookum” appeared in broader guitar discussions. They are possible examples, not selected benchmark items or available annotated data.

## Earlier proposals, not established commitments

| Proposal | Current standing |
| --- | --- |
| Evaluation → pretrained baselines → verifier → candidate refinement | Working sequence; no implementation yet |
| Python / PyTorch / Hugging Face, local runtime, optional GPU rental | Candidate stack; inspect requirements before selecting |
| About $100 initially, $250 ceiling | Earlier assistant suggestion; approval not established; no spending authorized |
| Acoustic verifier and best-of-N inference | Optional experiment if errors and remaining time justify it |
| SFT, LoRA, DPO, GRPO | Stretch possibilities requiring data, objective, justified compute |
| January 3 prototype | Earlier assistant schedule; latest user-stated deadline is January 9 |

## Learning design

Day-two update: Aaron explicitly authorized one bass-aware acoustic experiment.
It ran at fixed 0.05 smoothing and matched existing scores on 6/9 partial temporal
checks, so it was not adopted. See BASS_EXPERIMENT.md. Comparing a pretrained
recognizer next is an assistant recommendation; no model has been selected.

Adapt the resources Aaron highlighted: probe relevant understanding, use prediction/application questions, practice on real work, and persist evidence between sessions. Keep this lightweight to protect build time. Answer one-off questions directly. Reading an explanation is not evidence of independent mastery.

## Open decisions

| Decision | Proposed default / resolution |
| --- | --- |
| First song/source | Aaron selected Summer by Calvin Harris Dec 13 and supplied a local MP3; assistant used 0–30s; five timing observations and D/Am accompaniment checks saved |
| Output detail | Timed chords and playable accompaniment; validate with Aaron |
| Tuning/capo/ability | Propose standard tuning and beginner-friendly voicings; record actual choice |
| Baseline/runtime | First diagnostic baseline: standard-library FFT/chroma/triad matching; local WAV, libmpg123 decode fallback. No trained model selected. |
| Data | Record provenance, permissions, license, alignment, annotation effort |
| Compute | Local work first; concrete paid experiment requires authorization |
| Quality target | Inspect baseline errors before selecting numeric targets |

December 21 output-format research: Aaron asked about programmatically producing guitar tablature. Candidate approach is chord diagrams first, then rhythmic tablature once an arrangement and beat timing are available. [MusicXML](https://www.w3.org/2021/06/musicxml40/tutorial/tablature/) can encode strings/frets and [chord diagrams](https://www.w3.org/2021/06/musicxml40/tutorial/chord-symbols-and-diagrams/). [alphaTab](https://github.com/CoderLine/alphaTab) is a candidate browser renderer with chord diagrams, tab, and playback; its repository declares MPL-2.0 and documents score attribution. [MuseScore](https://handbook.musescore.org/file-management/working-with-musicxml-files) can open/edit MusicXML. [Basic Pitch](https://github.com/spotify/basic-pitch) is a possible later note-transcription experiment (outputs MIDI, works best on individual instruments). No integration or representation choice has been approved or tested.

## Santhatha Sakhiye listening session

Aaron supplied [this YouTube recording](https://www.youtube.com/watch?v=5ZhgFwAznBs), asked for iterative listening against a guitar arrangement and then requested interactive tablature. A matching local MP3 had the video ID in its download metadata. The agent chose standard tuning, capo 1, a 7/8 grouping and alphaTab for this example. The [result](../experiments/audio-guitar/docs/SAKHI.md) implements the earlier notation idea for one arrangement. These choices remain open for future songs. Aaron has not yet evaluated this version. The original Guitar Transcription Idea and other Raga project conversations were available for review this session.

## Provenance and limits

Based on supplied excerpts and retrieved summaries of “Guitar Transcription Idea,” “Extract Project Context,” and “Apply Learning To Project Raga.” Full transcripts and an exhaustive inventory of every project chat were not retrieved. Retrieved assistant statements described as “agreed” remain proposals unless corroborated by user statements. The folder was initially empty; no code or measured results were recovered.

## Sources

- Project conversation excerpts and retrieved summaries, December 2026.
- Jane Street Socratic Tutor, inspected December 8, 2026: https://github.com/janestreet/agent_skills/tree/master/socratic-tutor
- LearnHarness, inspected December 8, 2026: https://learnharness.ai/

## Repertoire request, December 21 UTC

Aaron wants a website collecting current and future charts and the same treatment for [Kizhakku Pookkum](https://www.youtube.com/watch?v=YrLRhuim5aM). Local static hosting via file URLs, separate excerpt studies, and a generated catalog are implementation choices. No public hosting requested. Future chart sessions should refresh the library as described in README.

## Radhimaa feedback

Aaron said the singer’s vocals were missing from the tabs. Treat vocal melody as a distinct musical target for this song. A useful check is whether the hook is recognizable on guitar alone. The separate lead and backing selector is an implementation choice awaiting feedback.

## Repository organization, December 21

Aaron requested consolidating the current experiments in an experiment folder, leaving future application development for later, and pushing to the configured GitHub repository. The chosen folder name `experiments/audio-guitar/` and artifact allowlist are implementation choices for that request. The existing prototype, song library, and experiment-specific notes now live there. Root README, project context, and workflows remain the entry point; task planning and progress live in the task tracker and PRs. Local recordings and generated embedded-audio players remain excluded from Git.
