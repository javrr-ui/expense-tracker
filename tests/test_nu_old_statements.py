"""Nu card statements emailed from 2020 to 2023 (synthetic data)."""

from datetime import date
from email.header import Header
from email.message import EmailMessage

import pytest
from sqlmodel import select

from constants.account_types import AccountTypeName
from core import fetch_emails
from core.parsers.statements.nubank import parse_nu_statement_text
from core.services import statement_service
from core.services.account_service import AccountService
from core.services.statement_service import StatementService, is_statement_attachment
from core.sync import EmailSync
from database.database import Database
from models.account import AccountCreate
from models.statement import Statement
from models.transaction import Transaction

TEXT = """
Periodo 14 DIC - 14 ENE (31 días)
Fecha de corte 14 ENE 2021
Fecha límite de pago 25 ENE 2021
Saldo total del periodo Pago para no generar intereses $1,400
$1,400
Pago mínimo $96.52
Saldo al corte del periodo anterior (DIC 2020) $1,000.00
Saldo total del periodo $1,400.00
TRANSACCIONES DE 14 DIC A 14 ENE (31 DÍAS) MONTOS EN PESOS MEXICANOS
16 DIC ¡Muchas gracias! Pago a tu tarjeta de crédito - $500.00
18 DIC Servicio Tienda Demo $300.00
18 DIC Servicio Tienda Demo $300.00
Cambio(MXN 1.00 = $1) MXN 300.00
02 ENE Devolución - $50.00
03 ENE Ajuste Abono por plan de pagos fijos - $100.00
03 ENE Ajuste Abono por plan de pagos fijos $0.00
04 ENE Otros Plan de pagos fijos enero - 1/3 $400.00
14 ENE Ajuste Ajuste de intereses $50.00
Saldo final del periodo $1,400.00
18 DIC Compra dif... $999.00 39.00% 3/7 $269.47
"""


def test_parses_header_years_and_kinds():
    parsed = parse_nu_statement_text(TEXT)
    assert (parsed.period_start, parsed.period_end) == (date(2020, 12, 14), date(2021, 1, 14))
    assert parsed.due_date == date(2021, 1, 25)
    assert (parsed.previous_balance, parsed.closing_balance) == (1000.0, 1400.0)
    assert parsed.minimum_payment == 96.52
    assert [(item.date, item.description, item.kind) for item in parsed.lines] == [
        (date(2020, 12, 16), "Pago a tu tarjeta de crédito", "payment"),
        (date(2020, 12, 18), "Tienda Demo", "purchase"),
        (date(2020, 12, 18), "Tienda Demo", "purchase"),
        (date(2021, 1, 2), "Devolución", "income"),
        (date(2021, 1, 3), "Abono por plan de pagos fijos", "transfer"),
        (date(2021, 1, 4), "Plan de pagos fijos enero - 1/3", "transfer"),
        (date(2021, 1, 14), "Ajuste de intereses", "fee"),
    ]


def test_negative_closing_balance():
    text = TEXT.replace("(DIC 2020) $1,000.00", "(DIC 2020) - $405.00").replace(
        "periodo $1,400.00\nTRANS", "periodo - $5.00\nTRANS"
    )
    assert parse_nu_statement_text(text).closing_balance == -5.0


def test_rejects_statement_that_does_not_add_up():
    with pytest.raises(ValueError, match="no cuadran"):
        parse_nu_statement_text(TEXT.replace("02 ENE Devolución - $50.00\n", ""))


def test_contracts_are_not_statements():
    assert is_statement_attachment("Ya puedes pagar", "Nubank_2021-03-24.pdf", b"x")
    assert is_statement_attachment("El Estado de cuenta está aquí", "a.pdf", b"x")
    assert not is_statement_attachment("El contrato de tu tarjeta", "contrato-nu.pdf", b"x")


@pytest.fixture(name="db")
def _db(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_emails, "DATA_FOLDER", tmp_path)
    monkeypatch.setattr(statement_service, "STATEMENTS_DIR", tmp_path / "st")
    monkeypatch.setattr(statement_service, "extract_pdf_text", lambda *_: TEXT)
    db = Database("sqlite://")
    AccountService(db).create_account(
        AccountCreate(
            name="Nu",
            bank_name="nubank",
            account_type=AccountTypeName.CREDIT_CARD,
            current_balance=5000,
        )
    )
    yield db
    db.close()


def _message(subject, filename):
    message = EmailMessage()
    message["Subject"] = Header(subject, "utf-8").encode()
    message["From"] = "nu@nu.com.mx"
    message.set_content("hola")
    message.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename=filename)
    return message


def test_sync_imports_statement_once_and_settles_every_email(db, monkeypatch):
    emails = {
        "first": _message("El Estado de cuenta está aquí 🙂", "adjunto.pdf"),
        "reminder": _message("Mañana es tu fecha límite de pago", "Nu_2021-01-24.pdf"),
        "contract": _message("El contrato de tu tarjeta", "contrato-nu.pdf"),
    }
    monkeypatch.setattr("core.sync.list_messages", lambda *_, **__: [{"id": i} for i in emails])
    monkeypatch.setattr("core.sync.get_message", lambda _, email_id: emails[email_id])
    assert EmailSync(db, None).run("q").ignored == 3
    assert EmailSync(db, None).run("q").skipped == 3
    with db.session() as session:
        assert len(session.exec(select(Statement)).all()) == 1
        assert len(session.exec(select(Transaction)).all()) == 7
    assert AccountService(db).list_accounts()[0].current_balance == 5000


def test_uploading_the_same_period_twice_is_rejected(db):
    account_id = AccountService(db).list_accounts()[0].id
    service = StatementService(db)
    service.upload(account_id, "a.pdf", b"x")
    with pytest.raises(ValueError, match="Ya está importado"):
        service.upload(account_id, "b.pdf", b"x")
    assert len(service.list_statements()) == 1
