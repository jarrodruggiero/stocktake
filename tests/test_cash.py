"""Cash from Sundries: connecting to a budget there, what counts, what the
dashboard says, and what it says when a fetch goes wrong.

Every way an answer can fail to arrive is appcore's, and tested there. Here it
is one of each kind, and everything that can be wrong inside one that did.
"""

from __future__ import annotations

import datetime as dt
import html
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from test_api import bearer, issue_key

import factories as fac
from app import cash, clock, tenancy
from app.models import CashAccount, Link, Portfolio, PortfolioMember, User, UserSession
from appcore import sibling
from test_routes import bind_to_only_portfolio, make_login, reading, session_csrf

HTML = {"accept": "text/html"}
APPS = "/admin/apps"
ADDRESS = "http://sundries.example.test:8001"       # as conftest has it

SAVINGS = {"id": 1, "name": "Rainy day", "kind": "savings", "balance": "5400.00",
           "as_at": "2026-07-30"}
EVERYDAY = {"id": 2, "name": "Groceries", "kind": "everyday", "balance": "310.25",
            "as_at": "2026-07-12"}
CARD = {"id": 3, "name": "Rewards card", "kind": "card", "balance": "-820.00",
        "as_at": "2026-07-30"}
JAR = {"id": 4, "name": "Coin jar", "kind": "cash", "balance": None, "as_at": None}


@pytest.fixture
def sundries(sundries):
    """With an account of every kind there is."""
    sends(sundries, SAVINGS, EVERYDAY, CARD, JAR)
    return sundries


@pytest.fixture
def home(client, session_factory, sundries):
    """The owner's browser, with a holding, so the dashboard has its figures."""
    make_login(client, session_factory)
    with session_factory() as s:
        bind_to_only_portfolio(s)
        acme = fac.make_instrument(s, "ACME")
        fac.add_prices(s, acme, [(clock.today(), "1.50")])
        fac.add_trade(s, acme, "2026-01-05", "buy", 100, "1.00")
        s.commit()
    return client


def sends(others, *accounts) -> None:
    others.answers["sundries/accounts"] = {"accounts": list(accounts)}


def post(client, session_factory, path, **data):
    return client.post(f"{APPS}/sundries/{path}", headers=HTML, follow_redirects=False,
                       data={"_csrf": session_csrf(session_factory), **data})


def connect(client, session_factory, key="snd_key"):
    return post(client, session_factory, "connect", api_key=key)


def count(client, session_factory, *names):
    """Tick these accounts and no others."""
    with reading(session_factory) as s:
        ids = [str(row.id) for row in cash.accounts(s) if row.name in names]
    assert len(ids) == len(names)
    return post(client, session_factory, "counted", account=ids)


def fetch(app_module, session_factory, portfolio_id=1):
    return cash.sync(session_factory, app_module.settings, portfolio_id)


def said(page) -> str:
    """The words on a page, or in a piece of one, as they are read."""
    text = re.sub(r"<[^>]+>", " ", getattr(page, "text", page))
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def look(client, path="/"):
    page = client.get(path, headers=HTML)
    assert page.status_code == 200
    return page


def tiles(client) -> dict[str, str]:
    """The dashboard's tiles: what each one says, by its label."""
    return {said(label): said(rest) for label, rest in re.findall(
        r'<div class="tile[^"]*">\s*<span class="label">(.*?)</span>(.*?)</div>',
        look(client).text, re.S)}


def kept(session_factory) -> dict[str, tuple]:
    with reading(session_factory) as s:
        return {row.name: (row.kind, row.balance and str(row.balance), row.as_at and str(row.as_at),
                           row.counted) for row in cash.accounts(s)}


def the_link(session_factory):
    with reading(session_factory) as s:
        return cash.link(s)


# --------------------------------------------------------------------------- #
# Connecting, and what the dashboard says
# --------------------------------------------------------------------------- #

def test_a_key_connects_and_fetches_in_one_go(home, session_factory, sundries):
    assert connect(home, session_factory).headers["location"] == f"{APPS}?saved=1"

    assert sundries.asked == ["sundries/budgets", "sundries/accounts?budget=7"]
    link = the_link(session_factory)
    assert (link.remote_id, link.remote_name, link.problem) == (7, "Household", None)
    assert link.synced_at is not None and link.created_by == 1
    # A card is what is owed, so it is not brought over.
    assert kept(session_factory) == {
        "Coin jar": ("cash", None, None, False),
        "Groceries": ("everyday", "310.25", "2026-07-12", False),
        "Rainy day": ("savings", "5400.00", "2026-07-30", True)}


