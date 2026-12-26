#!/usr/bin/env python
"""Render the app's pages to standalone HTML, for looking at.

    uv run python tools/screenshot.py            # writes ./shots/*.html

    # then, to actually see one:
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \\
      --headless --disable-gpu --screenshot=shots/12-dashboard.png \\
      --window-size=1100,900 --hide-scrollbars --virtual-time-budget=1500 \\
      "file://$PWD/shots/12-dashboard.html"

**Why this exists.** A palette validator checks colour and a test checks
markup; neither notices that two flex children wrapped onto separate lines, or
that a long path ran past the edge of its panel. Both of those shipped in the
setup wizard and were caught only by rendering it and looking. The visual
polish) is entirely this kind of problem, so the workflow is worth keeping
rather than rebuilding from scratch.

It drives the real app through TestClient against a throwaway database, so
these are the pages themselves rather than fixtures of them, then inlines
`style.css` so each file opens standalone from `file://`.

Both the stylesheet and the page's scripts are inlined, because a `file://`
page can load neither — and without the scripts most of what the two template
designers build never appears at all.

Two things to check on every page, because both have bitten:

  * **Light as well as dark.** Add `data-theme="light"` to `<body>` in the
    written file, or flip the OS preference. Tokens are declared for both and
    only one tends to get looked at.
  * **Narrow.** `--window-size=420,900`: below 48rem the wizard rail becomes a
    row and the `.detected` grid collapses to a single column.
"""

import os
import re
import sys
import tempfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")

WORK = Path(tempfile.mkdtemp(prefix="shot-"))
(WORK / "data").mkdir()
for name in [k for k in os.environ if k.startswith("APP_")]:
    del os.environ[name]
os.environ.pop("STOCKTAKE_TEST_DB", None)
os.environ["APP_CONFIG_FILE"] = str(WORK / "config" / "config.yaml")
# A broker CSV waiting for its commit goes under /scratch in the image; this
# run has a folder of its own for it.
os.environ["APP_IMPORTS__STAGING_DIR"] = str(WORK / "staged")
sys.path.insert(0, str(APP_ROOT))

import pyotp  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import auth, lifecycle, main  # noqa: E402
from app.models import User  # noqa: E402
from appcore import sibling  # noqa: E402
from appcore.testing import OtherApps  # noqa: E402

# Never actually SIGTERM the interpreter running this, and pretend to be a
# container so the restart step is offered — as a plain process the wizard
# correctly declines to offer a restart nothing would undo.
lifecycle.request_stop = lambda reason: None
lifecycle.supervision = lambda: lifecycle.Supervision(
    restarts=True, certain=True, platform="Kubernetes",
    detail="Kubernetes starts a replacement immediately.")

# The wizard turns the price feed on, and adding an instrument then kicks a real
# feed run onto a worker thread — Yahoo, then the fallback providers. The pages
# need no prices. The same stub conftest puts under every test (decisions.md #53).
main._kick_feed = lambda: False

client = TestClient(main.app)
HTML = {"accept": "text/html"}
CSS = (APP_ROOT / "app" / "static" / "style.css").read_text(encoding="utf-8")


STATIC = APP_ROOT / "app" / "static"


def save(name: str, html: str) -> None:
    """Write a page with its stylesheet AND scripts inlined, so file:// renders
    it as the browser would.

    Inlining the scripts matters more than it looks. A `file://` page cannot
    load `/static/designer.js`, so anything the page builds in JavaScript —
    which is most of both template designers — simply does not appear, and the
    render shows an empty-looking interface that works perfectly in the app.
    That cost a round of "why is this broken" on a screenshot of the editor.
    """
    html = html.replace(
        '<link rel="stylesheet" href="/static/style.css?v=',
        "<style>" + CSS + '</style><link rel="x" href="#')

    def inline(match: re.Match) -> str:
        path = STATIC / match.group(1)
        return "<script>" + path.read_text(encoding="utf-8") + "</script>" if path.is_file() else ""

    html = re.sub(r'<script src="/static/([^"?]+)[^"]*"[^>]*></script>', inline, html)
    (OUT / f"{name}.html").write_text(html, encoding="utf-8")
    print("wrote", OUT / f"{name}.html")


def token(path: str = "/setup") -> str:
    page = client.get(path, headers=HTML)
    found = re.search(r'name="_csrf" value="([^"]+)"', page.text)
    return found.group(1) if found else client.cookies.get("pf_csrf")


