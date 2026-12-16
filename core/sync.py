"""Incremental Gmail sync.

Emails already known are skipped before downloading them. Each email is
handled on its own: one that cannot be read is reported and retried on the
next sync, and everything saved before an interruption is kept.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass

from googleapiclient.errors import HttpError
from sqlmodel import col, select

from constants.banks import SupportedBanks
from core.fetch_emails import (
    extract_pdf_attachments,
    get_message,
    list_messages,
    parse_email,
    save_email_body,
)
from core.parsers.parser_helper import ParserHelper
from core.services.statement_service import StatementService, is_statement_attachment
from core.services.transaction_service import TransactionService
from core.timezone import parse_email_date
from database.database import Database
from models.deleted_email import DeletedEmail
from models.processed_email import ProcessedEmail
from models.transaction import Transaction

logger = logging.getLogger("expense_tracker")

# Bump when a parser supports a new template, to re-read ignored emails once.
PARSER_VERSION = 1


class UnreadableEmailError(Exception):
    """The email looks like a transaction but could not be read or saved."""


@dataclass
class SyncResult:
    """Counts shown to the user after a sync."""

    new: int = 0
    skipped: int = 0
    ignored: int = 0
    failed: int = 0

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


class EmailSync:
    """Import every new bank email from a Gmail service."""

    def __init__(self, db: Database, service):
        self.db = db
        self.service = service
        self.transactions = TransactionService(db)
        self.statements = StatementService(db)

    def run(self, query: str) -> SyncResult:
        result = SyncResult()
        known = self._known_ids()
        for meta in list_messages(self.service, query=query):
            email_id = meta["id"]
            if email_id in known:
                result.skipped += 1
                continue
            known.add(email_id)
            try:
                message = get_message(self.service, email_id)
            except HttpError as exc:
                # Only a missing message is local to this email; anything else
                # (auth, quota, outage) would fail for all of them.
                if exc.resp.status != 404:
                    raise
                logger.warning("Email no longer exists: %s", email_id)
                result.failed += 1
                continue
            try:
                imported = self._process(message, email_id)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                logger.error("Could not process email %s: %s", email_id, exc, exc_info=True)
                result.failed += 1
                continue
            if imported:
                result.new += 1
            else:
                result.ignored += 1
        logger.info("Sync finished: %s", result)
        return result

    def _known_ids(self) -> set[str]:
        with self.db.session() as session:
            known = set(session.exec(select(Transaction.email_id)).all())
            known.update(session.exec(select(DeletedEmail.email_id)).all())
            known.update(
                session.exec(
                    select(ProcessedEmail.email_id).where(
                        col(ProcessedEmail.parser_version) >= PARSER_VERSION
                    )
                ).all()
            )
            return known

    def _process(self, message, email_id: str) -> bool:
        """Import one email. Returns True if it produced a transaction."""
        content = parse_email(message, email_id)
        save_email_body(content, email_id)
        parser = ParserHelper.get_parser_for_email(content.get("from", ""))
        if parser is None:
            logger.warning("No parser for %s (%s)", content.get("from", ""), email_id)
            self._mark_processed(email_id)
            return False

        settled = True
        if parser.bank_name == SupportedBanks.NUBANK:
            subject = parser._decode_subject(  # pylint: disable=protected-access
                content.get("subject", "")
            )
            for filename, data in extract_pdf_attachments(message):
                if not is_statement_attachment(subject, filename, data):
                    continue
                statement = self.statements.ingest_from_email(
                    email_id=email_id,
                    filename=filename,
                    data=data,
                    bank_name=SupportedBanks.NUBANK,
                    subject=subject,
                )
                # Not stored, maybe because its account does not exist yet.
                settled = settled and statement is not None

        transaction = parser.parse(content, email_id)
        if transaction is None:
            if settled:
                self._mark_processed(email_id)
            return False
        if transaction.amount <= 0:
            raise UnreadableEmailError("amount not found")
        if transaction.date is None:
            transaction.date = parse_email_date(content.get("date", ""))
        if self.transactions.save_transaction(transaction) is None:
            raise UnreadableEmailError("transaction not saved")
        return True

    def _mark_processed(self, email_id: str) -> None:
        with self.db.session() as session:
            session.merge(ProcessedEmail(email_id=email_id, parser_version=PARSER_VERSION))
