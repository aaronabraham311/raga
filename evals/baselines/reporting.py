import hashlib
from collections import defaultdict
from pathlib import Path
from statistics import mean, median

from evals.baselines.enums import BaselineKind
from evals.baselines.schemas import (
    BaselineReceipt,
    BaselineSet,
    BaselineSummary,
    ReportGroups,
)
from evals.enums import TrialStatus
from evals.parsers import parse_experiment_plan
from evals.schemas import ExperimentReport


def summarize(
    root: Path, settings: BaselineSet, assignments: ReportGroups | None = None
) -> tuple[BaselineSummary, ...]:
    report = ExperimentReport.model_validate_json((root / "report.json").read_bytes())
    plan = parse_experiment_plan((root / "plan.json").read_bytes())
    if (
        report.plan_sha256
        != hashlib.sha256(plan.model_dump_json().encode()).hexdigest()
    ):
        raise ValueError("report differs from saved plan")
    systems = {system.name: system for system in settings.systems}
    assigned = (
        {
            (item.dataset, item.recording_id): item.group
            for item in assignments.assignments
        }
        if assignments
        else {}
    )
    selected = {
        (trial.trial.dataset, trial.trial.recording_id) for trial in report.trials
    }
    if assignments is not None and set(assigned) != selected:
        raise ValueError("report groups must cover exactly the selected recordings")
    groups = defaultdict(list)
    for trial in report.trials:
        stratum = assigned.get(
            (trial.trial.dataset, trial.trial.recording_id), trial.trial.dataset
        )
        groups[trial.trial.model, stratum].append(trial)
    summaries = []
    for (model, stratum), trials in sorted(groups.items()):
        metrics = defaultdict(list)
        latencies = []
        preprocessing = []
        inference = []
        complete = scored = failed = 0
        for trial in trials:
            finished = [
                attempt
                for attempt in trial.attempts
                if attempt.status == TrialStatus.COMPLETE
            ]
            if not finished:
                failed += bool(trial.attempts)
                continue
            complete += 1
            if finished[0].grade is not None:
                scored += 1
                references = finished[0].grade.metrics.values()
                names = set().union(*(reference.keys() for reference in references))
                for name in names:
                    values = [
                        reference[name] for reference in references if name in reference
                    ]
                    metrics[name].append(mean(values))
            receipts = sorted(
                (root / "baselines/receipts" / trial.trial.id).glob("*.json")
            )
            available = [
                BaselineReceipt.model_validate_json(path.read_bytes())
                for path in receipts
            ]
            valid = [item for item in available if item.prediction is not None]
            if valid:
                item = valid[0]
                latencies.append(item.latency_s)
                if systems[model].kind in (
                    BaselineKind.BTC,
                    BaselineKind.CHORDFORMER,
                    BaselineKind.BASIC_PITCH,
                ):
                    if item.preprocessing_s is not None:
                        preprocessing.append(item.preprocessing_s)
                    inference.append(item.inference_s)
        summaries.append(
            BaselineSummary(
                model=model,
                kind=systems[model].kind,
                stratum=stratum,
                scheduled=len(trials),
                complete=complete,
                failed=failed,
                scored=scored,
                coverage=complete / len(trials),
                macro_metrics={
                    name: mean(values) for name, values in sorted(metrics.items())
                },
                metric_counts={
                    name: len(values) for name, values in sorted(metrics.items())
                },
                median_latency_s=median(latencies) if latencies else None,
                median_preprocessing_s=median(preprocessing) if preprocessing else None,
                median_inference_s=median(inference) if inference else None,
            )
        )
    return tuple(summaries)
