---
name: raga-verify
description: Verify Raga implementation and refactoring changes and record reproducible browser walkthroughs with claim-specific PR evidence. Use for code changes, video proof and PR verification, not ordinary questions or a new musical benchmark.
---

# Verify the single-song product path

Read `AGENTS.md`, the task, the current PR and the changed callers. The arranger is `runner.arranger.run_arrangement`; the local application's HTTP and browser entry points live in `studio/` and `client/`. Choose proof for the actual surface and changed behavior.

## Define the proof

Write the user-visible outcome and what observation would falsify it in the task/PR. Select the matching checks below rather than running every possible check for every change. Include a negative/error case when rejection or recovery behavior changes. Do not infer product requirements from an experiment's implementation.

Before deleting or moving a tool, inspect intermediate programs and tool results, not only final scores. Follow imports/source inspection and transitive renderer dependencies. Include relevant earlier attempts and recoveries without counting duplicated history prefixes as independent runs. Inspect observable programs/results; do not treat private model reasoning as evidence. Record the search scope and distinguish no observed use from proof of no use.

## Prepare and identify the target

Run from the intended checkout. Inspect `git status --short --branch`, record the candidate commit/diff, and check `uv lock --check`. Use the locked environment described in README. Do not replace an environment or disturb the user's dirty checkout to get a clean result.

Existing offline checks require no API key or recording. The local persistent-interpreter test uses a Unix socket; a sandbox restriction on it is an environment limitation to resolve or report, not a product failure to hide with a skip.

### Start the offline Studio demo

For browser verification, screenshots and recordings, run the explicit demo environment from the candidate checkout:

```sh
uv sync --locked
npm ci --prefix client
npm --prefix client run build
uv run --locked python -m studio demo
```

Install dependencies once per checkout or lockfile change; rebuild after client changes. Use a Node version supported by the pinned Next.js release, and put FFmpeg on `PATH` for MP3/noncanonical WAV import checks. Open `http://127.0.0.1:8135` with the browser's address bar. Confirm the **Demo environment** banner before recording. The sample library, API, worker, renderer and player run locally; provider responses and Modal are substituted. No credentials, uploads or charges are required. The default demo library is temporary and is removed when the server stops. Playwright uses this same `studio demo` entry point.

For a server-restart check, retain a dedicated demo directory:

```sh
demo_dir=$(mktemp -d /private/tmp/raga-studio-demo.XXXXXX)
uv run --locked python -m studio --data-dir "$demo_dir" demo --port 8136
```

Restart the same command with the same directory to inspect persisted songs and versions. Use `--empty` for import/empty-state checks in a fresh demo directory; it does not erase an existing library. Startup marks demo directories and rejects nonempty unmarked directories and paths overlapping the default/`RAGA_DATA_DIR` personal library. For a clean reset, stop only your own demo server and choose a new temporary directory. Never point verification at `~/.raga`, reuse a personal data directory, delete a user's songs, or clear existing libraries to prepare proof. The legacy `scripts.studio_browser` entry point has the same demo behavior.

Ordinary `uv run --locked python -m studio` starts personal Studio at `http://127.0.0.1:8000`, with imports and persistent storage in `RAGA_DATA_DIR` or `~/.raga`. It never seeds sample songs or substitutes generation. `studio start --model MODEL_ID` or `studio start --generation-config FILE` enables the real worker when credentials are supplied; remote work still starts only after an explicit job submission. Use a separate disposable personal directory when verifying personal startup, and do not submit paid jobs without the required authorization. Do not use `demo --empty` as a substitute for verifying real personal mode.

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

## Personally verify and record Studio changes

The implementation agent owns this work for every PR with Studio changes: launch the actual app, operate the affected user flow using available computer/browser tools, inspect the behavior, record it, upload the video to the PR, and verify playback. Do this as part of implementation without waiting for Aaron to request it again. Automated tests remain useful but do not replace the agent's walkthrough. Do not add a repository recording script, service or CI recording job solely to satisfy this responsibility.

On macOS, use ScreenCaptureKit window capture with system audio as the default, following [the reusable capture and upload recipe](references/macos-recording.md). It succeeded for the pitch and drag-to-loop walkthroughs. Start with the existing local recorder when available; QuickTime is a fallback, not the first attempt. A request for video proof does not itself require new Playwright tests or a recording harness.

Before recording, identify the tested commit/diff and the visible acceptance sequence. Rehearse locally and check recording permissions, framing, audio capture, valid form inputs and a private output location. Record the actual launch when startup is part of the claim. Cover the changed behavior and relevant error/recovery path; for a full generation walkthrough include import, generation, audible practice, export and reopening after an actual server restart.

