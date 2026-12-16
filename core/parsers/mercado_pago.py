"""Mercado Pago parser module."""

import logging
import re
from datetime import datetime

from core.parsers.base_parser import BaseBankParser
from core.timezone import parse_email_date
from models.transaction import TransactionCreate
from constants.banks import SupportedBanks


logger = logging.getLogger("expense_tracker")


class MercadoPagoParser(BaseBankParser):
    """Parser for Mercado Pago payment notification emails."""

    bank_name = SupportedBanks.MERCADO_PAGO

    SPEI_OUTGOING = "Tu transferencia fue enviada"

    def parse(self, email_message, email_id: str) -> TransactionCreate | None:
        """Parse a Mercado Pago email and return a Transaction if a supported type is found."""

        subject = self._decode_subject(email_message.get("subject", ""))
        body = email_message.get("body_plain", "")
        date = email_message.get("date", "")

        if not body:
            body = email_message.get("body_html", "")

        if self.SPEI_OUTGOING in subject:
            tx = self._parse_outgoing_transfer(body, date, email_id)
            return tx

        return None

    def _parse_outgoing_transfer(
        self, body_html: str, date: str, email_id: str
    ) -> TransactionCreate | None:
        """Parse an outgoing transfer notification from Mercado Pago email body."""
        amount = 0.0
        description = "Transferencia"
        datetime_obj = None

        amount_match = re.search(
            r"transferencia de\s*(?:<span[^>]*>)?\$\s*([\d,]+(?:\.\d{1,2})?)(?:</span>)?\.?",
            body_html,
            re.IGNORECASE | re.DOTALL,
        )
        if amount_match:
            amount_str = amount_match.group(1).replace(",", "")
            amount = float(amount_str)

        datetime_obj = parse_email_date(date)
        if datetime_obj is None:
            return None

        return TransactionCreate(
            bank_name=self.bank_name,
            email_id=email_id,
            date=datetime_obj,
            amount=amount,
            description=description,
            merchant=None,
            reference=None,
            type="expense",
        )
