# Current handoff

Latest session: December 21, 2026 UTC.

## Repository organization and GitHub preparation

Aaron requested that the existing experiments live in an experiment folder, with room to build the application later, and asked to push the project to GitHub with appropriate ignore rules.

- Moved the existing Python baseline, experiment runners, tests, song arrangements, local repertoire, artifacts, output, and scratch folder to `experiments/audio-guitar/`. No recordings or local outputs were deleted. The existing virtual environment stays at root `.venv/`.
- Root README now describes the layout and directs commands to the experiment folder. Root context, plan, skills, and AGENTS.md remain the project entry points. Experiment-specific notes moved to `experiments/audio-guitar/docs/`; the prior detailed handoff is preserved in [SESSION_LOG.md](../experiments/audio-guitar/docs/SESSION_LOG.md). Historical commands there use the old root; run them from the experiment folder and use `../../.venv/bin/python` for the existing environment.
- Expanded `.gitignore`: environments, dependencies, caches, secrets, audio/video, model weights, scratch, generated exports, and non-allowlisted experiment artifacts stay local. Small JSON results/annotations, alphaTex and Guitar Pro scores remain versioned. Source HTML templates are retained; generated players with embedded recordings are excluded.
- Validation: all 19 unit tests passed using `../../.venv/bin/python -m unittest discover -s tests -v` from the experiment directory. `git diff --check` passed. Candidate files totaled about 946 KB before these handoff updates; the largest was about 91 KB. A limited private-key/GitHub-token/AWS-key signature scan found no matches. This is a repository organization change, not a new musical evaluation.
- Additional checks: CLI help runs from the relocated directory; representative ignore and retained-source rules passed; current documentation links resolve. The staged tree contained 99 files totaling 915,455 bytes before this final handoff edit, with no recordings, embedded players, or PDF exports.
- Git checkpoint: ordinary staging still fails on the sandbox-protected `.git/index.lock`; an escalated staging command succeeded. An escalated remote check confirmed GitHub main at `8ae482f`, matching the local starting commit. Commit and push are the final session actions; use Git log/status for their final synchronization state.

## Prototype status

The standard-library WAV-to-timed-triad baseline runs. Summer smoothing and bass experiments have saved partial timing checks; the bass candidate was not adopted. No pretrained recognizer has run. Song-specific, manually arranged players exist locally for Sakhi, Flower, Kizhakku, Pavazha, and Radhimaa; independent harmony and physical playability checks remain limited or pending. The Radhimaa player has separate vocal lead and backing. See the experiment README and historical session log for reproduction and evidence.

January 9, 2027 remains the prototype target. General audio-to-arrangement automation and independent evaluation remain open.

## Next action

After the GitHub checkpoint, define the first application slice alongside `experiments/`, using the existing baseline as a reference. No application architecture or new implementation has been agreed in this cleanup session.
