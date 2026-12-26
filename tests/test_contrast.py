"""Text against what it sits on, measured off the stylesheet itself.

Dark mode drew white on its accent at 3.18:1 down to 2.64:1, on the teal and
amber accents at under 2:1, and on badges at 2.60:1. Light table headers
were 4.03:1, and the light teal and amber buttons under 4.5:1 too. 4.5:1 is
the floor for text this size (WCAG 1.4.3). Read from style.css, so a colour
changed later is measured again.
"""

from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest

from app import theming
from appcore.shell.testing import browser

CSS = (Path(__file__).resolve().parent.parent / "app" / "static" / "style.css").read_text(
    encoding="utf-8")
FLOOR = 4.5
ACCENTS = ("teal", "violet", "amber")
HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


def _tokens(selector: str, css: str = CSS) -> dict[str, str]:
    """The custom properties set in the first rule for exactly `selector`."""
    found = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", css)
    assert found, f"no rule for {selector}"
    return dict(re.findall(r"--([\w-]+)\s*:\s*([^;]+);", found.group(1)))


def _theme(mode: str, accent: str | None) -> dict[str, str]:
    """The tokens in force, in the order the cascade applies them. An accent's
    own rule matches in both modes and comes after the dark block, so what it
    sets that the dark accent rule does not is in force in dark mode too."""
    tokens = dict(_tokens(":root"))
    if mode == "dark":
        tokens.update(_tokens('body[data-theme="dark"]'))
    if accent:
        tokens.update(_tokens(f'body[data-accent="{accent}"]'))
        if mode == "dark":
            tokens.update(_tokens(f'body[data-theme="dark"][data-accent="{accent}"]'))
    return tokens


THEMES = [(mode, accent) for mode in ("light", "dark") for accent in (None, *ACCENTS)]
IDS = [f"{mode}-{accent or 'indigo'}" for mode, accent in THEMES]


@pytest.mark.parametrize("mode, accent", THEMES, ids=IDS)
def test_a_buttons_words_are_legible_on_its_gradient(mode, accent):
    t = _theme(mode, accent)
    stops = HEX.findall(t["accent-grad"])

    assert len(stops) == 2
    assert [theming.contrast(t["on-accent"], s) >= FLOOR for s in stops] == [True, True], (
        [(s, theming.contrast(t["on-accent"], s)) for s in stops])


@pytest.mark.parametrize("mode, accent", THEMES, ids=IDS)
def test_a_badges_words_are_legible_on_every_badge(mode, accent):
    t = _theme(mode, accent)

    weak = {name: theming.contrast(t["on-badge"], t[name])
            for name in ("accent", "up", "muted", "down")
            if theming.contrast(t["on-badge"], t[name]) < FLOOR}

    assert weak == {}


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_a_table_heading_is_legible_on_its_band(mode):
    t = _theme(mode, None)

    assert theming.contrast(t["muted"], t["sunken"]) >= FLOOR
    assert theming.contrast(t["muted"], t["bg"]) >= FLOOR


@pytest.mark.parametrize("selector, token", [
    (".badge", "on-badge"), (".wizrail .wiz-done .wiznum", "on-badge"),
    ("button", "on-accent"), ("button.primary", "on-accent"), ("a.button", "on-accent"),
])
def test_the_words_are_drawn_in_the_colour_measured_above(selector, token):
    # The selector alone or in a list: `button, a.button {` is a rule for both.
    rule = re.search(r"(?m)^(?:[^{}\n]*,\s*)?" + re.escape(selector)
                     + r"(?:\s*,[^{}]*)?\s*\{([^}]*)\}", CSS)

    assert rule, selector
    assert re.search(r"(?<![\w-])color:\s*var\(--" + token + r"\)", rule.group(1)), selector


def test_the_device_dark_mode_is_the_chosen_dark_mode():
    """Declared twice by design (the stylesheet's rule 1), so measured once
    and held equal."""
    auto = re.search(r"@media \(prefers-color-scheme: dark\)\s*\{(.*?)\n\}", CSS, re.S)
    assert auto
    assert _tokens('body[data-theme="auto"]', auto.group(1)) == _tokens('body[data-theme="dark"]')
    for accent in ACCENTS:
        assert (_tokens(f'body[data-theme="auto"][data-accent="{accent}"]', CSS)
                == _tokens(f'body[data-theme="dark"][data-accent="{accent}"]'))


