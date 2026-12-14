# Context and decisions

Recorded December 8, 2026, America/New_York. Maintain as decisions change.

## Confirmed user direction

- Build Project Raga as a collaborative guitar transcription learning project, around one hour per day and winter break.
- Aaron knows classical ML, statistics, and probability; wants practical understanding of newer ML methods including Transformers, LoRA, supervised fine-tuning, RL, and inference-time compute.
- Avoid spending the whole period learning. Have something tangible by **January 9, 2027**.
- Investigate whether paired songs and guitar arrangements could support learning or a reward function. This is a research question, not a decision to use RL.
- Persist a README, brief plan, and reusable skills in this folder for future chats.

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

## Provenance and limits

Based on supplied excerpts and retrieved summaries of “Guitar Transcription Idea,” “Extract Project Context,” and “Apply Learning To Project Raga.” Full transcripts and an exhaustive inventory of every project chat were not retrieved. Retrieved assistant statements described as “agreed” remain proposals unless corroborated by user statements. The folder was initially empty; no code or measured results were recovered.

## Sources

- Project conversation excerpts and retrieved summaries, December 2026.
- Jane Street Socratic Tutor, inspected December 8, 2026: https://github.com/janestreet/agent_skills/tree/master/socratic-tutor
- LearnHarness, inspected December 8, 2026: https://learnharness.ai/
