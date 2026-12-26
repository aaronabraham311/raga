# Contributing to Raga

Bug reports, documentation fixes, tests, and focused code changes are welcome. Raga is an experimental local-first guitar accompaniment app: one song, one selected arrangement model, and one playable guitar part per job.

## Get started

Follow [Try Studio in the README](README.md#try-studio) for prerequisites, locked dependency setup, and the isolated demo. The demo uses synthetic recordings and simulated generation; contributor checks do not require provider accounts, API keys, or paid compute.

Use the demo for browser development and verification. Confirm its **Demo environment** banner before testing. Ordinary `python -m studio` opens the persistent personal library; keep test imports and resets out of that library. See [the verification workflow](skills/raga-verify/SKILL.md) for disposable demo directories and restart checks.

## Report a bug or suggest a change

Search [existing issues](https://github.com/aaronabraham311/raga/issues) first. Include the commit or release, operating system, Python/Node versions, command or browser action, expected behavior, and actual result. A small synthetic reproduction is more useful than a large private recording or run archive.

Remove API keys, tokens, personal paths, private recordings, and sensitive job output from reports, screenshots, and attachments. Report suspected vulnerabilities through [the security policy](SECURITY.md), rather than a public issue.

For a feature request, describe the guitarist's task and the expected result. For a larger scope or architecture change, an issue describing the proposed behavior can help establish scope before implementation. Small fixes can go directly to a pull request.

## Check your change

Run the relevant checks from the repository root. For Python changes:

```sh
uv lock --check
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked python scripts/check_python_conventions.py
uv run --locked pytest -q
```

FFmpeg is needed for the audio-conversion tests. For browser changes, install the Playwright browser once, then run:

```sh
cd client
npx playwright install chromium
npm run check
npm run test:e2e
```

These tests use local fixtures and substitute external generation services. Documentation-only changes need formatting and link checks relevant to the changed files. See [Development in the README](README.md#development) for environment limitations and [the verification workflow](skills/raga-verify/SKILL.md) for claim-specific evidence. Do not run saved model-generated programs on your host to reproduce a report.

## Open a pull request

Keep the change focused and follow the [pull request template](.github/pull_request_template.md). Explain the user-visible behavior, the checks actually run, and any unverified boundaries. Separate musical-quality judgments from application behavior: a successful render or synthetic demo does not establish harmony, timing, or playability.

For Python style, use the conventions in [AGENTS.md](AGENTS.md). API changes should keep the generated client types current; the CI workflow checks for drift. Keep unrelated dependency upgrades and formatting changes separate.

Submit material you have permission to contribute. Keep private audio, model weights, credentials, and raw provider traces out of Git. Preserve third-party notices and identify the source and license of any third-party material you add. Contributions to Raga's original code are distributed under its [MIT License](LICENSE); this does not change the terms of third-party code or musical material.
