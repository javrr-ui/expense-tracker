"""Derive an account balance from its anchor snapshot plus later transactions.

The balance is always recomputed, never nudged, so editing, deleting or
importing in any order gives the same result.

`account.last_snapshot_at` selects the anchor snapshot. It is not simply the
newest one: a manual balance always becomes the anchor, while a statement only
does so when its closing date is not older than the current anchor.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session, col, desc, select

from constants.account_types import is_liability_type
from core.services.transaction_kind import infer_kind
from core.timezone import local_now
from models.account import Account
from models.account_type import AccountType
from models.balance_snapshot import BalanceSnapshot
from models.transaction import Transaction

INITIAL_BALANCE_NOTE = "Saldo inicial"


def _book_amount(tx: Transaction) -> float:
    currency = (getattr(tx, "currency", None) or "MXN").upper()
    if currency == "MXN":
        return abs(float(tx.amount or 0))
    mxn = getattr(tx, "amount_mxn", None)
    return abs(float(mxn)) if mxn else 0.0


def signed_amount(tx: Transaction, liability: bool) -> float:
    kind = tx.kind or infer_kind(tx)
    amount = _book_amount(tx)
    if liability:
        if kind in {"payment", "income"} or tx.type == "income":
            return -amount
        return amount
    if kind == "income" or tx.type == "income":
        return amount
    return -amount


def get_anchor(session: Session, account: Account) -> BalanceSnapshot | None:
    """Return the snapshot the current balance is based on."""
    if account.last_snapshot_at is None:
        return None
    return session.exec(
        select(BalanceSnapshot)
        .where(
            BalanceSnapshot.account_id == account.id,
            BalanceSnapshot.as_of == account.last_snapshot_at,
        )
        .order_by(desc(col(BalanceSnapshot.id)))
    ).first()


def statement_can_anchor(session: Session, account: Account, closing: datetime) -> bool:
    """Whether a statement closing at `closing` should set the current balance."""
    if account.last_snapshot_at is None or closing >= account.last_snapshot_at:
        return True
    anchor = get_anchor(session, account)
    # An account created without a balance: any real statement beats the zero.
    return anchor is not None and anchor.note == INITIAL_BALANCE_NOTE and anchor.amount == 0


def recompute_balance(session: Session, account_id: int | None) -> None:
    """Set current_balance to the anchor plus every transaction after it."""
    if account_id is None:
        return
    session.flush()
    account = session.get(Account, account_id)
    if account is None:
        return
    anchor = get_anchor(session, account)
    if anchor is None:
        # Legacy account without snapshots: what it shows today is the base.
        account.last_snapshot_at = local_now()
        anchor = BalanceSnapshot(
            account_id=account_id,
            amount=account.current_balance,
            as_of=account.last_snapshot_at,
            source="manual",
            note=INITIAL_BALANCE_NOTE,
        )
        session.add(anchor)

    account_type = session.get(AccountType, account.account_type_id)
    liability = is_liability_type(account_type.name) if account_type else False
    # Rows backed by a statement are already part of its closing balance.
    rows = session.exec(
        select(Transaction).where(
            Transaction.account_id == account_id,
            Transaction.source != "statement",
            col(Transaction.statement_id).is_(None),
            (col(Transaction.date) > anchor.as_of) | col(Transaction.balance_applied),
        )
    ).all()
    balance = anchor.amount
    for tx in rows:
        counts = tx.date is not None and tx.date.replace(tzinfo=None) > anchor.as_of
        if counts:
            balance += signed_amount(tx, liability)
        if tx.balance_applied != counts:
            tx.balance_applied = counts
            session.add(tx)
    if liability:
        balance = max(0.0, balance)
    balance = round(balance, 2)
    if account.current_balance != balance:
        account.current_balance = balance
        account.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    session.add(account)
    session.flush()