@pytest.mark.visual
@pytest.mark.parametrize("theme, device, drawn", [
    ("light", "dark", "normal"), ("dark", "light", "dark"),
    ("auto", "light", "normal"), ("auto", "dark", "dark")])
def test_the_browser_draws_its_own_parts_for_the_theme(theme, device, drawn):
    """The icon in a date box was black on black in the dark theme, and the page's
    scrollbar white beside it."""
    answer = browser.answer(f'''<!doctype html><html><head><style>{CSS}</style></head>
        <body data-theme="{theme}"><input type="date"><pre id="result"></pre><script>
        var scheme = (it) => getComputedStyle(it).colorScheme;
        document.getElementById("result").textContent = JSON.stringify([
          matchMedia("(prefers-color-scheme: dark)").matches,
          scheme(document.documentElement), scheme(document.querySelector("input"))]);
        </script></body></html>''', 500,
        f"--blink-settings=preferredColorScheme={('dark', 'light').index(device)}")
    assert answer == [device == "dark", drawn, drawn]


# --------------------------------------------------------------------------- #
# A chart's colours against each other
# --------------------------------------------------------------------------- #

# What each kind of colour vision makes of a colour, on its linear channels: Machado,
# Oliveira and Fernandes (2009), at full severity.
SIGHT = {
    "most people": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413),
                     (-0.011820, 0.042940, 0.968881)),
    "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216),
                   (-0.003882, -0.048116, 1.051998)),
    "tritanopia": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602),
                   (0.004733, 0.691367, 0.303900)),
}
# A chart's first three colours, then its fourth: `renderSpec` in charts.js.
SERIES = ("viz-1", "viz-2", "viz-3", "text")


def _perceived(colour: str, sight: str) -> tuple[float, ...]:
    """The colour in OKLab, where the distance between two is how different they look."""
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    r, g, b = (min(1, max(0, sum(m * c for m, c in zip(row, linear, strict=True))))
               for row in SIGHT[sight])
    lms = [(x * r + y * g + z * b) ** (1 / 3) for x, y, z in (
        (0.4122214708, 0.5363325363, 0.0514459929), (0.2119034982, 0.6806995451, 0.1073969566),
        (0.0883024619, 0.2817188376, 0.6299787005))]
    return tuple(sum(m * c for m, c in zip(row, lms, strict=True)) for row in (
        (0.2104542553, 0.7936177850, -0.0040720468), (1.9779984951, -2.4285922050, 0.4505937099),
        (0.0259040371, 0.7827717662, -0.8086757660)))


def _apart(one: str, other: str, sight: str) -> float:
    return 100 * sum((a - b) ** 2 for a, b in zip(
        _perceived(one, sight), _perceived(other, sight), strict=True)) ** 0.5


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("sight, least", [
    ("most people", 15), ("deuteranopia", 9), ("protanopia", 9), ("tritanopia", 9)])
def test_no_two_colours_in_a_chart_look_the_same(mode, sight, least):
    """Green and ochre were 5 to 7 apart to somebody red-green colour blind, where 8 is
    the least that two lines can be told apart by."""
    colours = {name: _theme(mode, None)[name] for name in SERIES}

    alike = {(a, b): round(_apart(colours[a], colours[b], sight), 1)
             for a, b in itertools.combinations(SERIES, 2)
             if _apart(colours[a], colours[b], sight) < least}

    assert alike == {}


def test_two_colours_that_do_look_the_same_would_be_caught():
    """The pair the charts used to draw."""
    assert _apart("#1a7f37", "#aa5f04", "most people") > 15
    assert _apart("#1a7f37", "#aa5f04", "deuteranopia") < 8


def test_a_chart_draws_in_the_colours_measured_above():
    script = (Path(__file__).resolve().parent.parent / "app" / "static" / "charts.js").read_text(
        encoding="utf-8")
    drawn = dict(re.findall(r'(\w+): v\("--([\w-]+)"\)', script))
    [palette] = re.findall(r"const palette = \[([^\]]+)\]", script)

    assert tuple(drawn[one.strip().removeprefix("t.")] for one in palette.split(",")) == SERIES
