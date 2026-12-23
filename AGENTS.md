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

## Product scope and evidence

- Raga is open source and local-first. Default application scope is one song, one selected model, and one playable guitar part. Keep comparison batches, model rankings, experiment orchestration, and hosted production infrastructure outside application changes unless Aaron requests them.
- The current submission contract is timed guitar events with `events`, `capo` and `guide`. Reintroducing charts or note-count/song-coverage completeness thresholds requires an explicit product requirement.
- Before promoting or removing prototype code, identify its current consumer and inspect relevant intermediate model programs, tool results, debugging/source inspection and recovery traces across the selected runs. Final submissions alone do not establish that a tool was unused. Distinguish direct use, transitive dependencies, no observed use, and uninspected behavior.
- Assess the capability behind a name. Argon used the old `examples.picked_guitar` path for source inspection; removing that path was authorized, while synthesis code remained necessary through the event renderer used by all three reviewed models. Preserve or explicitly change the capability, then verify it at the new entry point.
- A matching final WAV proves rendering equivalence for that data. It does not prove full agent-workflow equivalence, recognition accuracy, musical quality, or that a removed feature was unnecessary.
- Record user-requested contract changes explicitly. Retain relevant regressions; when a format is removed, replace its acceptance tests with rejection tests and preserve tests of the supported format. Do not replace frozen evidence just to make a changed result pass.

## Verification and review

- For implementation/refactoring, state the intended user-visible outcome and the evidence that could disprove success before editing. Use `raga-verify` to select the relevant checks and report their limits.
- Check both product scope and functional behavior. Passing tests do not justify unrelated compatibility layers, alternate formats, batch infrastructure, or arbitrary acceptance heuristics.
- Prefer a deterministic check at the real entry point, with substitutes confined to external boundaries. Label offline substitutes, local subprocess checks, live provider/Modal checks, and musical evaluation separately. A mocked studio is not live sandbox verification.
- When a correction exposes a repeatable failure, encode it in the existing regression/validation structure when possible. Keep judgment rules concise here and procedures in skills; avoid accumulating a chat transcript as instructions.
- Independently challenge the strongest claim using raw traces or artifacts, not the implementation summary. Use a separate reviewer when authorized; otherwise label the pass as self-review. State what the checks could miss. No verdict guarantees correctness or authorizes paid execution, merging, or deployment.

## PR descriptions for Aaron

- Lead with the user outcome and the final scope in plain language. Follow `.github/pull_request_template.md`; keep the main explanation short enough to review in about a minute.
- After every PR description creation or edit, re-read the saved body and inspect its rendered GitHub page with browser tools before handing it over. Verify every diagram, table, code block, link and attachment; expand each details section. Repair rendering errors and repeat after the final edit. Source inspection or a successful API write is insufficient. If browser verification is blocked, report it as incomplete instead of claiming the description is verified. Follow the rendered-description checklist in `raga-verify`.
- Prefer a concise diagram or Mermaid visualization over long lists when it explains the change more clearly. Choose the form for the idea: a flowchart for decisions or lifecycle, sequence diagram for interactions, architecture/data-flow diagram for boundaries, or small before/after visual for structural changes. No diagram is required for a straightforward change. Check diagrams against the implementation and avoid repeating them in prose.
- Make claims easy to verify: link the relevant artifact or show a runnable command, its observed result, and what it does not establish. Separate the reviewer check from the full check log; put long commands, defaults, and API examples in expandable details.
- For Studio changes, the implementation agent must launch the app, personally exercise the affected user flow with computer/browser tools, record the walkthrough, embed it as a GitHub-hosted video in the PR description, and verify playback. Follow `raga-verify`; tests and scripted demos do not replace this responsibility. Report any blocker explicitly. Do not add a repository recording harness solely to fulfill it.
- For architectural changes, explain the actual process/thread boundaries, unit of work, persisted state, ownership/concurrency rules, and retry, cancellation and restart behavior. Use a compact diagram with detailed lifecycle notes in expandable sections. A reviewer should not need a separate chat walkthrough to understand how the system runs.
- Surface material operational gaps and failure behavior in the main description. Distinguish implemented guarantees, observed results and proposed follow-ups; do not imply a planned recovery or provider-cooldown mechanism already exists.
- Rewrite the description when scope changes. Omit abandoned approaches and conversational history unless needed to assess a tradeoff. Never use a test count as a substitute for explaining the behavior verified.

## Python conventions

- Keep package `__init__.py` files empty.
- Omit module-level docstrings.
- Define reusable string enums in `enums.py` using `StrEnum`. Use enum members in schema `Literal` types.
- Keep schema definitions and parsing logic in separate modules (`schemas.py` and `parsers.py`).
- Prefer declarative Pydantic field constraints over custom validators.
- Type domain structures we own instead of using untyped dictionaries for requests, receipts, configuration, and other records with known fields. Prefer Pydantic models for validated or persisted JSON and dataclasses for plain in-process values. Use typed attributes and enums. Keep dictionaries at wire/serialization boundaries or for genuinely open-ended mappings; type known provider fields while preserving unknown provider metadata.
- Prefer small module-level helpers or private methods with explicit parameters over nested functions with captured dependencies. A local callback/closure is appropriate when the API requires it; avoid mutable nonlocal state when ordinary control flow or explicit inputs/outputs suffice. Do not add generic abstractions just to satisfy a style rule.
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
| `raga-verify` | Verifying an implementation/refactor or preparing its PR evidence |

For agent-performed video proof or walkthroughs, follow `skills/raga-verify/SKILL.md`.
Use `uv run --locked python -m studio demo` for offline Studio verification and recordings; follow the setup and isolation instructions in `raga-verify`. Ordinary `python -m studio` opens the persistent personal library and must not be seeded or reset for verification.
On macOS, start with the ScreenCaptureKit window/audio recipe linked there; do not rediscover recording and attachment methods in each chat.

## Handoff

Express implementation behavior in code through clear names, types, declarative validation, explicit control flow, executable examples and tests, and CLI/schema interfaces. Do not add explanatory implementation documentation in comments, docstrings, or Markdown files. Keep agent workflow instructions in `AGENTS.md` and routed skills; keep task plans, progress, and verification evidence in the task tracker and PRs.

`README.md` is human-maintained. Agents may edit it only when Aaron explicitly requests a README change. Use the source code and tests to understand implementation details, and keep task-specific documentation and verification results in the task tracker and PRs.

Report artifacts, checks actually run, results, blockers, and one concrete next action in the task, PR, or session response. Keep task planning and progress in the task tracker and PRs. Keep hypotheses labeled. Never claim implementation/evaluation exists without supporting artifacts.

Files support sessions with folder access; they do not grant access to all historical chats. Use explicit user corrections to improve the record.
