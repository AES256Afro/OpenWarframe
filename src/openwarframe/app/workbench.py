"""The build workbench's routes (/api/workbench/...), kept apart from server.py.

GET  /api/workbench/builds                 saved builds, goals, teams, polarities
GET  /api/workbench/catalog?kind=&id=      what can go on one Warframe or weapon
POST /api/workbench/eval                   {kind, item, spec, goal, team} -> stats, score, capacity
POST /api/workbench/rank                   ... + slot -> every mod for that slot, best first
POST /api/workbench/optimize               ... + keep, shard_kind, owned_only -> a filled build
POST /api/workbench/compare                {ids, goal?} -> each saved build evaluated
POST /api/workbench/save | duplicate | delete | export | import
"""

from __future__ import annotations

import contextlib
import json
import threading
from pathlib import Path

from ..builds import workbench as wb
from ..builds.frames import NotAFrame
from ..builds.weapons import NotAGun

PREFIX = "/api/workbench/"


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


class Workbench:
    def __init__(self, state) -> None:
        self.state = state
        self.store = wb.BuildStore(state.settings.home / "builds.json")
        self.lock = threading.Lock()
        self._catalogs: dict[tuple, object] = {}
        self._owned: tuple[float, dict | None] | None = None

    # -- data --------------------------------------------------------------------------------

    def owned(self) -> dict[str, int] | None:
        """Mods and arcanes you have, at the best rank you have; None without an inventory."""
        path = self.state.inventory_path
        stamp = _mtime(path)
        if self._owned and self._owned[0] == stamp:
            return self._owned[1]
        out = None
        if stamp:
            from ..inventory import load_inventory

            with contextlib.suppress(Exception):
                inv = load_inventory(path)
                out = {u: max(m.get("ranks") or [0]) for u, m in inv.mods.items()}
        self._owned = (stamp, out)
        return out

    def _codex(self):
        from ..codex import Codex

        if not self.state.settings.codex_path.exists():
            raise LookupError("No game data yet.")
        return Codex(self.state.settings.codex_path)

    def catalog(self, kind: str, uid: str):
        key = (kind, uid, _mtime(self.state.settings.codex_path))
        with self.lock:
            hit = self._catalogs.get(key)
        if hit is not None:
            return hit
        with self._codex() as codex:
            cat = wb.frame_catalog(codex.conn, uid) if kind == "frame" else wb.weapon_catalog(codex.conn, uid)
        with self.lock:
            if len(self._catalogs) > 24:
                self._catalogs.clear()
            self._catalogs[key] = cat
        return cat

    def _labels(self, payload: dict) -> dict:
        """Names in the language chosen for item names (``label``), English kept in ``name``."""
        with contextlib.suppress(Exception), self._codex() as codex:
            tr = self.state._translator(codex.conn)
            if tr:
                for row in [*payload.get("mods", []), *payload.get("arcanes", [])]:
                    row["label"] = tr.by_id(row["id"], row["name"])
                payload["label"] = tr.by_id(payload["id"], payload["name"])
        return payload

    # -- routes ------------------------------------------------------------------------------

    def get(self, path: str, query: dict[str, list[str]]) -> dict:
        route = path.removeprefix(PREFIX)
        if route == "builds":
            return {
                "builds": self.store.all(),
                "goals": wb.goals_payload(),
                "teams": wb.TEAM_LABELS,
                "team_notes": wb.TEAM_NOTE,
                "polarities": wb.POLARITIES,
                "inventory": self.owned() is not None,
            }
        if route == "catalog":
            kind = (query.get("kind") or ["frame"])[0]
            uid = (query.get("id") or [""])[0][:300]
            if kind not in ("frame", "weapon") or not uid:
                return {"error": "Pick a Warframe or a weapon."}
            cat = self.catalog(kind, uid)
            owned = self.owned()
            payload = (
                wb.frame_catalog_payload(cat, owned)
                if kind == "frame"
                else wb.weapon_catalog_payload(cat, owned)
            )
            return self._labels(payload)
        return {"error": "not found"}

    def post(self, path: str, body: bytes) -> dict:
        route = path.removeprefix(PREFIX)
        req = json.loads(body.decode("utf-8") or "{}")
        if not isinstance(req, dict):
            raise ValueError("expected an object")
        if route in ("eval", "rank", "optimize"):
            return self._compute(route, req)
        if route == "compare":
            return self.compare(req)
        if route == "save":
            b = self.store.save(req.get("build"))
            return {"build": b, "builds": self.store.all()}
        if route == "duplicate":
            b = self.store.duplicate(str(req.get("id") or ""))
            return {"build": b, "builds": self.store.all()}
        if route == "delete":
            ok = self.store.delete(str(req.get("id") or ""))
            return {"deleted": ok, "builds": self.store.all()}
        if route == "export":
            return self.export(req)
        if route == "import":
            return {"build": wb.decode_build(str(req.get("text") or ""))}
        return {"error": "not found"}

    def _compute(self, route: str, req: dict) -> dict:
        kind = req.get("kind")
        uid = str(req.get("item") or "")[:300]
        if kind not in ("frame", "weapon") or not uid:
            return {"error": "Pick a Warframe or a weapon."}
        cat = self.catalog(kind, uid)
        owned = self.owned()
        goal, team = str(req.get("goal") or "balanced"), str(req.get("team") or "squad")
        spec = req.get("spec")
        owned_only = bool(req.get("owned_only")) and owned is not None
        if route == "eval":
            fn = wb.evaluate_frame if kind == "frame" else wb.evaluate_weapon
            return fn(cat, spec, goal=goal, team=team, owned=owned)
        if route == "rank":
            fn = wb.rank_frame_slot if kind == "frame" else wb.rank_weapon_slot
            return fn(
                cat,
                spec,
                str(req.get("slot") or ""),
                goal=goal,
                team=team,
                owned=owned,
                owned_only=owned_only,
            )
        keep = req.get("keep") is not False
        if kind == "frame":
            shard_kind = str(req.get("shard_kind") or "")
            return wb.optimize_frame(
                cat,
                spec,
                goal=goal,
                team=team,
                owned=owned,
                owned_only=owned_only,
                keep=keep,
                shard_kind=shard_kind,
            )
        return wb.optimize_weapon(
            cat, spec, goal=goal, team=team, owned=owned, owned_only=owned_only, keep=keep
        )

    def _evaluate_build(self, b: dict, goal: str | None = None) -> dict:
        owned = self.owned()
        out = {}
        for part, p in b["parts"].items():
            kind = wb.PART_KIND[part]
            try:
                cat = self.catalog(kind, p["item"])
                fn = wb.evaluate_frame if kind == "frame" else wb.evaluate_weapon
                out[part] = fn(cat, p["spec"], goal=goal or b["goal"], team=b["team"], owned=owned)
            except (NotAFrame, NotAGun, LookupError) as exc:
                out[part] = {"error": str(exc)}
        return out

    def compare(self, req: dict) -> dict:
        ids = [str(i) for i in (req.get("ids") or [])][:3]
        goal = req.get("goal") or None
        saved = {b["id"]: b for b in self.store.all()}
        rows = []
        for i in ids:
            b = saved.get(i)
            if b is None:
                continue
            rows.append(
                {
                    "id": b["id"],
                    "name": b["name"],
                    "goal": goal or b["goal"],
                    "team": b["team"],
                    "parts": self._evaluate_build(b, goal),
                }
            )
        return {"builds": rows}

    def export(self, req: dict) -> dict:
        if req.get("id"):
            b = next((x for x in self.store.all() if x["id"] == req["id"]), None)
            if b is None:
                return {"error": "That build isn't saved any more."}
        else:
            b = wb.clean_build(req.get("build"))
        with self._codex() as codex:
            names = wb.names_for(codex.conn, b)
        return {"text": wb.export_text(b, names, self._evaluate_build(b))}


def workbench_for(state) -> Workbench:
    wbx = getattr(state, "_workbench", None)
    if wbx is None:
        wbx = state._workbench = Workbench(state)
    return wbx


def handle_get(state, path: str, query: dict[str, list[str]]) -> dict:
    try:
        return workbench_for(state).get(path, query)
    except (NotAFrame, NotAGun, LookupError) as exc:
        return {"error": str(exc)}


def handle_post(state, path: str, body: bytes) -> dict:
    """Errors the player can act on come back as {"error": ...}; the server turns anything else
    into a 400 with the message."""
    try:
        return workbench_for(state).post(path, body)
    except (NotAFrame, NotAGun, LookupError, KeyError) as exc:
        return {"error": str(exc).strip("'\"")}