Use synthetic/shareable fixtures for offline checks and label substituted provider/Modal boundaries clearly. A fixture success does not establish fresh transcription or musical quality. Live provider/Modal work still requires explicit authorization for the recording, provider/model, budget and separate compute limits. Never silently retry paid work or exceed existing approval; report provider rejection, uncertain billing or unfinished cleanup honestly.

Watch the captured video and listen to its audio. Check that the changed behavior and result are visible, the source identity and mode are accurate, and failures are retained. Keep the uncut recording locally; label omitted/accelerated waits in any shorter clip and preserve audio alignment. Keep private recordings, credentials and raw traces out of shared evidence.

### Attach Studio evidence to the PR

Upload the inspected shareable MP4 as a GitHub PR attachment using the browser editor or an installed CLI that supports attachments. Preserve the complete PR description, place the resulting attachment URL in its own paragraph to render a player, and label the tested commit, observed result and offline/live substitutions nearby. A local path, CI log or expiring CI artifact link does not satisfy this requirement. Do not commit the video to Git. Documentation-only Studio workflow changes can reference an existing walkthrough with its original tested commit and limits.

Reopen the saved PR, confirm the hosted player loads, and play a segment with audio when relevant. Report the PR link and playback-verification result in the handoff. If capture, upload, access, privacy or playback is blocked, retain the evidence locally, report the specific blocker and leave the walkthrough requirement explicitly incomplete.

## Inspect artifacts and clean up

Review the changed code for avoidable loose domain dictionaries, raw state strings, mutable nonlocal flags, and nested helpers with hidden dependencies. Use typed schemas or dataclasses for owned records; preserve JSON and extensible provider data at their boundaries. Prefer explicit parameters or private methods over closures unless a callback actually needs one. Keep the review scoped to the change.

Read the produced files/results instead of trusting a success message. For an accepted attempt, inspect `part.json`, `guitar.wav`, history/session/lifecycle records, and request receipts as relevant to the claim. For rejection, check that previous artifacts survived. For recovery, check the original attempt remains intact and mismatch stops before inference.

Keep proof in the task/PR or an appropriate small artifact; keep recordings/private traces local. Stop only processes created by verification and leave saved originals/evidence intact. A missing private fixture or unapproved live run stays explicitly unverified.

Report the candidate commit/diff, outcome, command/artifact, observed result and limitation for each important claim. Challenge a likely blind spot separately from the happy path; when a fresh reviewer is authorized, have them inspect the raw evidence independently. Do not call a self-review independent or a deterministic check musical validation. Live provider/Modal checks and listening/playability evaluation require their own authorization/input and evidence.

## Make the PR reviewable

Use the PR template. Explain the single-song outcome and give Aaron one or two concrete checks. When a visual explains the change better than bullets, select a meaningful Mermaid flowchart, state diagram, sequence diagram, architecture/data-flow diagram, or small before/after visual. A simple change needs no diagram. Check the visual against the actual implementation; do not narrate the same steps again. Link full logs or put long recipes in expandable details. Include remaining gaps, especially mocked boundaries and unmeasured musical quality. Keep the description aligned with the final code.

### Verify the saved PR description

Do this after every description creation or edit, including the final edit:

1. Re-read the saved body through GitHub tooling. Use a body file or structured argument for multiline writes, preserving real newlines and code fences.
2. Open or reload the saved PR in the browser. Inspect the rendered description, not only Markdown source or the editor preview. Check every Mermaid diagram for a rendered graphic and the absence of parser errors such as "Unable to render rich display". Avoid literal semicolons in sequence-diagram message labels; they can be parsed as statement separators.
3. Expand every details section. Check headings, tables, lists, code blocks, link destinations and attachments. For video, also follow the playback check above.
4. Repair any error, save, and repeat the rendered check after the final edit. Report the checked PR URL and observed result. If browser verification is blocked, explicitly leave it incomplete; a successful CLI/API write does not establish correct rendering.

## Workflow references

These informed the verification approach; they do not install or invoke other plugins:

- [Boris Cherny's verification advice, archived excerpt](https://the-ai-record.com/passages/anthropic-give-claude-way-to-verify-its-work-2026) and [Anthropic's verification-loop guide](https://claude.com/resources/articles/building-verification-loops-in-claude-code-with-skills): make the outcome observable and iterate on failures.
- [Poteto's verification example](https://github.com/poteto/verification-skill-example): keep project-specific driving instructions and evidence limits discoverable; its fictional driver is not supplied software.
- [pstack: prove it works](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-prove-it-works/SKILL.md) and [encode lessons in structure](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-encode-lessons-in-structure/SKILL.md): prefer a reproducible artifact check and an executable regression over repeated reminders.
