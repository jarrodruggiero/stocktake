"""Cash, read from Sundries and shown beside what the portfolio is worth.

Sundries has the accounts, so a balance is read from there and never typed here
(decisions.md #152). It is in no total, return or chart, where a deposit would
look like a gain.

Two people are involved, and neither can do the other's half: whoever runs the
install sets the address (`settings.LinkSettings`), because this server makes a
request to it, and the portfolio's owner pastes a read key made in Sundries,
because the figures are theirs.

What comes back is SAVED, dated. A page never waits on Sundries and never goes
blank because it is down: it shows the last figures, and when they were true.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select

from appcore.sibling import App, Client, LinkError, explain

from . import money, tenancy
from .models import ROW_ID_MAX, CashAccount, Link

log = logging.getLogger(__name__)

SUNDRIES = App(name="Sundries", noun="budget")
KEY = "sundries"          # `Link.app`, and its setting under `links:`

# Sundries' own words for an account that holds money. A card is what is owed, so
# it is left out, and so is a kind this version has never heard of.
KINDS = {"savings": "Savings", "everyday": "Everyday", "cash": "Cash"}

# One answer is kept at a time: two at once, from a double press or a press while
# the hourly fetch runs, would both add an account that is new.
_keeping = threading.Lock()


def link(db) -> Link | None:
    return db.scalar(select(Link).where(Link.app == KEY))


def accounts(db) -> list[CashAccount]:
    return list(db.scalars(select(CashAccount).order_by(CashAccount.name, CashAccount.id)))


# --------------------------------------------------------------------------- #
# What the dashboard says
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Held:
    total: Decimal
    as_at: dt.date            # the oldest balance in it: no part is older than this
    unknown: list[str]        # counted, with no balance recorded in Sundries
    failing: bool             # the last fetch didn't work, so nothing here is newer


def held(db) -> Held | None:
    """The accounts that count, added up. None when there is no figure to show."""
    found = link(db)
    counted = [row for row in accounts(db) if row.counted]
    known = [row for row in counted if row.balance is not None]
    # With no link they were saved in the instant it was cut, and stay as they are.
    if found is None or not known:
        return None
    return Held(total=sum(row.balance for row in known),
                as_at=min(row.as_at for row in known),
                unknown=[row.name for row in counted if row.balance is None],
                failing=found.problem is not None)


# --------------------------------------------------------------------------- #
# Connecting
# --------------------------------------------------------------------------- #

def client(settings, key: str, remote_id: int | None = None) -> Client:
    if not settings.links.sundries:
        raise LinkError("Sundries has no address yet. It is set in Admin → Settings.")
    return Client(SUNDRIES, settings.links.sundries, key, remote_id)


def budget(settings, key: str) -> tuple[int, str]:
    """The budget a key reads: its id and its name. A key in Sundries is to one
    budget, so there is nothing to choose."""
    reaches = client(settings, key).tenants()
    if not reaches:
        raise LinkError("That key doesn't reach any budget.")
    return _row_id(reaches[0]["id"]), _fitted(reaches[0]["name"], Link.remote_name)


def connect(db, key: str, reads: tuple[int, str], user_id: int) -> None:
    """Keep a key that worked, in place of the last one and everything it read."""
    disconnect(db)
    db.flush()
    remote_id, remote_name = reads
    db.add(tenancy.owned(db, Link(app=KEY, key=key, created_by=user_id,
                                  remote_id=remote_id, remote_name=remote_name)))


def disconnect(db) -> None:
    """Forget the key, and the accounts with it: with nothing fetching them they
    would only grow older on the dashboard."""
    for row in [link(db), *accounts(db)]:
        if row is not None:
            db.delete(row)


def count(db, ids: list[int]) -> None:
    """Which accounts are money this portfolio has: these, and no others."""
    for row in accounts(db):
        row.counted = row.id in ids


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #

def read(asking: Client) -> list[dict]:
    """The accounts that hold money. Anything wrong with one refuses them all: a
    total with an account missing looks like any other total."""
    sent = [_account(one) for one in asking.get("accounts")["accounts"]]
    return [one for one in sent if one["kind"] in KINDS]


def _account(one: dict) -> dict:
    balance = one["balance"]
    if balance is not None:
        balance = money.parse(balance, CashAccount.balance)
    return {"remote_id": _row_id(one["id"]),
            "name": _fitted(one["name"], CashAccount.name),
            "kind": _fitted(one["kind"], CashAccount.kind),
            "balance": balance,
            # A balance has to come with the day it was true.
            "as_at": None if balance is None else dt.date.fromisoformat(one["as_at"])}


def _row_id(value) -> int:
    """An id its column can hold. `True` is an int to Python alone."""
    if type(value) is not int or not 1 <= value <= ROW_ID_MAX:
        raise ValueError(f"{value!r} is not an id")
    return value


def _fitted(text: str, column) -> str:
    """As much of it as the column holds, and nothing Postgres refuses."""
    return text.replace("\x00", "")[:column.type.length]


def store(db, sent: list[dict]) -> None:
    """What Sundries sent, and nothing it no longer does. Whether an account counts
    is only decided here the first time it is seen: after that it is the owner's."""
    kept = {row.remote_id: row for row in accounts(db)}
    for one in sent:
        row = kept.pop(one["remote_id"], None)
        if row is None:
            row = tenancy.owned(db, CashAccount(counted=one["kind"] == "savings"))
            db.add(row)
        for column, value in one.items():
            setattr(row, column, value)
    for gone in kept.values():
        db.delete(gone)


def sync(session_factory, settings, portfolio_id: int) -> str | None:
    """Fetch for one portfolio. The problem, or None when it worked.

    Three short pieces rather than one transaction, because the middle one waits
    on somebody else's server, and on SQLite that would stop every write.
    """
    with tenancy.portfolio_session(session_factory, portfolio_id) as db:
        found = link(db)
        if found is None:
            return "Sundries isn't connected."
        found.tried_at = dt.datetime.now(dt.timezone.utc)
        asked = found.key, found.remote_id
    try:
        sent = read(client(settings, *asked))
        with _keeping, tenancy.portfolio_session(session_factory, portfolio_id) as db:
            found = link(db)
            if not _still(found, asked):
                return "Sundries isn't connected."
            store(db, sent)
            found.synced_at, found.problem = dt.datetime.now(dt.timezone.utc), None
        return None
    except Exception as exc:
        problem = explain(SUNDRIES, exc)
    log.warning("fetching from Sundries failed: %s", problem)
    with tenancy.portfolio_session(session_factory, portfolio_id) as db:
        found = link(db)
        if _still(found, asked):
            found.problem = problem[:Link.problem.type.length]
    return problem


def _still(found: Link | None, asked: tuple) -> bool:
    """Whether what was asked is what is connected now. It can have been cut, or
    given another key, while Sundries was answering."""
    return found is not None and (found.key, found.remote_id) == asked


def sync_all(session_factory, settings) -> dict[str, int]:
    """Every portfolio that has it connected, one after another: they are few, and
    they are all asking the same small server."""
    with tenancy.unscoped_session(session_factory) as db:
        wanted = db.scalars(select(Link.portfolio_id).order_by(Link.id)).all()
    done = {"worked": 0, "failed": 0}
    for portfolio_id in wanted:
        done["failed" if sync(session_factory, settings, portfolio_id) else "worked"] += 1
    return done
