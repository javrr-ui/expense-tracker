"""Main entry point for the Expense Tracker application.

This script orchestrates the entire process of:
- Authenticating with Gmail API
- Searching for bank notification emails
- Parsing emails using bank-specific parsers
- Saving email bodies locally for debugging
- Storing valid transactions in the SQLite database

It runs as a standalone script and is intended to be executed periodically
(e.g., via cron or manual run) to import new transactions.
"""

import logging
import threading

from constants.banks import SupportedBanks, bank_emails
from core.gmail_service import get_gmail_service
from core.google_auth import get_credentials
from core.logging_config import setup_logging
from core.sync import EmailSync, SyncResult
from database.database import Database


logger = setup_logging(level=logging.DEBUG)


def build_global_query() -> str:
    """
    Build a complete Gmail search query that covers all supported banks.

    Combines individual bank queries with OR operators.

    Returns:
        A string suitable for use with Gmail API's messages.list(q=...)
    """
    bank_queries = [build_query_for_bank(bank) for bank in SupportedBanks]
    return " OR ".join(bank_queries)


def build_query_for_bank(bank: SupportedBanks) -> str:
    """
    Creates a Gmail query like:
    from:(noreply@hey.inc OR alertas@hey.inc OR noreply@heybanco.com OR alertas@heybanco.com)
    """
    senders = bank_emails[bank]
    quoted_senders = [f'"{sender}"' if " " in sender else sender for sender in senders]
    or_part = " OR ".join([f"from:{sender}" for sender in quoted_senders])
    return f"({or_part})"


class SyncInProgressError(RuntimeError):
    """Another sync is already running."""


_sync_lock = threading.Lock()


def run_sync() -> SyncResult:
    """Authenticate with Gmail and import the new bank emails."""
    if not _sync_lock.acquire(blocking=False):
        raise SyncInProgressError("Ya hay una sincronización en curso")
    try:
        logger.info("Starting expense tracking process")
        service = get_gmail_service(get_credentials())
        db = Database()
        try:
            return EmailSync(db, service).run(build_global_query())
        finally:
            db.close()
    except Exception as e:
        logger.error("An error occurred: %s", e, exc_info=True)
        raise
    finally:
        _sync_lock.release()


def main():
    """Script entry point."""
    run_sync()


if __name__ == "__main__":
    main()
