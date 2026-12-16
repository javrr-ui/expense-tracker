"""Tests for Hey Banco email templates (synthetic data)."""

from datetime import datetime

import pytest

from core.parsers.hey_banco import HeyBancoParser


def _parse(subject: str, body: str):
    return HeyBancoParser().parse({"subject": subject, "body_html": body}, "id1")


def _rows(*pairs) -> str:
    return "".join(f"<h4 style='x'>{a}</h4>\n<h4 style='y'>{b}</h4>" for a, b in pairs)


@pytest.mark.parametrize(
    "card, suffix",
    [("Credito", "credit_card_purchase"), ("Debito", "debit_card_purchase")],
)
def test_purchase_template_until_2024(card, suffix):
    body = (
        f"<h4>La transacci&oacute;n que realizaste con tu Tarjeta de {card} Hey fue exitosa.</h4>"
        + _rows(
            ("Comercio en donde se hizo la compra ", "TIENDA      DEMO"),
            ("Monto de compra ", "$1,024.50"),
            ("Fecha y hora de la transacci&oacute;n", "05/10/2024 - 00:13 hrs"),
        )
    )
    tx = _parse(HeyBancoParser.CREDIT_CARD_PURCHASE, body)
    assert tx.amount == 1024.50
    assert tx.date == datetime(2024, 10, 5, 0, 13)
    assert tx.description == f"TIENDA DEMO {suffix}"
    assert tx.type == "expense"


def test_current_purchase_template():
    body = "con tu <b>Cr&eacute;dito</b>" + _rows(
        ("Comercio:", "CAFE DEMO"),
        ("Cantidad:", "$85.00"),
        ("Fecha y hora de la transacci&oacute;n:", "03/02/2026 - 18:40 hrs"),
    )
    tx = _parse(HeyBancoParser.CREDIT_CARD_PURCHASE, body)
    assert (tx.amount, tx.date) == (85.0, datetime(2026, 2, 3, 18, 40))
    assert tx.description == "CAFE DEMO credit_card_purchase"


def test_spei_reception_2026_template():
    body = "Recibiste una transferencia nacional SPEI" + _rows(
        ("Cantidad:", "1500.00"),
        ("Clave de rastreo:", "ABC123"),
        ("Concepto:", "Renta"),
        ("Referencia:", "140526"),
        ("Fecha y hora de aplicaci&oacute;n:", "14 May 2026 15:03:00 PM"),
    )
    tx = _parse(HeyBancoParser.SPEI_RECEPTION, body)
    assert (tx.amount, tx.type, tx.description) == (1500.0, "income", "Renta")
    assert tx.date == datetime(2026, 5, 14, 15, 3)


def test_spei_reception_under_alerts_subject_is_income():
    body = "Recibiste una transferencia nacional SPEI" + _rows(
        ("Cantidad", "$1,187.00"),
        ("Concepto pago:", "demo"),
        ("Referencia:", "1"),
        ("Fecha de aplicaci&oacute;n:", "05/08/2022 14:45:46"),
    )
    tx = _parse(HeyBancoParser.CREDIT_CARD_PURCHASE, body)
    assert (tx.amount, tx.type) == (1187.0, "income")
    assert tx.date == datetime(2022, 8, 5, 14, 45, 46)


def test_outgoing_transfer_under_one_peso_and_solicitud_date():
    body = (
        "Monto: $.39 pesos Concepto de Pago: <span>demo</span>"
        "Fecha de solicitud: <span>24 septiembre 2020 05:52 PM</span>"
    )
    tx = _parse(HeyBancoParser.SPEI_OUTGOING, body)
    assert (tx.amount, tx.date) == (0.39, datetime(2020, 9, 24, 17, 52))


@pytest.mark.parametrize(
    "body",
    [
        "La compra que realizaste fue rechazada por Vigencia de tarjeta expirada.",
        "Tu fecha de vencimiento se renovar&aacute;",
        "Conoce tu nueva fecha de vencimiento",
    ],
)
def test_non_transactions_are_ignored(body):
    assert _parse(HeyBancoParser.CREDIT_CARD_PURCHASE, body) is None
