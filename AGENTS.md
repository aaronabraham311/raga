# Project Raga: session instructions

Before substantive work, read `README.md`, then the relevant task and PR for current scope and progress. Resume from current files without asking Aaron to repeat known background. If a file is unavailable, identify the gap and continue with available context.

## Priorities

- Deliver a usable prototype by **January 9, 2027**. Tie learning to the next implementation or experiment; avoid an open-ended course or paper survey.
- Aaron reports classical ML, probability, and statistics experience. Plan around roughly one hour per day; extra winter-break capacity is unconfirmed.
- Distinguish explicit user requirements, earlier assistant suggestions, new proposals, and measured results. Do not turn a suggestion into an agreed decision.
- Begin with short audio and a reproducible baseline. Evaluate harmony, timing, and playability separately. Full tablature and training are not MVP dependencies.
- Answer ordinary questions directly. Use tutoring when requested or accepted; do not require a quiz before engineering work.
- Check current model capabilities, datasets, licenses, and technical claims against primary sources when needed; record links with relevant decisions.
- Proceed with authorized local work. Historical budget suggestions do not authorize paid compute, purchases, external uploads, or deployment.

## Python conventions

- Keep package `__init__.py` files empty.
- Omit module-level docstrings.
- Define reusable string enums in `enums.py` using `StrEnum`. Use enum members in schema `Literal` types.
- Keep schema definitions and parsing logic in separate modules (`schemas.py` and `parsers.py`).
- Prefer declarative Pydantic field constraints over custom validators.
- Inline single-use type aliases and constraints.
- Introduce fields, types, and abstractions when required by the current task or an existing consumer.
- Run `uv run --locked python scripts/check_python_conventions.py` before opening a PR.

## Skill routing

Read the matching `skills/<name>/SKILL.md` when its workflow applies. These are project-local workflows explicitly routed here; do not assume the host has globally registered them.

| Skill | Use when |
| --- | --- |
| `raga-build` | Implementing a feature, planning a build session, or resuming the sprint |
| `raga-coach` | Aaron requests learning, practice, or a quiz on a concept needed by Raga |
| `raga-evaluate` | Constructing a benchmark, comparing models, or measuring an improvement |

## Handoff

`README.md` is human-maintained. Agents may edit it only when Aaron explicitly requests a README change. Use the source code and tests to understand implementation details, and keep task-specific documentation and verification results in the task tracker and PRs.

Report artifacts, checks actually run, results, blockers, and one concrete next action in the task, PR, or session response. Keep task planning and progress in the task tracker and PRs. Keep hypotheses labeled. Never claim implementation/evaluation exists without supporting artifacts.

Files support sessions with folder access; they do not grant access to all historical chats. Use explicit user corrections to improve the record.
