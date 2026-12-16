"""Move dates stored in UTC to central Mexico time.

Nu (payments, deposits), Mercado Pago and DiDi dates came from the email
header in UTC. A row is only changed when its date equals the moment Gmail
received the email, which the Gmail id encodes, so running this twice is safe.
Manual balance snapshots are matched against their own creation time.

    python tools/fix_utc_dates.py
    python tools/fix_utc_dates.py --apply
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# pylint: disable=wrong-import-position
from sqlmodel import col, select

from constants.banks import SupportedBanks
from core.services.balance_delta import get_anchor, recompute_balance
from core.timezone import to_local
from database.database import Database
from models.account import Account
from models.balance_snapshot import BalanceSnapshot
from models.bank import Bank
from models.transaction import Transaction
from tools.reparse_incomplete import DB_FILE, backup

BANKS = [SupportedBanks.NUBANK, SupportedBanks.MERCADO_PAGO, SupportedBanks.DIDI]
TOLERANCE = timedelta(minutes=30)


def received_at(email_id: str) -> datetime | None:
    """UTC moment encoded in a Gmail message id."""
    try:
        seconds = (int(email_id, 16) >> 20) / 1000
        return datetime.fromtimestamp(seconds, timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def _shift(value: datetime) -> datetime:
    return to_local(value.replace(tzinfo=timezone.utc))


def fix(apply: bool, db_file: Path = DB_FILE) -> None:
    """Shift UTC dates and print a summary."""
    if apply and db_file == DB_FILE:
        print(f"Backup: {backup()}")
    db = Database(f"sqlite:///{db_file.as_posix()}")
    counts: Counter = Counter()
    with db.session() as session:
        rows = session.exec(
            select(Transaction, Bank)
            .join(Bank, col(Bank.id) == col(Transaction.bank_id))
            .where(
                col(Bank.name).in_([str(bank) for bank in BANKS]),
                Transaction.source == "email",
                col(Transaction.date).is_not(None),
            )
        ).all()
        for tx, bank in rows:
            received = received_at(tx.email_id)
            if received is None or abs(received - tx.date) > TOLERANCE:
                continue
            local = _shift(tx.date)
            counts[bank.name] += 1
            counts["moved to another month"] += local.month != tx.date.month
            tx.date = local
            session.add(tx)
        for account in session.exec(select(Account)).all():
            anchor = get_anchor(session, account)
            for snapshot in session.exec(
                select(BalanceSnapshot).where(
                    BalanceSnapshot.account_id == account.id,
                    BalanceSnapshot.source == "manual",
                )
            ).all():
                if abs(snapshot.as_of - snapshot.created_at) > timedelta(minutes=1):
                    continue
                snapshot.as_of = _shift(snapshot.as_of)
                counts["balance snapshots"] += 1
                session.add(snapshot)
            if anchor is not None:
                account.last_snapshot_at = anchor.as_of
            before = account.current_balance
            recompute_balance(session, account.id)
            counts["balances changed"] += account.current_balance != before
        if not apply:
            session.rollback()
    db.close()
    for label, value in counts.items():
        print(f"{label:24} {value}")
    if not apply:
        print("Dry run: nothing was saved. Use --apply to save.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--apply", action="store_true", help="save the changes")
    fix(cli.parse_args().apply)