def test_the_dashboard_has_no_cash_until_there_is_some(home, session_factory, sundries):
    assert "Cash" not in tiles(home)
    sends(sundries, EVERYDAY, JAR)
    connect(home, session_factory)
    assert "Cash" not in tiles(home), "nothing counts yet"

    count(home, session_factory, "Coin jar")
    assert "Cash" not in tiles(home), "nobody has said what is in it"


def test_savings_count_from_the_start_beside_the_total(home, session_factory):
    connect(home, session_factory)

    assert tiles(home)["Cash"] == "$5,400.00 Sundries, 30 Jul 2026"
    assert list(tiles(home))[:3] == ["Cost base", "Total value", "Cash"]


def test_what_counts_is_the_owners_to_say_and_outlasts_a_fetch(
        home, session_factory, app_module, sundries):
    connect(home, session_factory)
    count(home, session_factory, "Groceries")
    assert tiles(home)["Cash"] == "$310.25 Sundries, 12 Jul 2026"

    sends(sundries, {**SAVINGS, "balance": "5500.00"}, {**EVERYDAY, "balance": "-20.00"})
    assert fetch(app_module, session_factory) is None

    assert tiles(home)["Cash"].startswith("-$20.00")
    count(home, session_factory, "Groceries", "Rainy day")
    assert tiles(home)["Cash"].startswith("$5,480.00")
    count(home, session_factory)
    assert "Cash" not in tiles(home)


def test_the_date_is_the_oldest_of_what_is_counted(home, session_factory):
    connect(home, session_factory)
    count(home, session_factory, "Groceries", "Rainy day")

    assert tiles(home)["Cash"] == "$5,710.25 Sundries, 12 Jul 2026"


def test_a_counted_account_nobody_has_a_balance_for_is_named(home, session_factory):
    connect(home, session_factory)
    note = "Cash leaves out Coin jar"
    assert note not in said(look(home))

    count(home, session_factory, "Rainy day", "Coin jar")

    assert tiles(home)["Cash"].startswith("$5,400.00")
    assert f"{note} — no balance in Sundries." in said(look(home))


def test_cash_is_in_no_total_and_not_on_the_api(home, session_factory):
    """A deposit would read as a gain, and Innings reads both apps."""
    key = bearer(issue_key(session_factory, 1, created_by=1))

    def everything():
        shown = tiles(home)
        shown.pop("Cash", None)
        return shown, [home.get(f"/api/v1/{path}", headers=key).json()
                       for path in ("portfolio", "holdings", "performance")]

    before = everything()
    connect(home, session_factory)

    assert tiles(home)["Cash"].startswith("$5,400.00")
    assert everything() == before


def test_a_past_year_and_a_first_run_have_no_cash(client, session_factory, sundries):
    make_login(client, session_factory)
    connect(client, session_factory)

    assert "Nothing recorded yet" in look(client).text and tiles(client) == {}
    with session_factory() as s:
        bind_to_only_portfolio(s)
        fac.add_trade(s, fac.make_instrument(s, "ACME"), "2025-01-05", "buy", 1, "1.00")
        s.commit()
    assert "Sundries" not in look(client, "/?fy=2025").text


def test_every_amount_of_it_is_blurred_with_the_rest(home, session_factory):
    connect(home, session_factory)
    for path, figure in (("/", "$5,400.00"), (APPS, "5,400.00")):
        page = look(home, path).text
        assert f'<span class="m">{figure}</span>' in page
        assert page.count("5,400.00") == 1


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #

def test_the_key_is_never_shown_again(home, session_factory, app_module, sundries, caplog):
    caplog.set_level(logging.DEBUG)
    connect(home, session_factory, "snd_a-secret")
    page = look(home, APPS)
    assert "Connected" in said(page) and "Reading Household" in said(page)
    sundries.answers.clear()
    fetch(app_module, session_factory)

    assert "snd_a-secret" not in page.text + look(home, APPS).text + caplog.text


def test_before_there_is_an_address_there_is_nothing_to_paste_a_key_into(
        client, session_factory, app_module):
    make_login(client, session_factory)
    page = look(client, APPS).text
    assert 'href="/admin/settings#f-links.sundries"' in page
    assert 'name="api_key"' not in page
    assert "has no address yet" in html.unescape(
        client.get(connect(client, session_factory).headers["location"], headers=HTML).text)
    assert the_link(session_factory) is None

    with session_factory() as s:
        s.scalar(select(User)).is_admin = False
        s.commit()
    page = look(client, APPS).text
    assert "An administrator sets its address first." in page
    assert "/admin/settings" not in page


