"""Every page, at a desktop, a laptop AND a phone width, with the fault in words.

Every layout bug this project has had was found by a person looking at a page,
and the ones that took longest only existed at one width — a calendar cropped to
two days, a tab strip that pushed the document sideways, a popup you could read
the page through. All of them rendered perfectly at 1400px, which was the only
width anything was ever checked at.

Marked `visual` and deselected by default (see `addopts` in pyproject.toml)
because a full pass drives a real browser over every page, which is not what
`pytest tests` should cost. CI runs them as their own job:

    uv run pytest tests -m visual

What measures a page is appcore's, as in every app of the suite. The pages come
from `tools/screenshot.py`, run as a subprocess rather than imported: it
rewrites `os.environ` and reads `sys.argv` at import time, so importing it
mid-session would hand it pytest's arguments and leak its configuration into
every test that ran afterwards.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from appcore.shell.testing import browser

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.visual

if browser.find_chrome() is None:
    pytest.skip("no headless Chrome on this machine", allow_module_level=True)

# The page inventory, named rather than globbed. Parametrising over a static
# list means the render can stay in a session fixture — and a page added to
# screenshot.py without being added here fails `test_every_rendered_page_is_listed`
# instead of silently never being checked.
PAGES = [
    "1-welcome", "2-database", "2b-database-error", "3-account",
    "4-recovery-codes", "5-2fa", "6-portfolio", "7-features", "7b-environment",
    "8-finish", "9-restarting", "10-dashboard", "11-profile", "11b-passkeys",
    "11c-profile-portfolios", "12-charts", "12b-chart-builder", "13-login", "14-recover", "15-instruments",
    "16-dashboard-holdings", "16a-trade-edit", "16b-action", "16c-holding",
    "16d-distribution", "16e-fy", "16f-simulate", "16g-dashboard-cash",
    "17-dashboard-sorted",
    "17b-holdings-blocked",
    "17c-dashboard-gain-pct", "18-imports", "18b-imports-templates", "18c-broker-designer", "18d-csv-preview",
    "19-plan-empty", "20-plan", "21-plan-editing", "22-admin", "22b-invite",
    "23-admin-settings", "24-linked-apps", "24b-linked-apps-connected",
]


@pytest.fixture(scope="session")
def shots() -> Path:
    """Every page rendered to standalone HTML, once for the whole session."""
    out = Path(tempfile.mkdtemp(prefix="visual-"))
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "screenshot.py"), str(out)],
        capture_output=True, text=True, timeout=300, cwd=ROOT,
    )
    if result.returncode != 0:
        pytest.fail(f"screenshot.py failed:\n{result.stdout}\n{result.stderr}")
    return out


@pytest.mark.parametrize("page", PAGES)
def test_the_page_has_no_layout_faults(shots: Path, page: str) -> None:
    html = shots / f"{page}.html"
    assert html.exists(), f"{page} was not rendered — is it still in screenshot.py?"

    found = {width: browser.faults(report) for width, report in
             browser.measured(html.read_text(encoding="utf-8")).items()}

    assert found == {width: [] for width in browser.WIDTHS}


@pytest.mark.parametrize("page, sums", [
    ("16g-dashboard-cash", 6), ("16e-fy", 5),
    ("16c-holding", 4),         # and the units held, which are no sum
])
def test_a_row_of_tiles_holds_a_seven_figure_sum(
        shots: Path, monkeypatch, page: str, sums: int) -> None:
    """Figures ran past the edges of their tiles at 1100px, six in one row."""
    monkeypatch.setattr(browser, "WIDTHS", {
        f"{width}px": width for width in (412, 780, 900, 1000, 1160, 1280, 1400)})
    html, figures = re.subn(r'(<span class="big">.*?<span class="m">)[^<]*', r"\g<1>$1,234,567.89",
                            (shots / f"{page}.html").read_text(encoding="utf-8"))
    assert figures == sums

    found = {width: browser.faults(report) for width, report in browser.measured(html).items()}

    assert found == {width: [] for width in browser.WIDTHS}


def _answers(monkeypatch, html: str, script: str) -> dict:
    """What a script returns from inside a page, at every width."""
    monkeypatch.setattr(browser, "PROBE", 'document.addEventListener("DOMContentLoaded", () => {'
                        f'document.title = "VC" + JSON.stringify((() => {{{script}}})()); }});')
    return browser.measured(html)


def test_six_tiles_are_two_rows_of_three(shots: Path, monkeypatch) -> None:
    """In one row their figures were half the size, and five and one leaves one alone."""
    tops = _answers(monkeypatch, (shots / "16g-dashboard-cash.html").read_text(encoding="utf-8"), """
        return Array.from(document.querySelector(".tiles").children,
                          tile => Math.round(tile.getBoundingClientRect().top));""")
    rows = {width: [seen.count(top) for top in sorted(set(seen))] for width, seen in tops.items()}
    assert rows == {"desktop": [3, 3], "laptop": [3, 3], "phone": [2, 2, 2]}


@pytest.mark.parametrize("page, what", [
    ("4-recovery-codes", ".codes code"),            # in two halves it reads as two codes
    ("11c-profile-portfolios", ".tablewrap td button"),
])
def test_its_words_stand_on_one_line(shots: Path, monkeypatch, page: str, what: str) -> None:
    lines = _answers(monkeypatch, (shots / f"{page}.html").read_text(encoding="utf-8"), """
        return Array.from(document.querySelectorAll("%s")).filter(el => el.checkVisibility())
          .map(el => {
            const words = document.createRange();
            words.selectNodeContents(el);
            return new Set(Array.from(words.getClientRects(), line => Math.round(line.top))).size;
          });""" % what)
    assert {width: set(seen) for width, seen in lines.items()} == {
        width: {1} for width in browser.WIDTHS}


def test_every_kind_of_box_is_as_tall_as_the_others(monkeypatch) -> None:
    """In a row they stand on one line, so a taller one had its label above the rest."""
    kinds = ["<input value='Kit'>", "<input type='date'>", "<input type='number'>",
             "<input type='password'>", "<input type='file'>",
             "<select><option>Buy</select>", "<output>1,234</output>"]
    style = (ROOT / "app" / "static" / "style.css").read_text(encoding="utf-8")
    boxes = "".join(f"<label>One {kind}</label>" for kind in kinds)
    page = (f"<!doctype html><html><head><style>{style}</style></head>"
            f"<body><div class='panel'><div class='row'>{boxes}</div></div></body></html>")
    found = _answers(monkeypatch, page, """
        return Array.from(document.querySelectorAll(".panel label > *"),
                          box => Math.round(box.getBoundingClientRect().height * 10) / 10);""")
    for width, heights in found.items():
        assert len(heights) == len(kinds)
        assert max(heights) - min(heights) < 0.5, (width, heights)


def test_an_account_and_its_tick_are_seen_without_scrolling(shots: Path, monkeypatch) -> None:
    """The table may scroll inside its box; what a tick is for may not be out of sight."""
    html = (shots / "24b-linked-apps-connected.html").read_text(encoding="utf-8")
    found = _answers(monkeypatch, html, """
        const box = document.querySelector("table.accounts").parentElement.getBoundingClientRect();
        const out = [];
        document.querySelectorAll("table.accounts tbody tr").forEach(row => {
          [row.querySelector("input[type=checkbox]"), row.querySelector("th")].forEach(el => {
            const r = el.getBoundingClientRect();
            if (r.width === 0 || r.left < box.left || r.right > box.right) { out.push(el.tagName); }
          });
          out.push(getComputedStyle(row.querySelector("th")).textTransform);
        });
        return out;""")
    for width, seen in found.items():
        assert len(seen) >= 3
        assert set(seen) == {"none"}, f"{width}: a tick or a name out of sight, or in capitals"


def test_every_rendered_page_is_listed(shots: Path) -> None:
    """A page added to screenshot.py must be added to PAGES, or it goes unchecked.

    The failure this prevents is silent: a new page renders, nothing references
    it, and it is never measured at any width.
    """
    rendered = {p.stem for p in shots.glob("*.html") if p.name[0].isdigit()}
    assert rendered == set(PAGES), (
        f"only in screenshot.py: {sorted(rendered - set(PAGES))}\n"
        f"only in PAGES: {sorted(set(PAGES) - rendered)}")
