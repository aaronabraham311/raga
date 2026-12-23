import sqlalchemy as sa
from alembic import op

revision = "0001_analysis"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "metadata",
        sa.Column("key", sa.Text(), primary_key=True, nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.create_table(
        "snapshots",
        sa.Column("snapshot_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("captured_at", sa.Text(), nullable=False),
    )
    op.create_table(
        "files",
        sa.Column(
            "snapshot_id",
            sa.Text(),
            sa.ForeignKey("snapshots.snapshot_id"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("path", sa.Text(), primary_key=True, nullable=False),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("size", sa.Integer(), nullable=True),
    )
    op.create_table(
        "experiments",
        sa.Column("experiment_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("execution", sa.Text(), nullable=True),
        sa.Column("protocol", sa.Text(), nullable=True),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("revision", sa.Text(), nullable=True),
        sa.Column("code_hash", sa.Text(), nullable=True),
        sa.Column("plan_hash", sa.Text(), nullable=True),
        sa.Column("archive_prefix", sa.Text(), nullable=True),
        sa.Column("plan_json", sa.Text(), nullable=False),
    )
    op.create_table(
        "trials",
        sa.Column("trial_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column(
            "experiment_id",
            sa.Text(),
            sa.ForeignKey("experiments.experiment_id"),
            nullable=True,
        ),
        sa.Column("sequence", sa.Integer(), nullable=True),
        sa.Column("dataset", sa.Text(), nullable=True),
        sa.Column("panel", sa.Text(), nullable=True),
        sa.Column("recording_id", sa.Text(), nullable=True),
        sa.Column("group_id", sa.Text(), nullable=True),
        sa.Column("case_id", sa.Text(), nullable=True),
        sa.Column("task", sa.Text(), nullable=True),
        sa.Column("split", sa.Text(), nullable=True),
        sa.Column("wav_sha256", sa.Text(), nullable=True),
        sa.Column("pcm_sha256", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("condition", sa.Text(), nullable=True),
        sa.Column("repeat", sa.Integer(), nullable=True),
        sa.Column("duration_s", sa.Float(), nullable=True),
        sa.Column("scorer", sa.Text(), nullable=True),
        sa.Column("ref_hash", sa.Text(), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=True),
        sa.Column("mute_audio", sa.Integer(), nullable=True),
        sa.Column("crop_start_frame", sa.Integer(), nullable=True),
        sa.Column("crop_end_frame", sa.Integer(), nullable=True),
        sa.Column("scorer_json", sa.Text(), nullable=True),
        sa.Column("trial_json", sa.Text(), nullable=True),
    )
    op.create_table(
        "attempts",
        sa.Column("attempt_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column(
            "trial_id", sa.Text(), sa.ForeignKey("trials.trial_id"), nullable=True
        ),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("started_at", sa.Text(), nullable=True),
        sa.Column("latency_s", sa.Float(), nullable=True),
        sa.Column("run_cost_usd", sa.Float(), nullable=True),
        sa.Column("original_cost_usd", sa.Float(), nullable=True),
        sa.Column("reported_cost_usd", sa.Float(), nullable=True),
        sa.Column("model_requests", sa.Integer(), nullable=True),
        sa.Column("response_hash", sa.Text(), nullable=True),
        sa.Column("archive", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=True),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("resources_json", sa.Text(), nullable=True),
        sa.Column("cost_reconciled", sa.Integer(), nullable=True),
    )
    op.create_table(
        "programs",
        sa.Column(
            "attempt_id",
            sa.Text(),
            sa.ForeignKey("attempts.attempt_id"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("program_json", sa.Text(), nullable=True),
    )
    op.create_table(
        "calls",
        sa.Column(
            "attempt_id",
            sa.Text(),
            sa.ForeignKey("attempts.attempt_id"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("call_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("intent_json", sa.Text(), nullable=True),
        sa.Column("receipt_json", sa.Text(), nullable=True),
        sa.Column("usage_json", sa.Text(), nullable=True),
        sa.Column("response_json", sa.Text(), nullable=True),
        sa.Column("cost_usd", sa.Float(), nullable=True),
    )
    op.create_table(
        "scores",
        sa.Column(
            "attempt_id",
            sa.Text(),
            sa.ForeignKey("attempts.attempt_id"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("reference_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("scorer_hash", sa.Text(), primary_key=True, nullable=False),
        sa.Column("name", sa.Text(), primary_key=True, nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
    )
    op.create_table(
        "evaluations",
        sa.Column(
            "attempt_id",
            sa.Text(),
            sa.ForeignKey("attempts.attempt_id"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("reference_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("reference_sha256", sa.Text(), nullable=True),
        sa.Column("scorer_hash", sa.Text(), primary_key=True, nullable=False),
        sa.Column("details_json", sa.Text(), nullable=True),
    )
    op.create_table(
        "reference_records",
        sa.Column("sha256", sa.Text(), primary_key=True, nullable=False),
        sa.Column("reference_json", sa.Text(), nullable=True),
    )
    op.create_table(
        "events",
        sa.Column("owner", sa.Text(), primary_key=True, nullable=False),
        sa.Column("owner_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("event_index", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("start_s", sa.Float(), nullable=True),
        sa.Column("end_s", sa.Float(), nullable=True),
        sa.Column("pitch", sa.Float(), nullable=True),
        sa.Column("chord", sa.Text(), nullable=True),
        sa.Column("data_json", sa.Text(), nullable=True),
    )
    op.create_table(
        "masks",
        sa.Column(
            "reference_sha256",
            sa.Text(),
            sa.ForeignKey("reference_records.sha256"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("event_index", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("start_s", sa.Float(), nullable=True),
        sa.Column("end_s", sa.Float(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
    )
    op.execute(
        sa.text("""CREATE VIEW trial_results AS
 SELECT e.source_kind,t.*,a.attempt_id,a.status,a.latency_s,
 CASE WHEN EXISTS(SELECT 1 FROM attempts c WHERE c.trial_id=t.trial_id
                  AND c.run_cost_usd IS NULL) THEN NULL
      ELSE COALESCE((SELECT SUM(c.run_cost_usd) FROM attempts c
                     WHERE c.trial_id=t.trial_id),0) END AS run_cost_usd,
 (SELECT COUNT(*) FROM attempts c WHERE c.trial_id=t.trial_id) AS attempt_count,
 MAX(0,(SELECT COUNT(*) FROM attempts c WHERE c.trial_id=t.trial_id)-1) AS retry_count,
 (SELECT SUM(c.model_requests) FROM attempts c
   WHERE c.trial_id=t.trial_id) AS model_requests,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='major_minor_accuracy') AS harmony,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='boundary_250ms_f1') AS f1_250,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='boundary_100ms_f1') AS f1_100,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='note_f1') AS note_f1,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='note_with_offset_f1') AS note_with_offset_f1
 FROM experiments e JOIN trials t USING(experiment_id)
 LEFT JOIN attempts a ON a.attempt_id=(SELECT b.attempt_id FROM attempts b
   WHERE b.trial_id=t.trial_id
   ORDER BY (b.status='complete') DESC,b.started_at DESC,b.attempt_id DESC LIMIT 1)""")
    )
    op.execute(
        sa.text(
            """CREATE VIEW results AS SELECT * FROM trial_results WHERE source_kind!='mock'"""
        )
    )
    op.execute(
        sa.text("""CREATE VIEW matched_guitar AS
 SELECT a.recording_id,a.group_id,a.harmony AS carbon_replay_harmony,
 b.harmony AS chordformer_harmony,
 100*(a.harmony-b.harmony) AS harmony_delta_pp,
 100*(a.f1_250-b.f1_250) AS timing_delta_pp
 FROM results a JOIN results b
 USING(panel,recording_id,wav_sha256,pcm_sha256,ref_hash,scorer,repeat,condition)
 WHERE a.model='raga-carbon-signal-replay' AND b.model='chordformer'
 AND a.panel='GuitarSet-accompaniment'""")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP VIEW matched_guitar"))
    op.execute(sa.text("DROP VIEW results"))
    op.execute(sa.text("DROP VIEW trial_results"))
    op.drop_table("masks")
    op.drop_table("events")
    op.drop_table("reference_records")
    op.drop_table("evaluations")
    op.drop_table("scores")
    op.drop_table("calls")
    op.drop_table("programs")
    op.drop_table("attempts")
    op.drop_table("trials")
    op.drop_table("experiments")
    op.drop_table("files")
    op.drop_table("snapshots")
    op.drop_table("metadata")
