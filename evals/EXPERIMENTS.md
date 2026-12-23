# Frozen experiment trials

`python -m evals.batch pilot` freezes RAG-34's six reused AAM clips and seven
conditions from the private `pilot-prompts.json` and `selection.jsonl` files.
It admits only the six pilot recordings. The selection file is checked for
duplicate recording IDs and overlap with the pilot; its proposed new recordings
are not admitted, downloaded or executed.

Keep plans, prompts, traces and labels under ignored `runs/` and `datasets/`.
The saved pilot source manifest currently calls the reused recordings
`held_out`; this implementation preserves that historical split. Their reuse for
calibration does not make them an untouched confirmation set.

```sh
# Substitute the existing private output and dataset directories.
uv run --locked python -m evals.batch pilot \
  /path/to/overnight-study/outputs/export \
  /path/to/datasets/hill5-aam runs/pilot-plan.json
uv run --locked python -m evals.batch experiment \
  runs/pilot-plan.json runs/pilot-preview --mode preview
```

The command defaults describe the proposed Carbon route from the local protocol;
they do not assert current provider availability. No command here dispatches a
provider request or creates a Modal sandbox. RAG-35 supplies the real executor.
The existing RAG-19 batch CLI remains available.

For an entirely offline rehearsal, freeze a **separate mock plan**:

```sh
uv run --locked python -m evals.batch pilot \
  /path/to/overnight-study/outputs/export \
  /path/to/datasets/hill5-aam runs/mock-plan.json --mock
uv run --locked python -m evals.batch experiment \
  runs/mock-plan.json runs/mock-pilot --mode preview
uv run --locked python -m evals.batch experiment \
  runs/mock-plan.json runs/mock-pilot --mode mock --stop-after 21
uv run --locked python -m evals.batch experiment \
  runs/mock-plan.json runs/mock-pilot --mode mock
uv run --locked python -m evals.batch experiment \
  runs/mock-plan.json runs/mock-pilot --mode replay
uv run --locked python -m evals.batch experiment \
  runs/mock-plan.json runs/mock-pilot --mode score-only
```

Expect 42 ledger rows, then 21 completed results, then 42 completed results with
21 newly dispatched attempts. Mock responses are constant no-chord predictions
(empty notes for melody); their scores measure no musical capability. The mock
scheduler uses a simulated $1 limit and $0.01 reservation, with zero actual cost.
`replay` reads saved results and grades without calling the scorer or executor.
`score-only` rebuilds grades from the immutable saved prediction, including after
a grading failure or damaged `score.json`. Both require the original local audio
and references, and validate their hashes. They require no credentials or network.

The plan freezes the original prepared WAV and PCM hashes, source-frame crop,
manifest and reference identities, exact per-condition prompts, model route,
output limit, scorer settings, environment, Git revision and working-file digest.
Changing these requires a new run directory and plan. Freeze after finishing edits
or committing: a subsequent commit changes the revision. Original input files
are checked again on resume; each attempt also records a digest of the exact
conditioned request. M uses zero-amplitude PCM with unchanged sample format and
duration, while the original reference remains private for grading.

`trial_ledger(plan)` is the only source of execution order and IDs. Its identity
includes protocol, stage, dataset, recording, model, condition and repeat. IDs
are opaque; the private ledger retains recording and case IDs for grading. The
ordering follows the local protocol's hash rule. A new repeat gets new IDs;
`--retry-failed` explicitly adds attempts under the existing trial. Completed
predictions are never retried, including when grading fails or cost is unknown.

Each attempt uses the existing journal (`attempt.json`, `events.jsonl`,
`result.json`, versioned grades), plus `request.sha256` and rebuildable
`score.json`. The result file is the completion checkpoint: an interrupted
progress-report write cannot cause another inference for that trial. Reports and
ledger files stay private and only one writer may hold the run lock.

The programmatic `run_experiment` accepts a typed `TrialExecutor` and requires
an explicit budget and per-attempt cost estimate for run mode. Execution kind is
frozen so mock results cannot satisfy a provider run. All attempts count toward
spend; missing charges block further dispatch until explicitly reconciled with
`--reconcile ATTEMPT_ID=TOTAL_USD`. Reservations are estimates, not a guaranteed
billing ceiling, and exclude sandbox charges. Authorization and live spending
controls remain prerequisites to any future real executor.

Run the synthetic, network-disabled acceptance checks with:

```sh
uv run --locked pytest -q tests/test_experiment.py
```

They exercise the public batch CLI, interrupted 21-to-42 replay, frozen-input
rejection, retries, reference isolation, muted PCM and grading repair. They do
not validate a live route, sandbox behavior, or musical quality.