@pytest.mark.parametrize("key", [" ", "x" * 5000])
def test_what_cannot_be_a_key_is_refused_before_anything_is_asked(home, session_factory,
                                                                  sundries, key):
    answer = connect(home, session_factory, key)
    assert answer.status_code == 400
    assert "look like an API key" in answer.text
    assert sundries.asked == []


def test_a_key_that_reaches_no_budget_is_not_kept(home, session_factory, sundries):
    sundries.answers["sundries/budgets"] = {"budgets": []}
    location = connect(home, session_factory).headers["location"]
    assert "That key doesn't reach any budget." in said(look(home, location))
    assert the_link(session_factory) is None


def test_connecting_again_replaces_the_key_and_what_it_read(home, session_factory, sundries):
    connect(home, session_factory)
    count(home, session_factory, "Groceries")
    sundries.answers["sundries/budgets"] = {"budgets": [{"id": 9, "name": "Beach house"}]}
    sends(sundries, {**SAVINGS, "id": 30, "name": "Roof fund"})

    connect(home, session_factory, "snd_newer")

    link = the_link(session_factory)
    assert (link.key, link.remote_id, link.remote_name) == ("snd_newer", 9, "Beach house")
    assert list(kept(session_factory)) == ["Roof fund"]


def test_a_budget_not_read_yet_shows_nothing_of_the_last_one(home, session_factory, sundries):
    """Its name would be over the other's accounts."""
    connect(home, session_factory)
    sundries.answers["sundries/budgets"] = {"budgets": [{"id": 9, "name": "Beach house"}]}
    del sundries.answers["sundries/accounts"]

    connect(home, session_factory, "snd_newer")

    assert the_link(session_factory).remote_name == "Beach house"
    assert kept(session_factory) == {}


def test_disconnecting_forgets_the_key_and_the_accounts(home, session_factory):
    connect(home, session_factory)
    assert post(home, session_factory, "disconnect").headers["location"] == APPS

    assert the_link(session_factory) is None and kept(session_factory) == {}
    assert "Cash" not in tiles(home)
    assert "Not connected" in look(home, APPS).text
    # Two tabs, or a second press: there is nothing left to do.
    assert post(home, session_factory, "disconnect").status_code == 303


def test_an_account_with_no_link_left_is_not_cash(home, session_factory):
    """A fetch that saves in the instant somebody disconnects leaves its accounts
    behind. The dashboard still opens, and says nothing no fetch will correct."""
    connect(home, session_factory)
    with reading(session_factory) as s:
        s.delete(cash.link(s))
        s.commit()

    assert "Rainy day" in kept(session_factory) and "Cash" not in tiles(home)
    assert "Rainy day" not in look(home, APPS).text
    # And the next connection starts clean.
    connect(home, session_factory, "snd_newer")
    assert len(kept(session_factory)) == 3


def test_only_an_owner_connects_and_only_a_writer_fetches(home, session_factory):
    connect(home, session_factory)
    may = {"member": {"sync"}, "viewer": set()}
    for role, allowed in may.items():
        with session_factory() as s:
            s.scalar(select(PortfolioMember)).role = role
            s.commit()
        for path in ("connect", "counted", "sync", "disconnect"):
            status = post(home, session_factory, path, api_key="snd_theirs").status_code
            assert status == (303 if path in allowed else 403), (role, path)
        page = look(home, APPS)
        assert ("Fetch now" in page.text) == ("sync" in allowed)
        assert "Disconnect" not in page.text and 'name="account"' not in page.text
        # What counts is still there to read.
        assert ("— Groceries Everyday 310.25 12 Jul 2026 Counted Rainy day Savings 5,400.00 "
                "30 Jul 2026") in said(page)
    assert the_link(session_factory).key == "snd_key"


def test_somebody_who_cannot_connect_it_is_told_who_can(home, session_factory):
    with session_factory() as s:
        s.scalar(select(PortfolioMember)).role = "member"
        s.commit()
    page = look(home, APPS)
    assert "A Portfolio admin can connect it." in said(page)
    assert 'name="api_key"' not in page.text


