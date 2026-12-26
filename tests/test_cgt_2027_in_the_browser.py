"""The pages the 2027 rules add to, in a browser at every width the visual suite
has (decisions.md #150).

The visual suite renders its pages at today's date, before 1 July 2027, so none
of them has the FY page's 2027 columns or the simulator's indexation. These are
rendered after it, and measured with the same probe.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from freezegun import freeze_time
from test_cgt_2027 import _cpi

import factories as fac
from appcore.shell.testing import browser
from test_routes import bind_to_only_portfolio, make_login

pytestmark = pytest.mark.visual

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
HTML = {"accept": "text/html"}


@pytest.fixture
def pages(client, session_factory) -> dict[str, str]:
    """In January 2029: FY2029's two sales of parcels held through 30 June
    2027, and the simulator selling what is left, with a parcel bought after."""
    with freeze_time("2029-01-15"):
        make_login(client, session_factory)
        with session_factory() as s:
            portfolio = bind_to_only_portfolio(s)
            _cpi(s)
            made = {}
            for ticker, bought in (("ALPHA", "2025-01-06"), ("GAMMA", "2027-05-03"),
                                   ("DELTA", "2027-08-02")):
                made[ticker] = inst = fac.make_instrument(s, ticker, asset_class="share")
                fac.add_trade(s, inst, bought, "buy", 100, "10.00", brokerage="10")
                fac.add_prices(s, inst, [("2027-06-30", "15.00"), ("2029-01-14", "20.00")])
            fac.add_trade(s, made["ALPHA"], "2028-08-01", "sell", 60, "20.00", brokerage="10")
            fac.add_trade(s, made["GAMMA"], "2028-09-01", "sell", 100, "16.00", brokerage="10")
            # Under 30%, so the minimum tax's row is drawn too.
            portfolio.income_tax_rate, portfolio.medicare_levy = Decimal(15), Decimal(2)
            s.commit()
            selling = {f"units_{made[t].id}": "40" for t in ("ALPHA", "DELTA")}
        rendered = {"fy": client.get("/", params={"fy": 2029}, headers=HTML).text,
                    "simulate": client.get("/simulate", params=selling, headers=HTML).text}
    assert "Indexation (AUD)" in rendered["fy"]
    assert "<td>Indexation</td>" in rendered["simulate"]
    assert "Minimum tax top-up" in rendered["simulate"]
    return rendered


@pytest.mark.parametrize("page", ["fy", "simulate"])
def test_the_2027_working_lays_out_at_every_width(pages, page):
    found = {width: browser.faults(report)
             for width, report in browser.measured(pages[page], STATIC).items()}

    assert found == {width: [] for width in browser.WIDTHS}
