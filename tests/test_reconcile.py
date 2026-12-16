"""Tests for pairing and merging statement rows with email rows."""

from datetime import date, datetime

from sqlmodel import select

from core.services.reconcile import pair_matches
from core.services.statement_service import StatementService
from database.database import Database
from models.account import Account
from models.account_type import AccountType
from models.bank import Bank
from models.category import Category
from models.statement import Statement
from models.transaction import Transaction


def _tx(**overrides):
    data = {
        "email_id": "x",
        "bank_id": 1,
        "date": datetime(2026, 7, 10),
        "amount": 210.0,
        "description": "Transferencia",
        "type": "expense",
        "kind": "transfer",
    }
    return Transaction(**{**data, **overrides})


def test_income_is_not_paired_with_expense_of_same_amount():
    income = _tx(type="income", kind="income", description="Ana Transferencia")
    expense = _tx(description="Ana Transferencia")
    email = _tx()
    pairs = pair_matches([income, expense], [email])
    assert len(pairs) == 1
    assert pairs[0][0] is expense


def test_merge_keeps_purchase_kind_and_manual_category():
    db = Database("sqlite://")
    with db.session() as session:
        bank = Bank(name="nubank")
        session.add(bank)
        session.flush()
        account_type = session.exec(select(AccountType)).first()
        category = session.exec(select(Category)).first()
        account = Account(
            name="Nu", bank_id=bank.id, account_type_id=account_type.id, current_balance=500.0
        )
        session.add(account)
        session.flush()
        statement = Statement(
            account_id=account.id,
            source="upload",
            status="parsed",
            period_start=date(2026, 7, 1),
            period_end=date(2026, 7, 31),
        )
        session.add(statement)
        session.flush()
        session.add(
            _tx(
                email_id=f"stmt:{statement.id}:0",
                bank_id=bank.id,
                account_id=account.id,
                source="statement",
                description="Ana capuccino",
                kind="purchase",
                category_id=category.id,
                category_source="manual",
                category_locked=True,
                balance_applied=True,
            )
        )
        session.add(_tx(email_id="mail", bank_id=bank.id))
        ids = (statement.id, account.id, category.id)

    assert StatementService(db).apply_reconcile(ids[0])["merged"] == 1
    with db.session() as session:
        row = session.exec(select(Transaction)).one()
        assert (row.email_id, row.kind, row.account_id) == ("mail", "purchase", ids[1])
        assert (row.category_id, row.category_locked) == (ids[2], True)
        assert session.get(Account, ids[1]).current_balance == 500.0
    db.close()
