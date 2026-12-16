"""Recover Hey Banco, Nu and Banorte transactions saved without amount or date.

Re-reads the emails kept in data/ with the current parsers. Only rows with a
zero amount or a missing date are touched. Dry run unless --apply is given;
applying first writes a backup copy of expenses.db.

    python tools/reparse_incomplete.py
    python tools/reparse_incomplete.py --apply
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# pylint: disable=wrong-import-position
from sqlmodel import col, select

from constants.banks import SupportedBanks
from core.parsers.banorte import BanorteParser
from core.parsers.hey_banco import HeyBancoParser
from core.parsers.nubank import NubankParser
from core.services.balance_delta import recompute_balance
from core.services.categorizer import Categorizer
from core.services.transaction_kind import infer_kind
from database.database import Database
from models.bank import Bank
from models.transaction import Transaction

DATA_DIR = _ROOT / "data"
DB_FILE = _ROOT / "expenses.db"


def load_body(email_id: str) -> str | None:
    """Return the saved email body, if it is still on disk."""
    for ext in (".html", ".txt"):
        path = DATA_DIR / f"{email_id}{ext}"
        if path.exists():
            return path.read_text(encoding="utf-8", errors="replace")
    return None


def guess_subject(bank: str, body: str) -> str:
    """Saved bodies have no subject, so recover it from the template text."""
    if bank == SupportedBanks.BANORTE:
        return BanorteParser.SPEI_OUTGOING
    if bank == SupportedBanks.NUBANK:
        if "transferencia fue realizada" in body:
            return NubankParser.SPEI_OUTGOING_SUBJECT
        return ""
    if "Recibiste una transferencia nacional SPEI" in body:
        return HeyBancoParser.SPEI_RECEPTION
    if "Solicitud de Pago de tu Tarjeta" in body:
        return HeyBancoParser.CREDIT_CARD_PAYMENT
    if "Transferencia Nacional SPEI" in body:
        return HeyBancoParser.SPEI_OUTGOING
    return HeyBancoParser.CREDIT_CARD_PURCHASE


def backup() -> Path:
    """Copy the database with SQLite's own backup, which is safe while in use."""
    dest = DB_FILE.with_name(f"expenses.backup-{datetime.now():%Y%m%d-%H%M%S}.db")
    source, target = sqlite3.connect(DB_FILE), sqlite3.connect(dest)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
    return dest


def reparse(apply: bool) -> None:
    """Recover incomplete rows and print a summary."""
    if apply:
        print(f"Backup: {backup()}")
    parsers = {
        SupportedBanks.HEY_BANCO: HeyBancoParser(),
        SupportedBanks.NUBANK: NubankParser(),
        SupportedBanks.BANORTE: BanorteParser(),
    }
    db = Database(f"sqlite:///{DB_FILE.as_posix()}")
    categorizer = Categorizer()
    counts: Counter = Counter()
    unresolved: list[str] = []
    with db.session() as session:
        rows = session.exec(
            select(Transaction, Bank)
            .join(Bank, col(Bank.id) == col(Transaction.bank_id))
            .where(
                col(Bank.name).in_([str(name) for name in parsers]),
                col(Transaction.source) == "email",
                (col(Transaction.amount) <= 0) | col(Transaction.date).is_(None),
            )
        ).all()
        for tx, bank in rows:
            body = load_body(tx.email_id)
            result = None
            if body is not None:
                message = {
                    "subject": guess_subject(bank.name, body),
                    "body_html": body,
                    "body_plain": body,
                }
                result = parsers[SupportedBanks(bank.name)].parse(message, tx.email_id)
            if result is None or result.amount <= 0 or result.date is None:
                counts[bank.name, "unresolved"] += 1
                unresolved.append(f"{tx.transaction_id} {tx.email_id}")
                continue
            counts[bank.name, "recovered"] += 1
            counts[bank.name, "added amount"] += round(result.amount - tx.amount, 2)
            if tx.type != result.type:
                counts[bank.name, "type changed"] += 1
                tx.type = result.type
                tx.kind = None
            tx.amount = result.amount
            tx.date = result.date
            if not (tx.description or "").strip():
                tx.description = result.description
                # The kind was guessed without a description.
                tx.kind = None
            tx.kind = infer_kind(tx)
            categorizer.apply_to_transaction(session, tx)
            session.add(tx)
            recompute_balance(session, tx.account_id)
        if not apply:
            session.rollback()
    db.close()
    for (bank_name, label), value in sorted(counts.items()):
        print(f"{bank_name:12} {label:16} {value:,.2f}" if "amount" in label
              else f"{bank_name:12} {label:16} {value}")
    print("Unresolved (id, email):", *unresolved, sep="\n  ")
    if not apply:
        print("Dry run: nothing was saved. Use --apply to save.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--apply", action="store_true", help="save the changes")
    reparse(cli.parse_args().apply)
