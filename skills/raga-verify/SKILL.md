---
name: raga-verify
description: Verify Raga implementation and refactoring changes at the single-song runtime boundary and prepare claim-specific PR evidence. Use for code changes and PR verification, not ordinary questions or a new musical benchmark.
---

# Verify the single-song product path

Read `AGENTS.md`, the task, the current PR and the changed callers. Raga currently exposes `runner.arranger.run_arrangement`; this extraction does not provide an upload UI or HTTP endpoint. Choose proof for the actual surface and changed behavior.

## Define the proof

Write the user-visible outcome and what observation would falsify it in the task/PR. Select the matching checks below rather than running every possible check for every change. Include a negative/error case when rejection or recovery behavior changes. Do not infer product requirements from an experiment's implementation.

Before deleting or moving a tool, inspect intermediate programs and tool results, not only final scores. Follow imports/source inspection and transitive renderer dependencies. Include relevant earlier attempts and recoveries without counting duplicated history prefixes as independent runs. Inspect observable programs/results; do not treat private model reasoning as evidence. Record the search scope and distinguish no observed use from proof of no use.

## Prepare and identify the target

Run from the intended checkout. Inspect `git status --short --branch`, record the candidate commit/diff, and check `uv lock --check`. Use the locked environment described in README. Do not replace an environment or disturb the user's dirty checkout to get a clean result.

Existing offline checks require no API key or recording. The local persistent-interpreter test uses a Unix socket; a sandbox restriction on it is an environment limitation to resolve or report, not a product failure to hide with a skip.

## Drive and observe

| Claim | Existing entry point/check | Evidence boundary |
| --- | --- | --- |
| One selected model composes with the application engine | `uv run --locked pytest -q tests/test_arrangement_model.py::test_application_job_composes_adapter_and_engine` | Calls the public engine with real request/accounting/render code, fake provider transport and fake studio. Does not exercise Modal or prove model quality. |
| Deployed studio modules work independently of experiments and remain inspectable | `uv run --locked pytest -q tests/test_arrangement_runtime.py::test_imports_and_archive_render_without_experiment_tree` | Builds the actual archive, imports it in a subprocess, inspects the synthesis source and compares staged/host renders. Does not prove remote isolation. |
| Listen, submission, failure and current-job recovery preserve the contract | `uv run --locked pytest -q tests/test_arranger.py tests/test_event_submission.py tests/test_runtime_studio_tools.py` | Covers event-only submissions, chart rejection, sparse parts/trailing silence, packet/file bounds, publication and replay. Engine tests use a fake studio. |
| Persistent Python retains state and drains bounded output | `uv run --locked pytest -q tests/test_python_kernel.py` | Runs fixed trusted programs through the local worker protocol; Modal setup is mocked. Never execute saved model programs on the host. |
| Extracted rendering matches the six archived performances | `uv run --locked python -m scripts.verify_arrangement_extraction /path/to/saved/batch-v4` | Needs the existing private saved run. Compares WAV bytes and all original-file hashes, using JSON data and temporary output only. Proves rendering parity for those submissions, not the agent's ability to generate them. |

For runtime changes, run appropriate focused checks, then the repository gates:

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked python scripts/check_python_conventions.py
uv run --locked pytest -q
git diff --check
```

Record commands actually run and their results. Re-run affected checks after fixes; broaden only for new changes, failures or unresolved concerns. Documentation-only changes need relevant validation, not a paid run or an automatic full runtime sweep.

## Inspect evidence and clean up

Review the changed code for avoidable loose domain dictionaries, raw state strings, mutable nonlocal flags, and nested helpers with hidden dependencies. Use typed schemas or dataclasses for owned records; preserve JSON and extensible provider data at their boundaries. Prefer explicit parameters or private methods over closures unless a callback actually needs one. Keep the review scoped to the change.

Read the produced files/results instead of trusting a success message. For an accepted attempt, inspect `part.json`, `guitar.wav`, history/session/lifecycle records, and request receipts as relevant to the claim. For rejection, check that previous artifacts survived. For recovery, check the original attempt remains intact and mismatch stops before inference.

Keep proof in the task/PR or an appropriate small artifact; keep recordings/private traces local. Stop only processes created by verification and leave saved originals/evidence intact. A missing private fixture or unapproved live run stays explicitly unverified.

Report the candidate commit/diff, outcome, command/artifact, observed result and limitation for each important claim. Challenge a likely blind spot separately from the happy path; when a fresh reviewer is authorized, have them inspect the raw evidence independently. Do not call a self-review independent or a deterministic check musical validation. Live provider/Modal checks and listening/playability evaluation require their own authorization/input and evidence.

## Make the PR reviewable

Use the PR template. Explain the single-song outcome and give Aaron one or two concrete checks. When a visual explains the change better than bullets, select a meaningful Mermaid flowchart, state diagram, sequence diagram, architecture/data-flow diagram, or small before/after visual. A simple change needs no diagram. Check the visual against the actual implementation; do not narrate the same steps again. Link full logs or put long recipes in expandable details. Include remaining gaps, especially mocked boundaries and unmeasured musical quality. Keep the description aligned with the final code.

## Workflow references

These informed the verification approach; they do not install or invoke other plugins:

- [Boris Cherny's verification advice, archived excerpt](https://the-ai-record.com/passages/anthropic-give-claude-way-to-verify-its-work-2026) and [Anthropic's verification-loop guide](https://claude.com/resources/articles/building-verification-loops-in-claude-code-with-skills): make the outcome observable and iterate on failures.
- [Poteto's verification example](https://github.com/poteto/verification-skill-example): keep project-specific driving instructions and evidence limits discoverable; its fictional driver is not supplied software.
- [pstack: prove it works](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-prove-it-works/SKILL.md) and [encode lessons in structure](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-encode-lessons-in-structure/SKILL.md): prefer a reproducible artifact check and an executable regression over repeated reminders.
