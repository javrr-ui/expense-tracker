"""Tests for Banorte email templates (synthetic data)."""

from datetime import datetime

from core.parsers.banorte import BanorteParser


def _parse(body):
    message = {"subject": BanorteParser.SPEI_OUTGOING, "body_html": body}
    return BanorteParser().parse(message, "id1")


def test_sent_template():
    tx = _parse(
        "<span>Enviaste</span><div>&#8202;</div><span>$1,066.50 MN </span>"
        "<b>Fecha y hora:</b> 05/Dic/2026 a las 13:22:51 horas"
        "<b>Comisi&oacute;n m&aacute;s IVA:</b> $0.00 MN"
    )
    assert (tx.amount, tx.type) == (1066.50, "expense")
    assert tx.date == datetime(2026, 12, 5, 13, 22, 51)
    assert "SPEI" in tx.description


def test_previous_template():
    tx = _parse(
        'Importe: </td><td nowrap="nowrap">$200.00 MN</td>'
        'Operación: </td><td align="left" nowrap="nowrap">SPEI</td>'
        'Fecha de Operación: </td><td nowrap="nowrap">16/May/2025</td>'
        'Hora de Operación: </td><td nowrap="nowrap">12:35:13 horas</td>'
    )
    assert (tx.amount, tx.date) == (200.0, datetime(2025, 5, 16, 12, 35, 13))
