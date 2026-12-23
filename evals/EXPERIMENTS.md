# Configurable experiments and frozen trials

Create one JSON configuration per experiment. `python -m evals.batch plan`
loads that configuration, verifies the selected local data, and freezes an
executable plan. Different experiments can reuse clips, conditions and a protocol
while retaining separate trial identities and results.

Start from [the repeatability example](examples/chord-repeatability.json) for
common instructions across recordings, or [the six-clip pilot](examples/guidance-pilot.json)
for recording-specific drafts. Both use the same planner. The repeatability
example describes 2 recordings × 2 models × 2 conditions × 3 repeats = 24 trials.
Its recording and model names are placeholders for local configuration.

```sh
uv run --locked python -m evals.batch plan \
  runs/configs/experiment-one.json runs/experiment-one/plan.json
uv run --locked python -m evals.batch experiment \
  runs/experiment-one/plan.json runs/experiment-one --mode preview
uv run --locked python -m evals.batch plan \
  runs/configs/experiment-two.json runs/experiment-two/plan.json
uv run --locked python -m evals.batch experiment \
  runs/experiment-two/plan.json runs/experiment-two --mode preview
```

An experiment config contains:

- `experiment_id`: a stable name unique to this experiment. Use a new name for a
  different experiment, even when it shares a scientific `protocol` and `stage`.
- `datasets`: manifest dataset name, local root, explicit `split` and
  `recording_ids`. Each selected recording must match exactly one manifest case
  in that split. The existing manifest defines the crop and reference alignment.
- `conditions`: arbitrary condition names, optional common `text` and optional
  `mute_audio`. Muting is explicit and works with any condition name.
- `routes`: one pinned route per model, with provider, reasoning effort and
  output-token limit. `repeats` lists the positive repeat IDs to include.
- `execution`: `offline_mock` or `provider`. The CLI currently executes mocks
  only. A provider plan can be previewed but needs RAG-35's executor to run.
- `order_seed`: optional deterministic ordering seed; defaults to `protocol`.
  Route and repeat list order is retained. Changing ordering requires a new plan.
- `inputs`: optional additional files to fingerprint, such as protocol notes.
  They are frozen as bytes; their contents are not interpreted by the planner.

All configured file paths resolve relative to the configuration file, independent
of the working directory. Adapt relative paths when copying an example. The
source configuration itself is fingerprinted, so editing it after freezing
requires a new plan and run directory. Unknown fields, empty required collections,
ambiguous selections, duplicates and missing prompts are rejected.

For a condition shared by every selected clip, supply `text` directly in its
configuration. To override it per recording, set the dataset's `prompts` path to
a JSON object of recording prompt sets:

```json
{
  "clip-key": {
    "recording": "take-one",
    "wav_sha256": "<SHA-256 of the prepared WAV>",
    "prompts": {"direct": "Exact instructions for this recording."}
  }
}
```

The object keys are private labels; matching uses `recording`. A configured prompt
file must include every selected recording and its actual prepared WAV hash.
Condition text in that file takes precedence over the common instruction. Missing
conditions fall back to common `text`; if neither exists, planning fails. Prompt
files, full manifests, audio and references are verified and frozen. Scorer
settings come from the existing scorer for each manifest's task and dataset.

Keep configurations, frozen plans, prompts, traces and labels under ignored
`runs/` and `datasets/`. No command here dispatches a provider request, downloads
data or creates a Modal sandbox. Example route names do not assert current
provider availability. The existing RAG-19 batch CLI remains available.

## Six-clip pilot example

The pilot example specifies six reused AAM recordings and seven conditions. Put
the existing private prompt and selection files at the paths in that config (or
adapt the paths), then freeze it with the general `plan` command. It produces
exactly 42 trials in the original proposal's order.

The existing `pilot OUTPUTS DATASET PLAN` command remains as an importer for the
old private study files. It loads the example configuration, checks its exact
six recordings and seven prompt conditions, checks selection-panel duplicates
and pilot overlap, preserves the manifest's existing splits, then calls the
shared planner. New experiments use `plan` and need no Python changes.

The saved real pilot manifest labels the reused recordings `held_out`. The
example preserves that historical split; reuse for calibration does not make
them an untouched confirmation set. New recordings are admitted only if they
already exist in a valid local manifest with available audio and matching hashes.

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

The same `experiment` commands work with any frozen configuration, using a
different run directory for each experiment. The planner creates one experiment
at a time; a suite scheduler and cross-experiment statistical analysis are outside
this change.

The plan freezes the original prepared WAV and PCM hashes, source-frame crop,
manifest and reference identities, exact per-condition prompts, model route,
output limit, scorer settings, environment, Git revision and working-file digest.
Changing these requires a new run directory and plan. Freeze after finishing edits
or committing: a subsequent commit changes the revision. Original input files
are checked again on resume; each attempt also records a digest of the exact
conditioned request. M uses zero-amplitude PCM with unchanged sample format and
duration, while the original reference remains private for grading.

`trial_ledger(plan)` is the only source of execution order and IDs. Its identity
includes experiment ID, protocol, stage, dataset, recording, model, condition and repeat. IDs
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

They exercise two independently configured experiments through the public CLI,
the 42-trial pilot regression, interrupted replay, frozen-input rejection,
relative paths, common and per-recording prompts, retries, reference isolation,
muted PCM and grading repair. They do
not validate a live route, sandbox behavior, or musical quality.

Earlier development snapshots of this unmerged PR used a pilot-only plan shape.
Regenerate those plans for this revision; the original evidence remains valid
only for the commit recorded with it.
