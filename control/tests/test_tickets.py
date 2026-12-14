from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from control import db
from control.tickets import TicketStore, hash_ticket, mint_token, ticket_compare


def test_mint_token_at_least_128_bits() -> None:
    tok = mint_token()
    assert len(tok) >= 16


def test_hash_and_constant_time_compare() -> None:
    pepper = "pepper-32chars-for-ticket-tests"
    a = hash_ticket("abc", pepper=pepper)
    b = hash_ticket("abc", pepper=pepper)
    assert ticket_compare(a, b)
    assert not ticket_compare(a, hash_ticket("def", pepper=pepper))


def test_single_use_and_expiry(tmp_path: Path) -> None:
    store = db.connect(tmp_path / "t.db")
    tickets = TicketStore(store, pepper="ticket-pepper-32char-value", ttl_seconds=1)
    issued = tickets.issue("gbl_test0001")
    assert tickets.validate("gbl_test0001", issued.token)
    assert tickets.consume("gbl_test0001", issued.token)
    assert not tickets.consume("gbl_test0001", issued.token)
    time.sleep(1.1)
    issued2 = tickets.issue("gbl_test0001")
    expired = issued2.expires_at + timedelta(seconds=1)
    assert not tickets.validate("gbl_test0001", issued2.token, now=expired)