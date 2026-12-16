"""Purchases go to the card type named in the description."""

import pytest

from constants.account_types import AccountTypeName
from core.services.account_service import AccountService
from core.services.transaction_service import TransactionService
from database.database import Database
from models.account import AccountCreate
from models.transaction import TransactionCreate


@pytest.mark.parametrize("suffix, expected", [("credit", "TDC"), ("debit", "Cuenta")])
def test_hey_purchase_is_assigned_by_card_type(suffix, expected):
    db = Database("sqlite://")
    for name, kind in (
        ("TDC", AccountTypeName.CREDIT_CARD),
        ("Cuenta", AccountTypeName.CHECKING),
    ):
        AccountService(db).create_account(
            AccountCreate(name=name, bank_name="hey_banco", account_type=kind)
        )
    service = TransactionService(db)
    tx_id = service.save_transaction(
        TransactionCreate(
            bank_name="hey_banco",
            amount=10,
            type="expense",
            description=f"TIENDA {suffix}_card_purchase",
        )
    )
    assert service.get_transaction(tx_id)["account_name"] == expected
    db.close()
