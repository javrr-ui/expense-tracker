"""Tests for Nu email templates (synthetic data)."""

from datetime import datetime

import pytest

from core.parsers.nubank import NubankParser


def _parse(subject: str, body: str):
    message = {
        "subject": subject,
        "body_plain": body,
        "date": "Fri, 29 May 2026 14:55:00 +0000",
    }
    return NubankParser().parse(message, "id1")


@pytest.mark.parametrize("printed", ["05/06/2026", "05/JUN/2026"])
def test_outgoing_transfer_date_formats(printed):
    body = f"<br>Monto: $1,402.00<br>Fecha: {printed}<br>Hora: 08:55</div>"
    tx = _parse(NubankParser.SPEI_OUTGOING_SUBJECT, body)
    assert (tx.amount, tx.type) == (1402.0, "expense")
    assert tx.date == datetime(2026, 6, 5, 8, 55)


def test_reception_uses_central_mexico_time():
    tx = _parse(NubankParser.SPEI_RECEPTION_SUBJECT, "Recibiste $50.00")
    assert (tx.amount, tx.date) == (50.0, datetime(2026, 5, 29, 8, 55))