def render_all() -> None:
    OUT.mkdir(exist_ok=True)
    # Clear the last run's pages first. `visual_check.py` reads whatever is in
    # this directory, so a file left behind by an earlier session — a renamed
    # page, a one-off saved while debugging — is reported as a live failure
    # forever. Two of the six "remaining" popup faults on 2026-08-11 were
    # exactly that: stale copies of pages the fix had already corrected.
    for stale in OUT.glob("*.html"):
        stale.unlink()

    save("1-welcome", client.get("/setup", headers=HTML).text)
    t = token()
    client.post("/setup", data={"_csrf": t}, headers=HTML, follow_redirects=False)
    save("2-database", client.get("/setup/database", headers=HTML).text)
    # A failed connection test, because an error state needs looking at too.
    save("2b-database-error", client.post(
        "/setup/database/test",
        data={"_csrf": t, "kind": "postgres", "host": "no-such.invalid",
              "port": "5432", "name": "portfolio", "user": "portfolio",
              "password": "x"}, headers=HTML).text)
    client.post("/setup/database",
                data={"_csrf": t, "kind": "sqlite",
                      "path": str(WORK / "data" / "p.db")},
                headers=HTML, follow_redirects=False)
    save("3-account", client.get("/setup/profile", headers=HTML).text)
    client.post("/setup/profile",
                data={"_csrf": t, "name": "Jo", "email": "jo@example.test",
                      "password": "correct-horse-battery", "want_2fa": "1"},
                headers=HTML, follow_redirects=False)
    save("4-recovery-codes", client.get("/setup/recovery", headers=HTML).text)
    # Ticked above so this step exists to be rendered. Enrolled with a real
    # code rather than skipped, because skipping takes it back out of the rail
    # and the later pages would then be showing the shorter one.
    page = client.get("/setup/2fa", headers=HTML)
    save("5-2fa", page.text)
    # The key shown for anyone who cannot scan. The secret stopped being a
    # form field when enrolment started being resumable — decisions.md #39.
    secret = re.search(r"<code>([A-Z2-7]+)</code>", page.text).group(1)
    client.post("/setup/2fa", headers=HTML, follow_redirects=False,
                data={"_csrf": token("/setup/2fa"),
                      "code": pyotp.TOTP(secret).now()})
    save("6-portfolio", client.get("/setup/portfolio", headers=HTML).text)
    client.post("/setup/portfolio",
                data={"_csrf": token("/setup/portfolio"), "name": "Family",
                      "timezone": "Australia/Melbourne", "price_feed": "on"},
                headers=HTML, follow_redirects=False)
    # Optional features, then the environment — the order the wizard actually
    # walks. Rendering them out of order silently exercised a path a real
    # install never takes.
    save("7-features", client.get("/setup/features", headers=HTML).text)
    client.post("/setup/features",
                data={"_csrf": token("/setup/features"), "feature": "dca_schedule"},
                headers=HTML, follow_redirects=False)
    save("7b-environment", client.get("/setup/environment", headers=HTML).text)
    client.post("/setup/environment",
                data={"_csrf": token("/setup/environment"),
                      "trusted_proxies": "10.1.0.0/16",
                      "external_url": "https://portfolio.example.com"},
                headers=HTML, follow_redirects=False)
    save("8-finish", client.get("/setup/finish", headers=HTML).text)
    # POST it, not just GET it. The app refuses every page while a wizard is in
    # progress, so leaving the draft open means every screenshot after this one
    # is a redirect back to the wizard. `lifecycle.request_stop` is stubbed
    # above, so finishing here does not stop the process.
    client.post("/setup/finish", data={"_csrf": token("/setup/finish")},
                headers=HTML, follow_redirects=False)
    save("9-restarting", client.get(
        "/setup/restarting?to=https%3A%2F%2Fportfolio.example.com%2F",
        headers=HTML).text)

    # Past the wizard: the pages themselves.
    save("10-dashboard", client.get("/", headers=HTML).text)
    save("11-profile", client.get("/profile", headers=HTML).text)
    # Passkeys need HTTPS and a configured domain, neither of which a shot
    # walkthrough has — so this renders the page in the state most people will
    # first meet it in, which is the one worth looking at.
    save("11b-passkeys", client.get("/profile/passkeys", headers=HTML).text)
    save("12-charts", client.get("/charts", headers=HTML).text)
    # The admin pages: two-column on a desktop, and the Settings page now
    # carries a console, which is a scrolling panel inside a form page.
    # With an invitation issued, so the list and the shown-once link are both
    # in the shot rather than an empty state.
    issued = client.post("/members/invite", follow_redirects=False,
                         data={"_csrf": token("/members"), "role": "member"})
    invite_token = issued.headers.get("location", "").partition("invite=")[2]
    save("22-admin", client.get("/members?invite=" + invite_token,
                                headers=HTML).text)
    save("22b-invite", client.get("/invite/" + invite_token, headers=HTML).text)
    save("23-admin-settings", client.get("/admin/settings", headers=HTML).text)
    # The builder is four columns of controls, which is exactly the sort of
    # layout that only reveals its problems when rendered.
    save("12b-chart-builder", client.get("/charts/build", headers=HTML).text)
    # Signed OUT, in its own cookie jar. `client` is authenticated by this
    # point, so `GET /login` on it followed the redirect to the dashboard and
    # "13-login.html" was a second copy of the dashboard wearing the login
    # page's name — for months, silently. Found 2026-08-11 while changing the
    # login card, which is the only page where the brand is the whole design.
    anon = TestClient(main.app)
    save("13-login", anon.get("/login", headers=HTML).text)
    save("14-recover", anon.get("/login/recover", headers=HTML).text)

    # Seed an instrument so the instruments table has a row to look at —
    # an empty table hides exactly the layout problems worth seeing.
    client.post("/holdings/add",
                data={"_csrf": token("/holdings"), "ticker": "ALPHA",
                      "exchange": "ASX", "asset_class": "etf", "currency": "AUD",
                      "name": "Vanguard Australian Shares Index ETF"},
                headers=HTML, follow_redirects=True)
    save("15-instruments", client.get("/holdings", headers=HTML).text)

    # A holding, not just an instrument: the dashboard lists HOLDINGS, so
    # without a trade the table renders empty and hides every layout problem
    # in it — which is most of what there is to look at on that page.
    import re as _re
    page = client.get("/trade/new", headers=HTML)
    instrument_id = _re.search(r'<option value="(\d+)"', page.text).group(1)
    landed = client.post("/trade/new",
                         data={"_csrf": token("/trade/new"), "instrument_id": instrument_id,
                               "trade_date": "2026-01-05", "type": "buy", "quantity": "100",
                               "unit_price": "92.50", "brokerage": "9.50"},
                         headers=HTML, follow_redirects=True)
    # Editing it: Delete shares the form's row with Save and Cancel, and only a
    # render shows whether the three still fit at phone width.
    edit_id = _re.search(r"/trade/(\d+)/edit", landed.text).group(1)
    save("16a-trade-edit", client.get(f"/trade/{edit_id}/edit", headers=HTML).text)
    # A split or capital change: every kind's fields show until the script
    # hides the others, so the page has to fit at phone width either way.
    save("16b-action", client.get("/action/new?ticker=ALPHA", headers=HTML).text)
    save("16c-holding", client.get("/holding/ALPHA", headers=HTML).text)
    save("16d-distribution", client.get("/dividend/new?ticker=ALPHA", headers=HTML).text)
    save("16-dashboard-holdings", client.get("/", headers=HTML).text)
    # Sorted, so the arrow and the active-header styling are visible.
    save("17-dashboard-sorted",
         client.get("/?holdings_sort=value_aud&holdings_dir=desc", headers=HTML).text)

    # The DCA schedule, both states. Empty first — a first run is the page most
    # likely to look broken and the least likely to be looked at — then with a
    # plan, which is what makes the calendar and Coming up have anything in
    # them to line up against each other.
    # Sorted by the gain PERCENTAGE — the second state of the four-state Gain
    # header, and the only way to see that the header renders which half of the
    # pair is active rather than just an arrow.
    save("17c-dashboard-gain-pct",
         client.get("/?holdings_sort=gain_pct&holdings_dir=desc", headers=HTML).text)

    # The holdings page AFTER a trade exists, which is when Remove turns into
    # the panel explaining what is in the way — the state worth looking at, and
    # the one the earlier render (before any trade) cannot show.
    save("17b-holdings-blocked", client.get("/holdings", headers=HTML).text)

    # Imports & exports, and the templates dialog open — half its controls
    # render only when a dialog is open, which no default screenshot shows.
    save("18-imports", client.get("/imports-exports", headers=HTML).text)
    save("18b-imports-templates",
         client.get("/imports-exports?templates=1", headers=HTML).text)

    # The broker CSV mapper, which renders only after a file is posted to it —
    # so it had no screenshot and no visual check at all. Its sheet is the one
    # page here whose whole job is to look like something.
    # The shipped sample, so this page is drawn from the same invented rows the
    # format tests use rather than a second set to keep in step.
    designer_csv = (APP_ROOT / "app" / "formats" / "samples" / "selfwealth.csv").read_text(encoding="utf-8")
    save("18c-broker-designer", client.post(
        "/imports-exports/broker/design",
        data={"_csrf": token("/imports-exports")},
        files={"file": ("movements.csv", designer_csv, "text/csv")},
        headers=HTML).text)

    # The CSV preview, with instruments the install has never seen — the resolve
    # step only renders when there are some, so a default screenshot misses it.
    save("18d-csv-preview", client.post(
        "/imports-exports/csv",
        data={"_csrf": token("/imports-exports"), "broker": "selfwealth"},
        files={"file": ("movements.csv", designer_csv, "text/csv")},
        headers=HTML).text)

    save("19-plan-empty", client.get("/schedule", headers=HTML).text)
    client.post("/schedule/save",
                data={"_csrf": token("/schedule"), "name": "Regular buys",
                      "interval_days": "28", "amount": "500", "brokerage": "9.50",
                      "start_date": "2026-01-05", "tickers": "ALPHA"},
                headers=HTML, follow_redirects=True)
    save("20-plan", client.get("/schedule", headers=HTML).text)
    # The editor open, since it holds half the page's controls and renders
    # only when a dialog is open — which no default screenshot would show.
    save("21-plan-editing", client.get("/schedule?edit=1", headers=HTML).text)

    # The FY page with a sale, which is when its capital gains table, and the
    # (?) on how they are worked out, appear. Late, so no page above has it.
    client.post("/trade/new",
                data={"_csrf": token("/trade/new"), "instrument_id": instrument_id,
                      "trade_date": "2026-03-02", "type": "sell", "quantity": "40",
                      "unit_price": "95.00", "brokerage": "9.50"},
                headers=HTML, follow_redirects=True)
    save("16e-fy", client.get("/?fy=2026", headers=HTML).text)

    # Simulate sale with a sale typed in, so its results show: they need a
    # price, which the feed would have stored by now.
    import datetime as _dt
    from decimal import Decimal as _Decimal

    from app.models import Price
    with main.app.state.session_factory() as s:
        s.add(Price(instrument_id=int(instrument_id), date=_dt.date.today(),
                    close=_Decimal("101.20")))
        s.commit()
    save("16f-simulate", client.get(f"/simulate?income_tax_rate=30&medicare_levy=2"
                                    f"&units_{instrument_id}=30",
                                    headers=HTML).text)

    # Cash from Sundries: before it is connected, then with its accounts, and the
    # dashboard with a tile more. Sundries is stood in for, so nothing is asked.
    others = OtherApps()
    others.answers = {
        "sundries/budgets": {"budgets": [{"id": 7, "name": "Household"}]},
        "sundries/accounts": {"accounts": [
            {"id": 1, "name": "Rainy day", "kind": "savings", "balance": "5400.00",
             "as_at": "2026-07-30"},
            {"id": 2, "name": "Everyday account, joint, for bills and groceries",
             "kind": "everyday", "balance": "-1310.25", "as_at": "2026-07-12"},
            {"id": 3, "name": "Coin jar", "kind": "cash", "balance": None, "as_at": None}]}}
    sibling._send = others
    main.settings.links.sundries = "http://sundries:8000"
    save("24-linked-apps", client.get("/admin/apps", headers=HTML).text)
    client.post("/admin/apps/sundries/connect", headers=HTML, follow_redirects=False,
                data={"_csrf": token("/admin/apps"), "api_key": "snd_example"})
    page = client.get("/admin/apps", headers=HTML)
    counted = re.findall(r'name="account" value="(\d+)"', page.text)
    client.post("/admin/apps/sundries/counted", headers=HTML, follow_redirects=False,
                data={"_csrf": token("/admin/apps"), "account": counted})
    save("24b-linked-apps-connected", client.get("/admin/apps?saved=1", headers=HTML).text)
    save("16g-dashboard-cash", client.get("/", headers=HTML).text)

    # Signed in somewhere else as well, and with a key: the two tables that end in a
    # button, with as long an address as there is.
    with main.app.state.session_factory() as s:
        auth.create_session(
            s, s.scalars(select(User)).one(), main.settings, active_portfolio_id=1,
            ip="2001:db8:85a3:8d3:1319:8a2e:370:7348", user_agent="Mozilla/5.0 (Windows NT) Firefox/140.0")
        s.commit()
    client.post("/keys/new", headers=HTML, data={
        "_csrf": token("/profile"), "name": "Dashboard in the hallway", "portfolios": "1"})
    # In two portfolios, the profile offers where a sign-in lands. Last, since
    # making a portfolio opens it, and every page after would show it empty.
    client.post("/portfolio/new", data={
        "_csrf": token("/profile"),
        "name": "Self-managed super fund — international shares, bonds and term deposits"},
        headers=HTML, follow_redirects=False)
    save("11c-profile-portfolios", client.get("/profile", headers=HTML).text)


if __name__ == "__main__":
    render_all()
    # A feed run imports yfinance before it fetches anything, so this is the
    # tell that one started — and with it calls to Yahoo and the fallback
    # price providers, from every visual run. decisions.md #53.
    assert "yfinance" not in sys.modules, "rendering the pages started a price feed run"
    print(f"\n{OUT}/ — screenshot them with headless Chrome (see the docstring),"
          f"\nand look at light mode and a narrow window, not just this one.")
