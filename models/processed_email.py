"""Emails already read that did not produce a transaction."""

from datetime import datetime, timezone

from sqlmodel import Field, SQLModel


class ProcessedEmail(SQLModel, table=True):
    """Lets a sync skip newsletters and notices without downloading them again.

    Rows with an older `parser_version` are read again, so bump
    PARSER_VERSION in core/sync.py when a parser learns a new template.
    """

    __tablename__ = "processed_emails"  # type: ignore

    email_id: str = Field(primary_key=True)
    parser_version: int
    processed_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
