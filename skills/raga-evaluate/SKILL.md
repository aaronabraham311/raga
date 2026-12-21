---
name: raga-evaluate
description: Design or run Project Raga benchmarks, baseline comparisons, and improvement experiments for timestamped chords and playable guitar arrangements.
---

# Evaluate a musical claim

Read `docs/CONTEXT.md` from project root and the relevant task and PR. State hypothesis and expected observable improvement before comparison. Do not assume training or a particular reward is needed.

Start with a few short clips and manually reviewed chord/timing labels. Record identity, provenance, crop boundaries, uncertainty, annotation convention. Choose chord vocabulary and handling of inversions/no-chord regions explicitly. Online arrangements are candidate references, not automatically ground truth.

Keep outcomes separate:

- Harmony: time-weighted chord agreement under chosen vocabulary, with wrong-chord examples.
- Timing: boundary error/onset matching under a recorded tolerance; do not change tolerance to favor a candidate.
- Guitar usability: valid string/fret assignments where represented, reasonable reaches/transitions, Aaron's playing feedback. Labels alone cannot prove playability.

Use the same clips, preprocessing, reference, vocabulary, runtime conditions for comparisons. Separate development and held-out clips where possible. Report counts/limits; a tiny benchmark is diagnostic, not broad performance proof.

Record model/version, code revision when available, configuration, runtime/hardware, exact commands. Report latency/cost when relevant. Distinguish proposed experiments from executed results.

For verifiers/rewards, inspect disagreements against musical judgments. Scoring with the generating model is not independent validation. Inspect paired-data alignment/representation before choosing supervision, ranking, reward construction.

Save reproducible artifacts when experiments run; reference them in the task, PR, or session response. Report results, failures, next justified experiment. Improvement claims require recorded comparisons; negative results can advance the project.
