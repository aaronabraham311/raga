# Build plan through January 9, 2027

Proposed schedule from the latest project direction. Dates use Aaron's local calendar. Assume roughly one hour per day; extra winter-break capacity is unconfirmed. First build session occurred Dec 13: timed-chord command runs; musical review and later milestones remain pending.

## Definition of done

- Local app accepts song audio and displays timestamped chords and usable guitar voicings.
- At least one full-song demonstration works, with limitations documented.
- A small manually reviewed evaluation set can be rerun, reporting harmony/timing separately from playability.
- Setup instructions, example, and results summary make the work reproducible.
- Aaron can explain key choices and the next experiment. Training and RL are not required.

## Milestones

| Window | Work | Exit evidence |
| --- | --- | --- |
| Dec 9–15 | Choose clip/output; check reference chords; run simple baseline | Command produces timed chords; environment and failures recorded |
| Dec 16–22 | Small benchmark; compare at most two practical baselines | Same-clip comparison, error analysis, baseline choice |
| Dec 23–29 | Voicings and arrangement constraints; optionally verify/refine | Arrangement Aaron has tried; harmony/playability findings separate |
| Dec 30–Jan 5 | Minimal local interface; full-song flow; best validated improvement | Repeatable file-to-arrangement demo; freeze new features Jan 5 |
| Jan 6–9 | Fix failures; rerun evaluation; document; prepare demo | Working demo, reproducible results, limitations, next hypothesis |

```mermaid
gantt
    title Project Raga delivery plan
    dateFormat YYYY-MM-DD
    axisFormat %b %d
    section Build
    Clip and baseline :2026-12-09, 7d
    Benchmark and comparison :2026-12-16, 7d
    Playable arrangements :2026-12-23, 7d
    Local app and integration :2026-12-30, 7d
    section Delivery
    Feature freeze :milestone, 2027-01-05, 0d
    Fixes and final evaluation :2027-01-06, 4d
    Demo deadline :milestone, 2027-01-09, 0d
```

## Default one-hour session

About 5 minutes resuming/choosing an observable outcome, 10 learning the concept needed now, 40 building/evaluating, and 5 saving the handoff. Adjust for concrete blockers or requested deeper lessons.

## Gates and scope control

1. Begin with a short clip. Manual references can precede model choice; a large benchmark need not block the first baseline.
2. Try verification/candidate search after identifying an error it could address. Hold evaluation examples fixed for comparison.
3. Inspect paired audio/arrangement data for alignment, representation, licensing. It could support supervision, evaluation, or preferences; it does not automatically define a reliable reward.
4. Attempt training only with a runnable baseline, suitable data, objective, compute estimate, and failure case—and a protected demo deadline.
5. If behind, reduce comparisons and omit verifier/training work first. Preserve file-to-arrangement behavior and honest evaluation. Explicitly record any reduced acceptance criteria.

## Immediate next session

First user review and fixed smoothing experiment complete. Five partial temporal constraints on Summer: steady 16–17s and 18–20s; changes at 17/20/21s. Original baseline meets 3/5, unchanged 0.10 penalty candidate meets 5/5. Aaron reports D-major accompaniment fits 18–20s and Am fits 20–21s; saved as two provisional user-reviewed chord references. First-day cycle complete; next session extend to a second clip using unchanged settings before claiming generalization. See STATE and saved experiment/observations.
