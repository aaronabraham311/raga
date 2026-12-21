# Current handoff

Latest session: December 21, 2026 UTC.

## RAG-01: locked Python environment

- Implemented [RAG-01](https://app.notion.com/p/43d60b35fbd581e4ab69de4bfdc3932a) with Aaron's requested latest stable Python instead of the ticket's 3.12 suggestion. `.python-version` pins 3.15.3; root `pyproject.toml` supports Python 3.15, requires uv >=0.14.0, and keeps NumPy/SciPy in the default dev group. `uv.lock` locks NumPy 2.5.5 and SciPy 1.18.1 with hashes. The project is not packaged; `experiments/audio-guitar/` is unchanged.
- README documents installation, locked sync/check/run commands, dependency changes and migration from an existing environment. Python release evidence and the user override are recorded in CONTEXT.md.
- Validation on macOS arm64 with uv 0.14.0: created a fresh `.venv` in an isolated worktree containing only versioned fixtures, ran `uv sync --locked`, `uv lock --check`, all 19 existing unittest cases from the experiment directory (19 passed, zero skips, 2.266s), and CLI `--help`. Validation used `uvx --from uv uv` to invoke the current uv without replacing the machine's installed uv 0.10.4. The lockfile SHA-256 stayed `8e4b21258758c0d6846f6b5b172b05a82e906068e700c01d8002ccf10224b05a`. `git diff --check` passed and the experiment diff is empty. Other operating systems were not executed.
- Existing uncommitted roadmap/documentation work and the original Python 3.12 `.venv` were preserved in the main checkout. This work is on `codex/rag-01-uv-environment` in `/private/tmp/raga-rag-01`. No cloud/model runs or recording uploads.
- Next action: review and merge the RAG-01 PR, then implement RAG-02 (root-level test discovery) as a separate change.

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

Review and merge RAG-01, then implement RAG-02 for root-level test discovery. General application implementation and independent evaluation remain pending.
