import sqlalchemy as sa
from alembic import op

revision = "0003_partial_journals"
down_revision = "0002_summaries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sources",
        sa.Column("issue_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("entries", sa.Column("error", sa.Text(), nullable=True))
    op.execute("DROP VIEW current_records")
    op.execute("""CREATE VIEW current_records AS
        SELECT e.path,e.locator,e.document,d.payload,coalesce(e.evidence,s.evidence) AS evidence
        FROM entries e JOIN sources s ON s.path=e.path AND s.sha256=e.version
        JOIN documents d ON d.sha256=e.document
        WHERE s.present=1 AND s.error IS NULL AND e.error IS NULL""")
    op.execute("DROP VIEW index_errors")
    op.execute("""CREATE VIEW index_errors AS
        SELECT path,NULL AS locator,error FROM sources WHERE error IS NOT NULL
        UNION ALL
        SELECT e.path,e.locator,e.error FROM entries e JOIN sources s
          ON s.path=e.path AND s.sha256=e.version
        WHERE s.present=1 AND e.error IS NOT NULL""")


def downgrade() -> None:
    op.execute("DROP VIEW index_errors")
    op.execute("DROP VIEW current_records")
    op.execute("""CREATE VIEW current_records AS
        SELECT e.path,e.locator,e.document,d.payload,coalesce(e.evidence,s.evidence) AS evidence
        FROM entries e JOIN sources s ON s.path=e.path AND s.sha256=e.version
        JOIN documents d ON d.sha256=e.document
        WHERE s.present=1 AND s.error IS NULL""")
    op.execute("""CREATE VIEW index_errors AS
        SELECT path,error FROM sources WHERE error IS NOT NULL""")
    op.drop_column("entries", "error")
    op.drop_column("sources", "issue_count")
