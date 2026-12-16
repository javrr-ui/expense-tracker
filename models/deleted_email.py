"""Sources of transactions the user deleted, so a later sync skips them."""

from datetime import datetime, timezone

from sqlmodel import Field, SQLModel


class DeletedEmail(SQLModel, table=True):
    """Remembers the `email_id` of a deleted transaction."""

    __tablename__ = "deleted_emails"  # type: ignore

    email_id: str = Field(primary_key=True)
    deleted_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
