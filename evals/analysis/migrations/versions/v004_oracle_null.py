from alembic import op

revision = "0004_oracle_null"
down_revision = "0003_partial_journals"
branch_labels = None
depends_on = None


def _replace_condition(previous: str, current: str) -> None:
    connection = op.get_bind()
    for name in ("score_records", "refinement_results"):
        definition = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='view' AND name=?", (name,)
        ).scalar_one()
        if definition.count(previous) != 1:
            raise ValueError("oracle analysis view differs from its migration")
        connection.exec_driver_sql(f"DROP VIEW {name}")
        connection.exec_driver_sql(definition.replace(previous, current))


def upgrade() -> None:
    _replace_condition(
        "json_type(r.payload,'$.oracle_diagnostic') IS NOT NULL",
        "json_type(r.payload,'$.oracle_diagnostic')='object'",
    )


def downgrade() -> None:
    _replace_condition(
        "json_type(r.payload,'$.oracle_diagnostic')='object'",
        "json_type(r.payload,'$.oracle_diagnostic') IS NOT NULL",
    )