def test_last_fetched_is_on_the_apps_own_clock(home, session_factory):
    connect(home, session_factory)
    with reading(session_factory) as s:
        cash.link(s).synced_at = dt.datetime(2026, 7, 30, 14, 5, tzinfo=dt.timezone.utc)
        s.commit()
    # Ten hours on in Melbourne, so it is tomorrow there.
    assert "Last fetched 31 Jul 2026 00:05, and every 6 hours." in said(look(home, APPS))


def test_a_budget_with_no_accounts_says_so(home, session_factory, sundries):
    sends(sundries, CARD)
    connect(home, session_factory)
    assert "No accounts there to count." in said(look(home, APPS))


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("answer, says", [
    (OSError("no route to host"), f"Could not reach Sundries at {ADDRESS}."),
    ((401, b'{"detail":"no"}'), "Sundries doesn't accept that key."),
    ((200, b'{"plants": []}'), "Sundries sent something this app couldn't read."),
])
def test_a_failed_fetch_says_why_and_the_last_figures_stay(
        home, session_factory, app_module, sundries, monkeypatch, answer, says):
    connect(home, session_factory)
    fetched, before = the_link(session_factory).synced_at, kept(session_factory)

    def fails(request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(sibling, "_send", fails)
    page = said(look(home, post(home, session_factory, "sync").headers["location"]))
    assert says in page and "Fetched from Sundries." not in page

    link = the_link(session_factory)
    assert (link.problem, link.synced_at) == (says, fetched) and link.tried_at > fetched
    assert kept(session_factory) == before
    assert tiles(home)["Cash"] == "$5,400.00 Sundries, 30 Jul 2026, can't fetch"
    assert "Can't fetch" in said(look(home, APPS))

    monkeypatch.setattr(sibling, "_send", sundries)
    assert post(home, session_factory, "sync").headers["location"] == f"{APPS}?saved=1"
    assert "Fetched from Sundries." in said(look(home, f"{APPS}?saved=1"))
    assert the_link(session_factory).problem is None
    assert "can't fetch" not in tiles(home)["Cash"]


@pytest.mark.parametrize("wrong", [
    {"balance": "NaN"}, {"balance": "Infinity"}, {"balance": "1E+999999"}, {"balance": "lots"},
    {"balance": "1000000000000.00"}, {"balance": True}, {"as_at": None}, {"as_at": "2026-02-30"},
    {"as_at": 20260730}, {"id": "one"}, {"id": 2**31}, {"id": 0}, {"id": True}, {"name": None},
    {"kind": None}, {"kind": ["savings"]},
], ids=str)
def test_an_answer_with_something_wrong_in_it_is_refused_whole(
        home, session_factory, app_module, sundries, wrong):
    connect(home, session_factory)
    before = kept(session_factory)
    sends(sundries, {**EVERYDAY, "balance": "1.00"}, {**SAVINGS, **wrong})

    assert fetch(app_module, session_factory) == "Sundries sent something this app couldn't read."

    assert kept(session_factory) == before


def test_a_name_is_cut_to_fit_and_a_kind_nobody_knows_is_left_out(
        home, session_factory, sundries):
    sends(sundries, {**SAVINGS, "name": "R\x00" + "a" * 500}, {**EVERYDAY, "kind": "crypto"})
    connect(home, session_factory)

    assert list(kept(session_factory)) == ["R" + "a" * 119]


def test_an_account_sundries_no_longer_sends_goes(home, session_factory, app_module, sundries):
    connect(home, session_factory)
    sends(sundries, EVERYDAY)
    fetch(app_module, session_factory)

    assert list(kept(session_factory)) == ["Groceries"]
    assert "Cash" not in tiles(home)


@pytest.mark.parametrize("change", [{"key": "snd_newer"}, {"remote_id": 9}, None], ids=str)
@pytest.mark.parametrize("answer", ["fine", "down"])
def test_an_answer_about_what_it_used_to_read_is_not_kept(
        home, session_factory, app_module, sundries, monkeypatch, change, answer):
    """Another tab cut the link, or pasted a different key, while Sundries was
    answering for the last one."""
    connect(home, session_factory)
    sends(sundries, {**SAVINGS, "balance": "9.99"})

    def slow(request):
        with reading(session_factory) as s:
            if change is None:
                cash.disconnect(s)
            else:
                for column, value in change.items():
                    setattr(cash.link(s), column, value)
                cash.link(s).synced_at = None
            s.commit()
        if answer == "down":
            raise OSError("no route to host")
        return sundries(request)

    monkeypatch.setattr(sibling, "_send", slow)
    problem = fetch(app_module, session_factory)

    link = the_link(session_factory)
    assert link is None if change is None else (link.synced_at, link.problem) == (None, None)
    assert "9.99" not in [balance for _, balance, _, _ in kept(session_factory).values()]
    if answer == "fine":
        assert problem == "Sundries isn't connected."


def test_switching_portfolio_while_it_waits_lands_in_the_one_it_was_for(
        home, session_factory, sundries, monkeypatch):
    """Another tab can move the session to a portfolio this person only looks at."""
    with session_factory() as s:
        theirs = fac.make_portfolio(s, "Theirs", owner=fac.make_user(s, "sam@example.test"))
        fac.add_member(s, theirs, s.scalar(select(User)), "viewer")
        elsewhere = theirs.id
        s.commit()

    def slow(request):
        with session_factory() as s:
            s.scalar(select(UserSession)).active_portfolio_id = elsewhere
            s.commit()
        return sundries(request)

    monkeypatch.setattr(sibling, "_send", slow)
    connect(home, session_factory)

    with tenancy.unscoped_session(session_factory) as s:
        assert [one.portfolio_id for one in s.scalars(select(Link))] == [1]
        assert {one.portfolio_id for one in s.scalars(select(CashAccount))} == {1}


def test_two_answers_at_once_are_kept_one_after_the_other(
        home, session_factory, app_module, monkeypatch):
    """A double press on Connect. Both would add what is new, and the second be told
    that Sundries sent something it couldn't read."""
    connect(home, session_factory)
    arrived, inside, most = threading.Barrier(2, timeout=10), [], []

    def read(asking):
        arrived.wait()                      # both have their answer now
        return []

    def store(db, sent):
        inside.append(1)
        most.append(len(inside))
        time.sleep(0.05)
        inside.pop()

    monkeypatch.setattr(cash, "read", read)
    monkeypatch.setattr(cash, "store", store)
    with ThreadPoolExecutor(2) as pool:
        both = [pool.submit(fetch, app_module, session_factory) for _ in range(2)]

    assert [one.result() for one in both] == [None, None]
    assert most == [1, 1]


# --------------------------------------------------------------------------- #
# Fetching, for everybody
# --------------------------------------------------------------------------- #

@pytest.fixture
def two(home, session_factory):
    """Two portfolios, each with its own key."""
    connect(home, session_factory)
    with session_factory() as s:
        other = fac.make_portfolio(s, "Somebody else's")
        s.commit()
        tenancy.bind(s, other.id).add(
            Link(app="sundries", key="snd_other", remote_id=8, remote_name="Theirs"))
        s.commit()
        return other.id


def test_each_portfolio_gets_its_own(two, session_factory, app_module, sundries, monkeypatch):
    def each(request):
        sends(sundries, {**SAVINGS, "balance": "800.00"} if "budget=8" in request.full_url
              else {**SAVINGS, "balance": "700.00"})
        return sundries(request)

    monkeypatch.setattr(sibling, "_send", each)
    assert cash.sync_all(session_factory, app_module.settings) == {"worked": 2, "failed": 0}

    with tenancy.unscoped_session(session_factory) as s:
        assert {one.portfolio_id: str(one.balance) for one in s.scalars(select(CashAccount))} == {
            1: "700.00", two: "800.00"}


def test_one_that_fails_does_not_stop_the_rest(two, session_factory, app_module, sundries,
                                               monkeypatch):
    monkeypatch.setattr(sibling, "_send", lambda request: (
        (401, b"") if request.get_header("Authorization") == "Bearer snd_key"
        else sundries(request)))

    assert cash.sync_all(session_factory, app_module.settings) == {"worked": 1, "failed": 1}


def test_with_nothing_connected_nobody_is_asked(client, session_factory, app_module, sundries):
    make_login(client, session_factory)
    assert fetch(app_module, session_factory) == "Sundries isn't connected."
    assert cash.sync_all(session_factory, app_module.settings) == {"worked": 0, "failed": 0}
    assert sundries.asked == []


def test_deleting_a_portfolio_takes_its_key_with_it(home, session_factory):
    connect(home, session_factory)
    with session_factory() as s:
        member = s.scalar(select(PortfolioMember)).id
    home.post(f"/members/{member}/remove", follow_redirects=False,
              data={"_csrf": session_csrf(session_factory), "delete_portfolio": "1"})

    with tenancy.unscoped_session(session_factory) as s:
        assert s.scalar(select(Portfolio)) is None
        assert s.scalars(select(Link)).all() == s.scalars(select(CashAccount)).all() == []
