import os
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool


def database_engine(path: Path) -> Engine:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("analysis database cannot be a symlink")
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(descriptor)
    engine = sa.create_engine(
        sa.URL.create("sqlite", database=str(path)),
        connect_args={"timeout": 60},
        poolclass=NullPool,
    )
    try:
        with engine.begin() as db:
            db.exec_driver_sql("PRAGMA foreign_keys=ON")
            db.exec_driver_sql("BEGIN IMMEDIATE")
            tables = set(sa.inspect(db).get_table_names())
            if tables and tables != {
                "alembic_version",
                "sources",
                "documents",
                "entries",
            }:
                raise ValueError("destination is not a consolidated analysis database")
            config = Config(str(Path(__file__).with_name("alembic.ini")))
            if tables:
                revision = db.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                ).scalar_one()
                if revision not in {
                    item.revision
                    for item in ScriptDirectory.from_config(config).walk_revisions()
                }:
                    raise ValueError(
                        "unsupported consolidated analysis database revision"
                    )
            config.attributes["connection"] = db
            command.upgrade(config, "head")
        os.chmod(path, 0o600)
        return engine
    except BaseException:
        engine.dispose()
        raise
