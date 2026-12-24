from alembic import op

revision = "0002_summaries"
down_revision = "0001_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP VIEW trials")
    fields = []
    for name in ("experiment_id", "dataset", "task", "model", "condition", "repeat"):
        fields.append(
            f"CASE WHEN count(DISTINCT json_extract(payload,'$.{name}')) <= 1 "
            f"THEN min(json_extract(payload,'$.{name}')) END AS {name}"
        )
    op.execute(
        "CREATE VIEW trials AS SELECT trial_id,"
        + ",".join(fields)
        + ",count(*) AS versions FROM trial_versions WHERE trial_id IS NOT NULL GROUP BY trial_id"
    )
    op.execute("DROP VIEW attempts")
    op.execute("""CREATE VIEW attempts AS
        SELECT attempt_id,
          CASE WHEN count(DISTINCT trial_id)<=1 THEN min(trial_id) END AS trial_id,
          count(*) AS versions
        FROM attempt_versions WHERE attempt_id IS NOT NULL GROUP BY attempt_id""")
    op.execute("""CREATE VIEW score_conflicts AS
        SELECT attempt_id,reference_id,scorer_hash,name,evidence,oracle,
          count(DISTINCT value) AS values_count
        FROM scores GROUP BY attempt_id,reference_id,scorer_hash,name,evidence,oracle
        HAVING count(DISTINCT value)>1""")


def downgrade() -> None:
    op.execute("DROP VIEW score_conflicts")
    op.execute("DROP VIEW attempts")
    op.execute("""CREATE VIEW attempts AS
        SELECT attempt_id,trial_id,count(*) AS versions FROM attempt_versions
        WHERE attempt_id IS NOT NULL GROUP BY attempt_id,trial_id""")
    op.execute("DROP VIEW trials")
    op.execute("""CREATE VIEW trials AS
        SELECT trial_id,count(*) AS versions FROM trial_versions
        WHERE trial_id IS NOT NULL GROUP BY trial_id""")
