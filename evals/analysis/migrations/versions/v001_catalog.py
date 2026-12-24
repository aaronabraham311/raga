import sqlalchemy as sa
from alembic import op

revision = "0001_catalog"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("path", sa.Text(), primary_key=True, nullable=False),
        sa.Column("root", sa.Text(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=True),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("mtime_ns", sa.Integer(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("present", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_table(
        "documents",
        sa.Column("sha256", sa.Text(), primary_key=True, nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
    )
    op.create_table(
        "entries",
        sa.Column(
            "path",
            sa.Text(),
            sa.ForeignKey("sources.path"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("version", sa.Text(), primary_key=True, nullable=False),
        sa.Column("locator", sa.Text(), primary_key=True, nullable=False),
        sa.Column(
            "document", sa.Text(), sa.ForeignKey("documents.sha256"), nullable=False
        ),
        sa.Column("evidence", sa.Text(), nullable=True),
    )
    op.create_index("ix_entries_document", "entries", ["document"])
    op.execute("""CREATE VIEW current_records AS
        SELECT e.path,e.locator,e.document,d.payload,coalesce(e.evidence,s.evidence) AS evidence
        FROM entries e JOIN sources s ON s.path=e.path AND s.sha256=e.version
        JOIN documents d ON d.sha256=e.document
        WHERE s.present=1 AND s.error IS NULL""")
    op.execute("""CREATE VIEW trial_versions AS
        SELECT DISTINCT json_extract(payload,'$.trial_id') AS trial_id,payload
        FROM current_records WHERE locator LIKE 'table:trials:%'
        UNION
        SELECT DISTINCT json_extract(t.value,'$.trial.id'),json_extract(t.value,'$.trial')
        FROM current_records r,json_each(r.payload,'$.trials') t
        WHERE t.type='object' AND json_type(t.value,'$.trial')='object'
        UNION
        SELECT DISTINCT json_extract(payload,'$.id'),payload FROM current_records
        WHERE json_type(payload,'$.experiment_id')='text'
        AND json_type(payload,'$.sequence')='integer'""")
    op.execute("""CREATE VIEW trials AS
        SELECT trial_id,count(*) AS versions FROM trial_versions
        WHERE trial_id IS NOT NULL GROUP BY trial_id""")
    op.execute("""CREATE VIEW attempt_versions AS
        SELECT DISTINCT json_extract(payload,'$.attempt_id') AS attempt_id,
          json_extract(payload,'$.trial_id') AS trial_id,payload
        FROM current_records WHERE locator LIKE 'table:attempts:%'
          OR (json_type(payload,'$.attempt_id')='text' AND json_type(payload,'$.job')='object')
        UNION
        SELECT DISTINCT json_extract(a.value,'$.id'),json_extract(t.value,'$.trial.id'),a.value
        FROM current_records r,json_each(r.payload,'$.trials') t,
          json_each(CASE WHEN t.type='object' THEN t.value ELSE '{}' END,'$.attempts') a
        WHERE t.type='object' AND json_type(t.value,'$.trial')='object'""")
    op.execute("""CREATE VIEW attempts AS
        SELECT attempt_id,trial_id,count(*) AS versions FROM attempt_versions
        WHERE attempt_id IS NOT NULL GROUP BY attempt_id,trial_id""")
    op.execute("""CREATE VIEW score_records AS
        SELECT r.path,r.locator,json_extract(r.payload,'$.attempt_id') AS attempt_id,
          json_extract(r.payload,'$.reference_id') AS reference_id,
          json_extract(r.payload,'$.scorer_hash') AS scorer_hash,
          json_extract(r.payload,'$.name') AS name,json_extract(r.payload,'$.value') AS value,
          r.evidence,0 AS oracle
        FROM current_records r WHERE r.locator LIKE 'table:scores:%'
        UNION ALL
        SELECT r.path,r.locator,json_extract(a.value,'$.id'),ref.key,
          NULL,m.key,m.value,r.evidence,0
        FROM current_records r,json_each(r.payload,'$.trials') t,
          json_each(CASE WHEN t.type='object' THEN t.value ELSE '{}' END,'$.attempts') a,
          json_each(CASE WHEN a.type='object' THEN a.value ELSE '{}' END,'$.grade.metrics') ref,
          json_each(CASE WHEN ref.type='object' THEN ref.value ELSE '{}' END) m
        WHERE t.type='object' AND json_type(t.value,'$.trial')='object'
        UNION ALL
        SELECT r.path,r.locator,r.path || ':' || arm.key,
          'draft:' || json_extract(r.payload,'$.id'),NULL,m.key,m.value,r.evidence,
          CASE WHEN json_type(r.payload,'$.oracle_diagnostic') IS NOT NULL THEN 1 ELSE 0 END
        FROM current_records r,json_each(r.payload,'$.reviews') arm,
          json_each(CASE WHEN arm.type='object' THEN arm.value ELSE '{}' END,'$.metrics') m
        WHERE json_type(r.payload,'$.draft')='object'
          AND json_type(r.payload,'$.task')='text'""")
    op.execute("""CREATE VIEW scores AS
        SELECT DISTINCT attempt_id,reference_id,scorer_hash,name,value,evidence,oracle
        FROM score_records""")
    op.execute("""CREATE VIEW research_scores AS
        SELECT * FROM scores WHERE evidence IN ('fresh','historical_replay') AND oracle=0""")
    op.execute("""CREATE VIEW csv_rows AS SELECT path,locator,payload
        FROM current_records WHERE locator LIKE 'row:%'""")
    op.execute("""CREATE VIEW index_errors AS
        SELECT path,error FROM sources WHERE error IS NOT NULL""")
    op.execute("""CREATE VIEW refinement_results AS
        SELECT r.path,r.evidence,json_extract(r.payload,'$.id') AS case_id,
          json_extract(r.payload,'$.task') AS task,arm.key AS arm,
          json_extract(arm.value,'$.decision') AS decision,
          json_extract(arm.value,'$.standalone_usd') AS standalone_usd,
          json_extract(arm.value,'$.metrics') AS metrics,
          json_extract(r.payload,'$.draft') AS draft_metrics,
          CASE WHEN json_type(r.payload,'$.oracle_diagnostic') IS NOT NULL THEN 1 ELSE 0 END AS oracle
        FROM current_records r,json_each(r.payload,'$.reviews') arm
        WHERE arm.type='object' AND json_type(r.payload,'$.draft')='object'
          AND json_type(r.payload,'$.task')='text'""")


def downgrade() -> None:
    for name in (
        "refinement_results",
        "index_errors",
        "csv_rows",
        "research_scores",
        "scores",
        "score_records",
        "attempts",
        "attempt_versions",
        "trials",
        "trial_versions",
        "current_records",
    ):
        op.execute(f"DROP VIEW {name}")
    op.drop_index("ix_entries_document", table_name="entries")
    op.drop_table("entries")
    op.drop_table("documents")
    op.drop_table("sources")
