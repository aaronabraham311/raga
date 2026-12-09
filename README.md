# Project Raga

Turn song audio into **accurate, timestamped, playable guitar accompaniment**, especially for Malayalam songs whose arrangements are hard to find. Learn modern ML through building, with a tangible prototype by **January 9, 2027**.

## First deliverable

Proposed MVP: load local audio, estimate chord changes, and display timestamped chords with playable guitar voicings. Begin with a 20–30 second excerpt, then support a complete song. Include a small manually reviewed benchmark and repeatable evaluation.

Exact note-for-note transcription, full tablature, URL ingestion, source separation, training, and RL remain later possibilities. Validate the accompaniment scope through the first reviewed example.

## Resume

Open this folder in a session that reads `AGENTS.md`. Read:

1. [Context](docs/CONTEXT.md): goals, earlier proposals, open decisions, and provenance.
2. [Plan](docs/PLAN.md): milestones, Gantt chart, and completion criteria.
3. [Current state](docs/STATE.md): completed work, evidence, blockers, and next action.

If files are not loaded automatically, say: **“Read AGENTS.md in the Project Raga folder and resume from docs/STATE.md.”** These files provide continuity for sessions with folder access; they do not automatically load into unrelated chats.

## Working rhythm

Plan around roughly one hour per day: a brief checkpoint, a little relevant learning, most time building/evaluating, and a saved handoff. Aaron contributes hypotheses and musical judgment; the agent supports research, implementation, debugging, and records. Adjust this division together.

Reusable workflows are in `skills/`; routing is in `AGENTS.md`. No application, selected model, dataset, or benchmark result exists yet. Next session starts the first baseline.
