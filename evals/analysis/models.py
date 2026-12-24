from sqlalchemy import Boolean, ForeignKey, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class SourceRecord(Base):
    __tablename__ = "sources"

    path: Mapped[str] = mapped_column(Text, primary_key=True)
    root: Mapped[str] = mapped_column(Text)
    format: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(Text)
    size: Mapped[int] = mapped_column(Integer)
    mtime_ns: Mapped[int] = mapped_column(Integer)
    evidence: Mapped[str] = mapped_column(Text)
    present: Mapped[bool] = mapped_column(Boolean)
    error: Mapped[str | None] = mapped_column(Text)
    issue_count: Mapped[int] = mapped_column(Integer)


class DocumentRecord(Base):
    __tablename__ = "documents"

    sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    payload: Mapped[str] = mapped_column(Text)


class EntryRecord(Base):
    __tablename__ = "entries"

    path: Mapped[str] = mapped_column(
        Text, ForeignKey("sources.path"), primary_key=True
    )
    version: Mapped[str] = mapped_column(Text, primary_key=True)
    locator: Mapped[str] = mapped_column(Text, primary_key=True)
    document: Mapped[str] = mapped_column(
        Text, ForeignKey("documents.sha256"), index=True
    )
    evidence: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
