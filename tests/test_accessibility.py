"""Milestone 6: accessibility and platform-aware text. No network, no browser."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path

import pytest

from openwarframe.app.data import build_app_data
from openwarframe.app.server import AppState, page_source
from openwarframe.codex import Codex
from openwarframe.config import Settings
from test_app import server  # noqa: F401
from test_codex_build import codex_path  # noqa: F401
from test_guide import _report

STATIC = Path(__file__).parents[1] / "src/openwarframe/app/static"
PAGE = page_source()
MINI = (STATIC / "mini.html").read_text(encoding="utf-8")


# -- what this computer and account can do ------------------------------------------------------


@pytest.mark.parametrize(
    ("platform", "supported", "game_here", "grab"),
    [
        ("pc", True, True, True),
        ("pc", False, True, False),
        ("ps4", True, False, False),
        ("swi", False, False, False),
    ],
)
def test_capabilities_follow_the_os_and_the_account(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    supported: bool,
    game_here: bool,
    grab: bool,
):
    from openwarframe.live import ocr
    from openwarframe.sources.account import session

    monkeypatch.setattr(session, "SUPPORTED", supported)
    monkeypatch.setattr(ocr, "ocr_available", lambda: True)
    caps = AppState(Settings(home=tmp_path, platform=platform)).capabilities()
    assert caps["game_here"] is game_here and caps["grab"] is grab
    assert caps["ocr"] is game_here  # a console account has no game window here to read
    assert caps["platform_label"] in ("PC", "PlayStation", "Nintendo Switch")


def test_the_setup_screen_is_told_what_works_here(server):  # noqa: F811
    base, state = server
    state.cache = {"error": "Connect your Warframe account to get started.", "setup": True}
    state.cache_fp = state._fingerprint()
    data = json.loads(urllib.request.urlopen(base + "/api/data").read())
    assert data["setup"] and set(data["caps"]) >= {"game_here", "grab", "ocr", "platform_label"}


def test_steel_path_counts_as_unlocked_only_once_reached(codex_path: Path):  # noqa: F811
    r = _report()  # 266 of 269 nodes, 102 Steel Path nodes done
    assert build_app_data(r, Codex(codex_path), None)["meta"]["steel_path_unlocked"] is True
    r.headline.steel_path_done = 0
    assert build_app_data(r, Codex(codex_path), None)["meta"]["steel_path_unlocked"] is False
    r.headline.starchart_done = r.headline.starchart_total
    assert build_app_data(r, Codex(codex_path), None)["meta"]["steel_path_unlocked"] is True


# -- contrast (WCAG AA, 4.5:1 for normal text) -------------------------------------------------


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", block))


def _ratio(a: str, b: str) -> float:
    def lum(h: str) -> float:
        rgb = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


DARK = _tokens(PAGE[PAGE.index(":root{") : PAGE.index("@media (prefers-color-scheme: light)")])
LIGHT = {
    **DARK,
    **_tokens(PAGE[PAGE.index("@media (prefers-color-scheme: light)") : PAGE.index("*{box-sizing")]),
}
PAIRS = [  # (text, background) as the page draws them
    ("ok", "ok-soft"),
    ("warn", "warn-soft"),
    ("bad", "bad-soft"),
    ("violet", "violet-soft"),
    ("gold", "gold-soft"),  # mastered pill
    ("cyan", "cyan-soft"),  # leveling pill, selected tab
    ("on-accent", "gold"),  # primary button
    ("on-accent", "cyan"),  # pressed chip and segment
    ("muted", "panel"),
    ("muted", "bg"),
    ("fg", "panel"),
    ("bad", "panel"),  # setup field message
]


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize(("fg", "bg"), PAIRS)
def test_text_meets_wcag_aa_contrast(theme: str, fg: str, bg: str):
    t = DARK if theme == "dark" else LIGHT
    assert _ratio(t[fg], t[bg]) >= 4.5, f"{theme}: --{fg} on --{bg}"


def test_text_can_grow_to_200_percent():
    assert '[2,"200%"]' in PAGE


# -- keyboard and screen readers ----------------------------------------------------------------


def test_rows_tabs_and_dialogs_work_without_a_mouse():
    # a row opens with a real button in its name cell; the row itself is not a fake control
    assert '<button type="button" class="rowbtn" data-row="' in PAGE
    assert "aria-expanded=\"'+open+'\"" in PAGE and 'aria-controls="det-' in PAGE
    assert "<tr data-i=\"'+esc(r.id)+'\">" in PAGE and 'tabindex="0" aria-expanded' not in PAGE
    assert "ArrowDown" in PAGE and 'aria-orientation","vertical' in PAGE  # the view list
    assert '<dialog id="consent"' in PAGE and "showModal()" in PAGE
    assert "function keepFocus" in PAGE and "keepFocus(renderAllNow)" in PAGE  # every redraw keeps focus


def test_focus_comes_back_to_the_same_filter_chip():
    # a chip is data-f plus data-v: the key must use every data- attribute, not just the first
    body = PAGE[PAGE.index("function focusKey") : PAGE.index("function keepFocus")]
    assert "return el.tagName" not in body.split("for(")[1].split("}")[0]  # no early return in the loop
    assert 'key+="["+a.name' in body


def test_feedback_is_announced():
    assert 'id="toast" role="status" aria-live="polite"' in PAGE
    assert 'role="status" aria-live="polite"' in MINI
    # the region is always rendered (hidden visually when empty) so the first toast is heard,
    # and the text is set a frame after clearing it
    toast_tag = re.search(r'<div[^>]*id="toast"[^>]*>', PAGE).group(0)
    assert " hidden" not in toast_tag and 'class="toast empty"' in toast_tag
    assert ".toast.empty, .sr-only{" in PAGE
    assert "nextFrame(function(){" in PAGE
    # a new reward pick goes to its own polite region, outside the redrawn view
    assert 'id="announce" role="status" aria-live="polite"' in PAGE
    assert 'announce("Pick: "' in PAGE


def test_action_toasts_wait_and_can_be_reached():
    assert "TOAST.hold=true" in PAGE  # hover or focus keeps it open
    assert 'x.textContent="Dismiss"' in PAGE
    assert 'aria-keyshortcuts","Alt+U"' in PAGE and "function toastKey" in PAGE
    assert "<kbd>Alt</kbd>+<kbd>U</kbd>" in PAGE  # listed in the shortcuts dialog
    assert "function placeToast" in PAGE  # never covers the focused control


def test_long_actions_are_busy_until_they_settle():
    for key in ("refresh", "grab", "export", "updatedata", "estimate"):
        assert f'data-busy="{key}"' in PAGE, key
    assert "data-busy=\"build:'" in PAGE and "data-busy=\"fbuild:'" in PAGE
    assert 'setAttribute("aria-busy","true")' in PAGE and 'lbl.textContent="Working…"' in PAGE
    assert PAGE.count("whileBusy(") >= 9
    # Warframe builds show the same placeholder as gun builds while they are worked out
    assert "data-fbuildout" in PAGE and "el.innerHTML=WORKING" in PAGE


def test_disabled_buttons_look_disabled():
    assert '.btn:disabled, .btn[aria-disabled="true"]' in PAGE and "cursor:not-allowed" in PAGE


def test_failed_requests_are_not_silent():
    body = PAGE[PAGE.index("function api(") : PAGE.index("function apiOk(")]
    assert "r.ok" in body and "d.error=" in body
    save = PAGE[PAGE.index("function savePrefs") : PAGE.index("function goalsDone")]
    assert 'apiOk("/api/prefs"' in save and 'failed("Could not save your change.")' in save


def test_a_failed_game_data_update_keeps_the_data():
    assert (
        "Could not download game data. Your current data is unchanged. Check your connection and try again."
        in PAGE
    )
    upd = PAGE[PAGE.index("function updateGameData") : PAGE.index("function exportAccount")]
    assert "d._failed" in upd and "var why=gameDataFailed(d.error);" in upd and "toast(why, 15000)" in upd
    # raw exception text is never passed on
    assert "function plainMsg" in PAGE


def test_price_messages_say_what_happened():
    assert "Could not reach warframe.market. Check your connection and try again." in PAGE
    assert "p.rate_limited" in PAGE and "p.failed" in PAGE
    assert "Object.keys(p).length" not in PAGE  # "failed" and "rate_limited" are not prices
    assert "Try again in a minute." in PAGE


def test_csv_export_neutralises_formulas():
    m = re.search(r"function csvCell\(v\)\{.*\}\n", PAGE)
    assert m and "^[=+\\-@\\t\\r]" in m.group(0)
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    cases = ["=1+1", "+1", "-2", "@SUM(A1)", "\tx", "\rx", "plain", 'say "hi", ok', -5, 3.5, None]
    script = m.group(0) + f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(csvCell)));"
    out = json.loads(subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out == [
        "'=1+1",
        "'+1",
        "'-2",
        "'@SUM(A1)",
        "'\tx",
        '"\'\rx"',
        "plain",
        '"say ""hi"", ok"',
        "-5",
        "3.5",
        "",
    ]


def test_headings_and_view_label():
    assert '<div class="wrap" id="view" role="tabpanel" aria-labelledby="title">' in PAGE
    assert PAGE.count("<h1") == 1  # setup no longer adds a second h1
    assert "<h4" not in PAGE  # no jump from h1 to h4 in item details
    assert '<h2 class="sr-only">Items to finish</h2>' in PAGE  # h1 to h3 in Finish an item


def test_column_tips_are_reachable_by_keyboard():
    assert "aria-describedby=\"tip-'" in PAGE and 'role="tooltip"' in PAGE
    assert "th:hover .tiptext, th:focus-within .tiptext{display:block}" in PAGE
    assert " title=\"'+esc(c.tip)" not in PAGE  # no title-only tip


def test_setup_says_what_is_missing():
    assert "Paste your 24-character account ID" in PAGE
    assert 'aria-describedby="setup-id-msg"' in PAGE and '<label for="setup-plat">Platform</label>' in PAGE


def test_sub_views_are_not_filter_chips():
    assert '<span class="seg subs" role="group"' in PAGE
    assert 'class="chip" type="button" data-sub=' not in PAGE


def test_large_text_lets_the_page_scroll():
    # from 150% the page scrolls as a whole, so the table never shrinks to nothing
    assert 'root.classList.toggle("big-text", z>=1.5)' in PAGE
    assert "html.big-text{overflow:auto" in PAGE and "body.big-text .wrap{overflow:visible" in PAGE


def test_focus_is_kept_after_goal_actions_and_under_sticky_headers():
    assert "function focusNextGoal" in PAGE and 'id="goals-h" tabindex="-1"' in PAGE
    assert "scroll-padding-top" in PAGE


def test_placeholders_and_stale_picks_keep_contrast():
    assert "::placeholder{color:var(--muted)" in PAGE
    assert "opacity:.6" not in MINI and "OLDER PICK" in MINI


def test_drop_overlay_text_is_light_in_every_theme():
    rule = re.search(r"\.drop\{[^}]*\}", PAGE).group(0)
    assert "color:#ffffff" in rule


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("bg", ["bg", "panel"])
def test_form_field_borders_meet_3_to_1(theme: str, bg: str):
    t = DARK if theme == "dark" else LIGHT
    assert _ratio(t["field"], t[bg]) >= 3, f"{theme}: --field on --{bg}"
    assert "border:1px solid var(--field)" in PAGE


def test_the_page_no_longer_guesses_the_platform_for_inventory_text():
    # every inventory hint goes through invHint(), which asks the server what works here
    assert "With Warframe running, click Get inventory from game." not in PAGE
    assert PAGE.count("invHint(") >= 5
    assert "Rewards tab" not in MINI


def test_every_control_has_a_name():
    # every <button> has text or an aria-label; every <input> has a label (around it or by id)
    for m in re.finditer(r"<button\b([^>]*)>(.*?)</button>", PAGE, re.S):
        attrs, inner = m.groups()
        assert "aria-label" in attrs or re.sub(r"<[^>]+>", "", inner).strip(), m.group(0)[:80]
    for m in re.finditer(r"<input\b([^>]*)>", PAGE):
        attrs = m.group(1)
        if 'type="hidden"' in attrs or 'type="file"' in attrs:
            continue
        ident = re.search(r'id="([^"]+)"', attrs)
        before = PAGE[max(0, m.start() - 300) : m.start()]
        wrapped = before.rfind("<label") > before.rfind("</label>")  # <label><input> text</label>
        labelled = wrapped or "aria-label" in attrs or (ident and f'for="{ident.group(1)}"' in PAGE)
        assert labelled, m.group(0)[:80]
