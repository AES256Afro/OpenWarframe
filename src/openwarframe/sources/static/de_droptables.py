"""DE's official drop-table page, for the few sections WFCD's parse does not carry yet.

https://www.warframe.com/droptables is the page WFCD's warframe-drop-data parses. After
Update 45 WFCD still had no Tau Fornax bounty table (its parser does not know DE's new
``tauRewards`` section), so this module reads that one section from DE's page and hands it
over in WFCD's shape. Sections WFCD already provides are never taken from here.
"""

from __future__ import annotations

import html
import logging
import re

from ...http import CachedClient

log = logging.getLogger(__name__)

URL = "https://www.warframe.com/droptables"

# DE section id -> (WFCD-style key, marker in a bounty name that shows WFCD already has it)
SECTIONS = {"tauRewards": ("tauRewards", "Tau Fornax")}

_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<(t[hd])([^>]*)>(.*?)</t[hd]>", re.S)
_CHANCE = re.compile(r"^(?P<rarity>.+?)\s*\((?P<chance>[\d.]+)%\)$")
_ROTATION = re.compile(r"^Rotation ([A-Z])$")
_UPDATED = re.compile(r"Last Update:</b>\s*([^<]+?)\s*<", re.S)


def _text(cell: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", cell)).split())


def section_html(page: str, section_id: str) -> str | None:
    """The table that follows ``<h3 id="section_id">``, or None."""
    start = page.find(f'id="{section_id}"')
    if start < 0:
        return None
    table = page.find("<table", start)
    end = page.find("</table>", table)
    return page[table:end] if table >= 0 and end >= 0 else None


def parse_bounties(table: str) -> list[dict]:
    """A bounty-style table in WFCD's shape.

    Rows are: a full-width ``th`` naming the bounty (or "Rotation X"), a ``th`` naming the
    stage, then item rows of empty cell, item name, "Rarity (chance%)". A table without
    rotation headers is put under "C", as WFCD does for the Hex and Zariman tables.
    """
    out: list[dict] = []
    bounty: dict | None = None
    rotation, stage = "C", None
    for row in _ROW.findall(table):
        cells = _CELL.findall(row)
        heads = [(attrs, _text(body)) for tag, attrs, body in cells if tag == "th"]
        datas = [_text(body) for tag, _attrs, body in cells if tag == "td"]
        if heads:
            attrs, label = heads[0]
            rot = _ROTATION.match(label)
            if rot:
                rotation = rot.group(1)
            elif 'colspan="3"' in attrs:  # full width: a new bounty
                bounty = {"bountyLevel": label, "rewards": {"A": [], "B": [], "C": []}}
                rotation, stage = "C", None
                out.append(bounty)
            else:
                stage = label
            continue
        if bounty is None or len(datas) < 3:
            continue
        name, odds = datas[1], datas[2]
        m = _CHANCE.match(odds)
        if not name or not m:
            continue
        bounty["rewards"].setdefault(rotation, []).append(
            {
                "itemName": name,
                "rarity": m.group("rarity"),
                "chance": float(m.group("chance")),
                "stage": stage,
            }
        )
    return out


def page_date(page: str) -> str | None:
    m = _UPDATED.search(page)
    return " ".join(m.group(1).split()) if m else None


def missing_sections(wfcd: dict) -> list[str]:
    """DE section ids whose content WFCD's data does not have."""
    names = [
        str(b.get("bountyLevel", ""))
        for v in wfcd.values()
        if isinstance(v, list)
        for b in v
        if isinstance(b, dict)
    ]
    return [sid for sid, (_key, marker) in SECTIONS.items() if not any(marker in n for n in names)]


def supplement(client: CachedClient, wfcd: dict, *, force: bool = False) -> str | None:
    """Add DE's sections that WFCD lacks into ``wfcd`` in place. Returns DE's page date.

    Optional: a failure is logged and leaves ``wfcd`` as it was.
    """
    wanted = missing_sections(wfcd)
    if not wanted:
        return None
    try:
        page = client.get(URL, max_age=86400, force=force).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001 - optional source
        log.warning("DE drop tables unavailable: %s", exc)
        return None
    added = 0
    for sid in wanted:
        table = section_html(page, sid)
        bounties = parse_bounties(table) if table else []
        if bounties:
            wfcd[SECTIONS[sid][0]] = bounties
            added += len(bounties)
        else:
            log.warning("DE drop tables: section %s missing or changed shape", sid)
    return page_date(page) if added else None
