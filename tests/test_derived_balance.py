"""Balances derive from the anchor snapshot; deletions survive a sync."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest

from constants.account_types import AccountTypeName
from core.services import statement_service
from core.services.account_service import AccountService
from core.services.statement_service import StatementService
from core.services.transaction_service import TransactionService
from database.database import Database
from models.account import AccountCreate, BalanceUpdate
from models.transaction import TransactionCreate, TransactionUpdate


class Env:
    """One credit card with a manual balance of 1000 on 2026-10-31."""

    def __init__(self, db, monkeypatch):
        self.db = db
        self.accounts = AccountService(db)
        self.txs = TransactionService(db)
        self.statements = StatementService(db)
        self.monkeypatch = monkeypatch
        self.id = self.new_account("Tarjeta", 1000)
        self.accounts.set_balance(
            self.id, BalanceUpdate(amount=1000, as_of=datetime(2026, 10, 31, 12))
        )

    def new_account(self, name, balance, kind=AccountTypeName.CREDIT_CARD):
        return self.accounts.create_account(
            AccountCreate(
                name=name, bank_name="nubank", account_type=kind, current_balance=balance
            )
        ).id

    def balance(self, account_id=None):
        return self.accounts.get_account(account_id or self.id).current_balance

    def tx(self, email_id="e1", day=datetime(2026, 11, 5), **extra):
        data = {
            "email_id": email_id,
            "bank_name": "nubank",
            "amount": 100,
            "description": "OXXO",
            "type": "expense",
            "kind": "purchase",
            "date": day,
            "account_id": self.id,
        }
        return self.txs.save_transaction(TransactionCreate(**{**data, **extra}))

    def parsed(self, closing, period_end, lines=(), minimum=None):
        result = SimpleNamespace(
            raw_text="",
            period_start=period_end.replace(day=1) if period_end else None,
            period_end=period_end,
            previous_balance=None,
            closing_balance=closing,
            minimum_payment=minimum,
            due_date=None,
            lines=list(lines),
        )
        self.monkeypatch.setattr(
            statement_service, "_parse_statement_text", lambda *_: result
        )

    def upload(self, closing, period_end, account_id=None, **extra):
        self.parsed(closing, period_end, **extra)
        return self.statements.upload(account_id or self.id, "a.pdf", b"x")


@pytest.fixture(name="env")
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(statement_service, "STATEMENTS_DIR", tmp_path)
    monkeypatch.setattr(statement_service, "extract_pdf_text", lambda *_: "")
    db = Database("sqlite://")
    yield Env(db, monkeypatch)
    db.close()


def test_changing_kind_recomputes_balance(env):
    tx_id = env.tx()
    assert env.balance() == 1100
    env.txs.update_transaction(tx_id, TransactionUpdate(kind="payment"))
    assert env.balance() == 900
    env.txs.delete_transaction(tx_id)
    assert env.balance() == 1000


def test_changing_date_and_account_recomputes_balance(env):
    other = env.new_account("Otra", 500)
    env.accounts.set_balance(
        other, BalanceUpdate(amount=500, as_of=datetime(2026, 10, 31, 12))
    )
    tx_id = env.tx()
    env.txs.update_transaction(tx_id, TransactionUpdate(account_id=other))
    assert (env.balance(), env.balance(other)) == (1000, 600)
    env.txs.update_transaction(tx_id, TransactionUpdate(date=datetime(2026, 10, 1)))
    assert env.balance(other) == 500


def test_statement_keeps_purchases_made_after_closing(env):
    env.tx("before", datetime(2026, 11, 20))
    env.tx("after", datetime(2026, 12, 2))
    env.upload(1150, date(2026, 11, 30))
    assert env.balance() == 1250


def test_deleting_transaction_before_closing_keeps_balance(env):
    tx_id = env.tx()
    env.upload(1100, date(2026, 11, 30))
    env.txs.delete_transaction(tx_id)
    assert env.balance() == 1100


def test_old_statement_does_not_replace_balance_or_minimum(env):
    env.upload(1100, date(2026, 11, 30), minimum=90)
    env.upload(300, date(2026, 7, 31), minimum=10)
    account = env.accounts.get_account(env.id)
    assert (account.current_balance, account.minimum_payment) == (1100, 90)
    assert 300 in [snapshot.amount for snapshot in account.snapshots]


def test_statement_without_period_does_not_touch_balance(env):
    statement = env.upload(167.8, None)
    assert env.balance() == 1000
    assert "periodo" in statement.error


def test_statement_replaces_empty_initial_balance(env):
    empty = env.new_account("Sin saldo", 0)
    env.upload(800, date(2026, 1, 31), account_id=empty)
    assert env.balance(empty) == 800


def test_row_matched_by_statement_is_not_counted_twice(env):
    # Emails may be dated one day after the statement's own date.
    env.tx("late", datetime(2026, 12, 1, 2))
    line = SimpleNamespace(
        date=date(2026, 11, 30), amount=100, description="OXXO", kind="purchase"
    )
    env.upload(1100, date(2026, 11, 30), lines=[line])
    assert env.balance() == 1100


def test_parsing_again_does_not_duplicate_snapshot(env):
    statement = env.upload(1100, date(2026, 11, 30))
    count = len(env.accounts.get_account(env.id).snapshots)
    env.parsed(1120, date(2026, 11, 29))
    env.statements.parse(statement.id)
    account = env.accounts.get_account(env.id)
    assert (len(account.snapshots), account.current_balance) == (count, 1120)


def test_deleted_email_is_not_imported_again(env):
    env.txs.delete_transaction(env.tx("gone"))
    assert env.tx("gone") is None
    assert env.txs.count_transactions() == 0
    assert env.tx("other") is not None
