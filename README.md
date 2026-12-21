# Project Raga

Turn song audio into accurate, timestamped, playable guitar accompaniment, especially for Malayalam songs whose arrangements are hard to find. Target: a usable prototype by **January 9, 2027**.

## Repository layout

- [`experiments/audio-guitar/`](experiments/audio-guitar/README.md): the existing baseline, smoothing and bass experiments, song arrangements, local repertoire, tests, and results.
- [`skills/`](skills/): project workflows; [`AGENTS.md`](AGENTS.md) explains session routing.

Future application code can be added alongside `experiments/` when its scope is established. The experimental code remains usable and is not yet a general audio-to-arrangement application.

## Python setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) **0.14.0 or newer** (check with `uv --version`; use `uv self update` for a standalone installation). From a fresh checkout at the repository root:

```sh
uv sync --locked
uv lock --check
uv run --locked python --version
```

[Python 3.15.3](https://www.python.org/downloads/release/python-3153/) is the latest stable release verified on December 21, 2026. `.python-version` pins that patch release; `pyproject.toml` supports the 3.15 series. uv downloads the interpreter when needed and creates `.venv/`. The default development group includes NumPy and SciPy so the arrangement tests run without skips. `uv.lock` records exact dependency versions and hashes; commit it with dependency changes. Raga is currently an uninstalled project: the experiment runs from its existing directory.

For an existing checkout, move any environment you want to preserve outside the checkout before syncing: uv may recreate `.venv/` when its Python version differs. The earlier Python 3.12 experiment environment is not the locked development environment.

Use `uv add --dev <package>` to add development dependencies. After an intentional dependency update, run `uv lock`, `uv sync --locked`, and the tests below. See [uv's project guide](https://docs.astral.sh/uv/guides/projects/).

## Linting

Run from the repository root:

```sh
uv run ruff check .
uv run python scripts/check_python_conventions.py
```

Ruff is in the locked development group. Rules live in `pyproject.toml`: `E4`, `E7`, `E9` and `F` catch common errors and undefined names; `I` checks imports, `B` enables bugbear checks, and `UP` checks syntax upgrades. Ruff infers the Python target from `requires-python`. Unlike ty, Ruff includes the experiment sources, examples and tests.

The second command checks the same Python files for the conventions in [AGENTS.md](AGENTS.md). It requires empty package initializers, prohibits module-level docstrings, and requires string enum class definitions to use `StrEnum` in `enums.py`. In `schemas.py`, it flags raw strings in `Literal` types, `parse` and `parse_*` functions, and calls to JSON parsing APIs. CI runs both commands.

To try an additional rule, inspect it and preview its fixes without editing files (replace `SIM101` with the desired rule code):

```sh
uv run ruff rule SIM101
uv run ruff check . --extend-select SIM101
uv run ruff check . --extend-select SIM101 --diff
```

Add the agreed rule to `[tool.ruff.lint].select` to keep it enabled. `uv run ruff check . --fix` applies safe fixes for the configured rules; `--diff --unsafe-fixes` also previews fixes Ruff marks unsafe. Review those by hand and rerun the tests before accepting them. Use `itertools.pairwise` for adjacent-item comparisons and `zip(..., strict=True)` for sequences that must align; choose `strict=False` explicitly only when truncation is intended. Keep bulk formatting separate from lint fixes.

See [Ruff configuration](https://docs.astral.sh/ruff/configuration/) and the [rule reference](https://docs.astral.sh/ruff/rules/).

## Formatting

Run from the repository root:

```sh
uv run ruff format --check .  # Check without writing files.
uv run ruff format .          # Apply formatting.
```

The [Ruff formatter](https://docs.astral.sh/ruff/formatter/) covers all Python sources, including experiments, with an 88-character target line length configured in `pyproject.toml`. Some strings and comments can remain longer. The default style uses double quotes and four spaces. Formatting does not sort imports: run the lint check as well, and rerun the tests after changes. Keep mechanical format passes in a separate commit from behavior changes.

## Type checking

Run from the repository root:

```sh
uv run ty check
```

The default development environment includes `ty`, with its exact version recorded in `uv.lock`. The [ty configuration](https://docs.astral.sh/ty/reference/configuration/#exclude) excludes `experiments/`: exploratory code, examples, and experiment tests do not need to pass type checking. New Python code elsewhere in the repository is discovered automatically, including future application code and its tests.

Currently all Python source lives under `experiments/`, so the command succeeds with no files to check. This verifies the tooling setup, not the type correctness of the experiments. Keep running the experiment test suite below to check runtime behavior.

## Tests

Run the full suite from the repository root:

```sh
uv run pytest -q
```

The default development environment includes pytest. It discovers the existing `unittest` cases and new tests throughout the repository using [pytest's standard discovery rules](https://docs.pytest.org/en/stable/explanation/goodpractices.html#conventions-for-python-test-discovery). The root configuration makes experiment modules importable; saved chart and score fixtures resolve relative to the test files, independent of the working directory. All 19 existing tests use versioned fixtures or synthetic audio and require no account, network, recording, or local player once dependencies are installed.

The original unittest command also works from `experiments/audio-guitar/`:

```sh
uv run --locked python -m unittest discover -s tests -v
```

## Run the existing experiment

From the repository root:

```sh
cd experiments/audio-guitar
uv run --locked python -m raga path/to/audio.wav --start 0 --duration 30 --output artifacts/chords.json
```

uv finds the root project from the experiment directory. The chord baseline uses standard Python. Song rendering has additional optional dependencies; see the [experiment README](experiments/audio-guitar/README.md) and [arrangement setup](experiments/audio-guitar/docs/SAKHI.md). From the experiment folder, `../../.venv/bin/python` also uses the root environment after syncing.

Open [the local repertoire](experiments/audio-guitar/index.html) in Chrome. Recordings and players that embed them stay local, so a fresh GitHub checkout requires rebuilding the players from matching local audio. Commands inside the experiment and its notes run from `experiments/audio-guitar/`.

## Sandbox smoke test

The runner can stage an already anonymized WAV in a fresh Modal sandbox. Each
attempt has a two-core CPU limit, 2 GiB memory limit, five-minute lifetime and
one-minute command timeout. The runtime has outbound networking disabled and
receives no account credentials. The adapter bounds reads to at most 1 MiB and
logs the actual Modal image ID and confirmed or failed teardown.

The normal test suite exercises the adapter without cloud access. The separate
GitHub Actions workflow runs the live smoke test on relevant pushes to `main`
and can be dispatched manually on `main` by a maintainer. It runs only in the
Raga repository, serializes smoke runs, and obtains credentials from the
`modal-smoke` GitHub environment, which is restricted to `main`. The Modal
service user has access only to the restricted `raga-ci` Modal environment,
which isolates CI from development and other environments.

The smoke test builds the pinned Python/NumPy/SciPy image and launches two
short-lived CPU sandboxes using a generated one-second tone. It checks audio
processing, outbound connectivity, and file isolation across attempts. Running
it consumes Modal resources.

For local troubleshooting, copy `.env.example` to `.env` and configure your
local Modal API token pair and environment.

```sh
uv run --locked --env-file .env python -m runner.sandbox_smoke
```

See [Modal Sandboxes](https://modal.com/docs/guide/sandboxes), [SDK resource
limits](https://modal.com/docs/sdk/py/latest/Sandbox) and [Modal environments](https://modal.com/docs/guide/environments).

## What goes to GitHub

[`.gitignore`](.gitignore) keeps environments, dependencies, caches, local secrets, recordings, model weights, embedded-audio players, scratch files, and generated PDF exports local. Source, tests, documentation, small JSON results/annotations, alphaTex, and Guitar Pro scores are retained. The HTML player template is source and remains versioned.

Ignoring a file does not remove it from Git if it was already tracked. Before committing, inspect `git status --short` and `git diff --cached --stat`. Keep new large or private data outside versioned source; extend the artifact rules when adding experiments.

## Resume work

Read `AGENTS.md`, then the relevant task and PR for current progress. Plan around roughly one hour per day. Evaluate harmony, timing, and playability separately; training and full tablature are not MVP dependencies.
