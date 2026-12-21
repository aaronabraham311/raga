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
```

Ruff is in the locked development group. Rules live in `pyproject.toml`: `E4`, `E7`, `E9` and `F` catch common errors and undefined names; `I` checks imports, `B` enables bugbear checks, and `UP` checks syntax upgrades. Ruff infers the Python target from `requires-python`. Unlike ty, Ruff includes the experiment sources, examples and tests.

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

## Continuous integration

[Python checks](.github/workflows/python-checks.yml) runs on every push and pull
request on Ubuntu 24.04. It pins uv 0.14.0 and installs Python from
`.python-version`, following the [uv Actions guide](https://docs.astral.sh/uv/guides/integration/github/).
After installing locked dependencies, its named steps run the same checks used
locally. From the repository root:

```sh
uv lock --check
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked pytest -q
```

The job has read-only repository permissions and a 10-minute timeout. Its uv
cache depends on `uv.lock`; newer runs cancel superseded runs for the same
branch and event (push and PR runs remain separate). GitHub Actions shows each
step's result and duration under the **Python checks** job. Checks stop at the
first failure. Fix the reported issue locally and push again.

Routine CI uses versioned fixtures and synthetic audio. It requires no model
keys, private recordings or cloud model jobs. ty currently reports no files to
check because `experiments/` is excluded; see the type-checking scope above.

## Run the existing experiment

From the repository root:

```sh
cd experiments/audio-guitar
uv run --locked python -m raga path/to/audio.wav --start 0 --duration 30 --output artifacts/chords.json
```

uv finds the root project from the experiment directory. The chord baseline uses standard Python. Song rendering has additional optional dependencies; see the [experiment README](experiments/audio-guitar/README.md) and [arrangement setup](experiments/audio-guitar/docs/SAKHI.md). From the experiment folder, `../../.venv/bin/python` also uses the root environment after syncing.

Open [the local repertoire](experiments/audio-guitar/index.html) in Chrome. Recordings and players that embed them stay local, so a fresh GitHub checkout requires rebuilding the players from matching local audio. Commands inside the experiment and its notes run from `experiments/audio-guitar/`.

## What goes to GitHub

[`.gitignore`](.gitignore) keeps environments, dependencies, caches, local secrets, recordings, model weights, embedded-audio players, scratch files, and generated PDF exports local. Source, tests, documentation, small JSON results/annotations, alphaTex, and Guitar Pro scores are retained. The HTML player template is source and remains versioned.

Ignoring a file does not remove it from Git if it was already tracked. Before committing, inspect `git status --short` and `git diff --cached --stat`. Keep new large or private data outside versioned source; extend the artifact rules when adding experiments.

## Resume work

Read `AGENTS.md`, then the relevant task and PR for current progress. Plan around roughly one hour per day. Evaluate harmony, timing, and playability separately; training and full tablature are not MVP dependencies.
