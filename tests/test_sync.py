"""Incremental sync against a fake Gmail service."""

import base64
from datetime import datetime
from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from googleapiclient.errors import HttpError
from sqlmodel import select

import main
from core import fetch_emails, sync
from core.parsers.nubank import NubankParser
from core.sync import EmailSync
from core.timezone import parse_email_date
from database.database import Database
from models.transaction import Transaction


def _email(subject, body, sender="nu@nu.com.mx"):
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["Date"] = "Tue, 01 Dec 2026 03:00:00 +0000"
    message.set_content(body)
    return message


def _transfer(amount="$100.00", printed="30/11/2026"):
    return _email(
        NubankParser.SPEI_OUTGOING_SUBJECT, f"Monto: {amount}\nFecha: {printed}\nHora: 21:00"
    )


class FakeGmail:
    """Implements the chained calls used by fetch_emails."""

    def __init__(self, emails):
        self.emails = emails
        self.downloads = []

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **_):
        data = {"messages": [{"id": key} for key in self.emails]}
        return SimpleNamespace(execute=lambda **_: data)

    def get(self, id, **_):  # pylint: disable=redefined-builtin
        def execute(**_):
            self.downloads.append(id)
            item = self.emails[id]
            if isinstance(item, int):
                raise HttpError(SimpleNamespace(status=item, reason="x"), b"")
            return {"raw": base64.urlsafe_b64encode(item.as_bytes()).decode()}

        return SimpleNamespace(execute=execute)


@pytest.fixture(name="db")
def _db(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_emails, "DATA_FOLDER", tmp_path)
    db = Database("sqlite://")
    yield db
    db.close()


def _run(db, gmail):
    gmail.downloads.clear()
    return EmailSync(db, gmail).run("q").to_dict()


def test_second_sync_downloads_nothing(db):
    gmail = FakeGmail({"a": _transfer(), "b": _email("Promoción", "hola")})
    assert _run(db, gmail) == {"new": 1, "skipped": 0, "ignored": 1, "failed": 0}
    assert _run(db, gmail) == {"new": 0, "skipped": 2, "ignored": 0, "failed": 0}
    assert gmail.downloads == []


def test_new_parser_version_rereads_only_ignored(db, monkeypatch):
    gmail = FakeGmail({"a": _transfer(), "b": _email("Promoción", "hola")})
    _run(db, gmail)
    monkeypatch.setattr(sync, "PARSER_VERSION", sync.PARSER_VERSION + 1)
    _run(db, gmail)
    assert gmail.downloads == ["b"]


def test_bad_email_does_not_stop_the_rest_and_is_retried(db):
    # An unknown month makes the Nu parser raise.
    gmail = FakeGmail(
        {
            "bad": _transfer(printed="30/XXX/2026"),
            "zero": _transfer(amount="?"),
            "missing": 404,
            "ok": _transfer(),
        }
    )
    assert _run(db, gmail) == {"new": 1, "skipped": 0, "ignored": 0, "failed": 3}
    gmail.emails["bad"] = _transfer()
    assert _run(db, gmail) == {"new": 1, "skipped": 1, "ignored": 0, "failed": 2}


def test_gmail_outage_stops_but_keeps_progress(db):
    gmail = FakeGmail({"ok": _transfer(), "down": 503})
    with pytest.raises(HttpError):
        _run(db, gmail)
    gmail.emails["down"] = _transfer()
    assert _run(db, gmail) == {"new": 1, "skipped": 1, "ignored": 0, "failed": 0}


def test_missing_date_uses_email_header_in_local_time(db):
    gmail = FakeGmail({"a": _transfer(printed="?")})
    _run(db, gmail)
    with db.session() as session:
        assert session.exec(select(Transaction)).one().date == datetime(2026, 11, 30, 21)


def test_header_date_respects_old_daylight_saving():
    assert parse_email_date("Fri, 01 Jul 2022 12:00:00 +0000 (UTC)") == datetime(2022, 7, 1, 7)
    assert parse_email_date("") is None


def test_sync_rejects_a_second_run():
    with main._sync_lock:  # pylint: disable=protected-access
        with pytest.raises(main.SyncInProgressError):
            main.run_sync()
