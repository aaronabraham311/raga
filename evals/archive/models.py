from sqlalchemy import Float, ForeignKey, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class ArchiveMetadataRecord(Base):
    __tablename__ = "metadata"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class SnapshotRecord(Base):
    __tablename__ = "snapshots"

    snapshot_id: Mapped[str] = mapped_column(Text, primary_key=True)
    captured_at: Mapped[str] = mapped_column(Text)


class FileRecord(Base):
    __tablename__ = "files"

    snapshot_id: Mapped[str] = mapped_column(
        Text, ForeignKey("snapshots.snapshot_id"), primary_key=True
    )
    path: Mapped[str] = mapped_column(Text, primary_key=True)
    sha256: Mapped[str | None] = mapped_column(Text)
    size: Mapped[int | None] = mapped_column(Integer)


class ExperimentRecord(Base):
    __tablename__ = "experiments"

    experiment_id: Mapped[str] = mapped_column(Text, primary_key=True)
    source_kind: Mapped[str] = mapped_column(Text)
    execution: Mapped[str | None] = mapped_column(Text)
    protocol: Mapped[str | None] = mapped_column(Text)
    stage: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[str | None] = mapped_column(Text)
    code_hash: Mapped[str | None] = mapped_column(Text)
    plan_hash: Mapped[str | None] = mapped_column(Text)
    archive_prefix: Mapped[str | None] = mapped_column(Text)
    plan_json: Mapped[str] = mapped_column(Text)


class TrialRecord(Base):
    __tablename__ = "trials"

    trial_id: Mapped[str] = mapped_column(Text, primary_key=True)
    experiment_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("experiments.experiment_id")
    )
    sequence: Mapped[int | None] = mapped_column(Integer)
    dataset: Mapped[str | None] = mapped_column(Text)
    panel: Mapped[str | None] = mapped_column(Text)
    recording_id: Mapped[str | None] = mapped_column(Text)
    group_id: Mapped[str | None] = mapped_column(Text)
    case_id: Mapped[str | None] = mapped_column(Text)
    task: Mapped[str | None] = mapped_column(Text)
    split: Mapped[str | None] = mapped_column(Text)
    wav_sha256: Mapped[str | None] = mapped_column(Text)
    pcm_sha256: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    condition: Mapped[str | None] = mapped_column(Text)
    repeat: Mapped[int | None] = mapped_column(Integer)
    duration_s: Mapped[float | None] = mapped_column(Float)
    scorer: Mapped[str | None] = mapped_column(Text)
    ref_hash: Mapped[str | None] = mapped_column(Text)
    prompt: Mapped[str | None] = mapped_column(Text)
    mute_audio: Mapped[int | None] = mapped_column(Integer)
    crop_start_frame: Mapped[int | None] = mapped_column(Integer)
    crop_end_frame: Mapped[int | None] = mapped_column(Integer)
    scorer_json: Mapped[str | None] = mapped_column(Text)
    trial_json: Mapped[str | None] = mapped_column(Text)


class AttemptRecord(Base):
    __tablename__ = "attempts"

    attempt_id: Mapped[str] = mapped_column(Text, primary_key=True)
    trial_id: Mapped[str | None] = mapped_column(Text, ForeignKey("trials.trial_id"))
    status: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[str | None] = mapped_column(Text)
    latency_s: Mapped[float | None] = mapped_column(Float)
    run_cost_usd: Mapped[float | None] = mapped_column(Float)
    original_cost_usd: Mapped[float | None] = mapped_column(Float)
    reported_cost_usd: Mapped[float | None] = mapped_column(Float)
    model_requests: Mapped[int | None] = mapped_column(Integer)
    response_hash: Mapped[str | None] = mapped_column(Text)
    archive: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[str | None] = mapped_column(Text)
    result_json: Mapped[str | None] = mapped_column(Text)
    resources_json: Mapped[str | None] = mapped_column(Text)
    cost_reconciled: Mapped[int | None] = mapped_column(Integer)


class ProgramRecord(Base):
    __tablename__ = "programs"

    attempt_id: Mapped[str] = mapped_column(
        Text, ForeignKey("attempts.attempt_id"), primary_key=True
    )
    program_json: Mapped[str | None] = mapped_column(Text)


class CallRecord(Base):
    __tablename__ = "calls"

    attempt_id: Mapped[str] = mapped_column(
        Text, ForeignKey("attempts.attempt_id"), primary_key=True
    )
    call_id: Mapped[str] = mapped_column(Text, primary_key=True)
    intent_json: Mapped[str | None] = mapped_column(Text)
    receipt_json: Mapped[str | None] = mapped_column(Text)
    usage_json: Mapped[str | None] = mapped_column(Text)
    response_json: Mapped[str | None] = mapped_column(Text)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    verified_charge_json: Mapped[str | None] = mapped_column(Text)


class ScoreRecord(Base):
    __tablename__ = "scores"

    attempt_id: Mapped[str] = mapped_column(
        Text, ForeignKey("attempts.attempt_id"), primary_key=True
    )
    reference_id: Mapped[str] = mapped_column(Text, primary_key=True)
    scorer_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[float | None] = mapped_column(Float)


class EvaluationRecord(Base):
    __tablename__ = "evaluations"

    attempt_id: Mapped[str] = mapped_column(
        Text, ForeignKey("attempts.attempt_id"), primary_key=True
    )
    reference_id: Mapped[str] = mapped_column(Text, primary_key=True)
    reference_sha256: Mapped[str | None] = mapped_column(Text)
    scorer_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    details_json: Mapped[str | None] = mapped_column(Text)


class ReferenceRecord(Base):
    __tablename__ = "reference_records"

    sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    reference_json: Mapped[str | None] = mapped_column(Text)


class EventRecord(Base):
    __tablename__ = "events"

    owner: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Text, primary_key=True)
    event_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    start_s: Mapped[float | None] = mapped_column(Float)
    end_s: Mapped[float | None] = mapped_column(Float)
    pitch: Mapped[float | None] = mapped_column(Float)
    chord: Mapped[str | None] = mapped_column(Text)
    data_json: Mapped[str | None] = mapped_column(Text)


class MaskRecord(Base):
    __tablename__ = "masks"

    reference_sha256: Mapped[str] = mapped_column(
        Text, ForeignKey("reference_records.sha256"), primary_key=True
    )
    event_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    start_s: Mapped[float | None] = mapped_column(Float)
    end_s: Mapped[float | None] = mapped_column(Float)
    reason: Mapped[str | None] = mapped_column(Text)


class QueueRecord(Base):
    __tablename__ = "queues"

    queue_sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    archive_prefix: Mapped[str | None] = mapped_column(Text)
    queue_json: Mapped[str | None] = mapped_column(Text)
    policy_json: Mapped[str | None] = mapped_column(Text)
    state_json: Mapped[str | None] = mapped_column(Text)
    report_json: Mapped[str | None] = mapped_column(Text)


class BaselineReceiptRecord(Base):
    __tablename__ = "baseline_receipts"

    path: Mapped[str] = mapped_column(Text, primary_key=True)
    trial_id: Mapped[str | None] = mapped_column(Text, ForeignKey("trials.trial_id"))
    receipt_json: Mapped[str | None] = mapped_column(Text)
    native_sha256: Mapped[str | None] = mapped_column(Text)
    native_archive_path: Mapped[str | None] = mapped_column(Text)
