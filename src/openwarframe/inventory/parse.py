"""Parse the game's inventory JSON (the document the client receives from inventory.php).

Field reference: SpaceNinjaServer ``IInventoryClient``. Only the sections the app needs
are read; everything else is ignored, so newer game versions keep working.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

# Arrays that hold built equipment (each entry has ItemType and usually XP).
EQUIPMENT_SECTIONS = (
    "Suits",
    "LongGuns",
    "Pistols",
    "Melee",
    "SpaceSuits",
    "SpaceGuns",
    "SpaceMelee",
    "Sentinels",
    "SentinelWeapons",
    "KubrowPets",
    "MoaPets",
    "MechSuits",
    "Hoverboards",
    "OperatorAmps",
    "CrewShipHarnesses",
    "CrewShips",
)

REFINEMENTS = (("Platinum", "Radiant"), ("Gold", "Flawless"), ("Silver", "Exceptional"), ("Bronze", "Intact"))


def refinement_of(relic_path: str) -> str:
    for suffix, label in REFINEMENTS:
        if relic_path.endswith(suffix):
            return label
    return "Intact"


def relic_base(relic_path: str) -> str:
    """Canonical relic id used by the codex (the Intact / Bronze variant)."""
    for suffix, _ in REFINEMENTS:
        if relic_path.endswith(suffix):
            return relic_path[: -len(suffix)] + "Bronze"
    return relic_path


@dataclass
class Inventory:
    loaded_at: datetime
    source: str
    equipment: dict[str, int] = field(default_factory=dict)  # uniqueName -> copies built
    equipment_xp: dict[str, int] = field(default_factory=dict)  # uniqueName -> highest XP seen
    misc: dict[str, int] = field(default_factory=dict)  # MiscItems: resources, parts, relics
    recipes: dict[str, int] = field(default_factory=dict)  # owned blueprints
    relics: dict[str, dict[str, int]] = field(default_factory=dict)  # canonical relic -> refinement -> count
    pending: list[dict] = field(default_factory=list)  # foundry queue
    credits: int | None = None
    platinum: int | None = None
    endo: int | None = None
    regal_aya: int | None = None
    mods: dict[str, dict] = field(default_factory=dict)  # uniqueName -> {"unranked": n, "ranks": [lvl, ...]}
    # Warframes fed to the Helminth (InfestedFoundry.ConsumedSuits); None = no Helminth data in the file
    helminth_fed: list[str] | None = None
    # QuestKeys: quest key uniqueName -> finished; None = no quest data in the file
    quests: dict[str, bool] | None = None
    founder: int | None = None  # Founder pack tier (Founder), None when absent
    focus: dict[str, int] = field(default_factory=dict)  # FocusXP: school code -> unspent Focus
    evolutions: dict[str, int] = field(default_factory=dict)  # EvolutionProgress: Incarnon weapon -> rank
    # Affiliations: syndicate tag -> (rank, standing); None = no syndicate data in the file
    affiliations: dict[str, tuple[int, int]] | None = None
    # DailyAffiliation<Key>: standing still to earn today, keyed as in the profile ("Default" for the bare key)
    daily_left: dict[str, int] | None = None
    # when DE served this inventory (the time inside LastInventorySync's ObjectId); None when absent
    synced_at: datetime | None = None

    def owns(self, unique_name: str) -> bool:
        return self.equipment.get(unique_name, 0) > 0

    def count(self, unique_name: str) -> int:
        return (
            self.misc.get(unique_name, 0)
            + self.recipes.get(unique_name, 0)
            + self.equipment.get(unique_name, 0)
        )


def _date(v) -> str | None:
    try:
        ms = int(v["$date"]["$numberLong"])
        return datetime.fromtimestamp(ms / 1000, UTC).isoformat()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _rows(data: dict, section: str) -> list[dict]:
    """The rows of one inventory section that are objects; anything else is skipped."""
    v = data.get(section)
    return [e for e in v if isinstance(e, dict)] if isinstance(v, list) else []


def _type(e: dict) -> str | None:
    t = e.get("ItemType")
    return t if isinstance(t, str) and t else None


def _count(v) -> int:
    """A count or XP value as a whole number; 0 when it is missing or not a number."""
    n = _amount(v)
    if n is None and isinstance(v, str):
        try:
            n = int(float(v))
        except ValueError:
            n = None
    return n if n is not None and n > 0 else 0


def parse_inventory(data: dict, *, source: str = "file") -> Inventory:
    if not isinstance(data, dict) or ("Suits" not in data and "MiscItems" not in data):
        raise ValueError(
            "This does not look like a Warframe inventory (it has no Suits or MiscItems section). "
            "Use Get inventory in the app, or load the inventory JSON file the game data tools save."
        )
    inv = Inventory(loaded_at=datetime.now(UTC), source=source)
    for section in EQUIPMENT_SECTIONS:
        for e in _rows(data, section):
            t = _type(e)
            if not t:
                continue
            inv.equipment[t] = inv.equipment.get(t, 0) + 1
            inv.equipment_xp[t] = max(inv.equipment_xp.get(t, 0), _count(e.get("XP")))
    for e in _rows(data, "MiscItems"):
        t, n = _type(e), _count(e.get("ItemCount"))
        if not t or n <= 0:
            continue
        inv.misc[t] = inv.misc.get(t, 0) + n
        if "/Projections/" in t:
            base = relic_base(t)
            inv.relics.setdefault(base, {})
            ref = refinement_of(t)
            inv.relics[base][ref] = inv.relics[base].get(ref, 0) + n
    for e in _rows(data, "Recipes"):
        t, n = _type(e), _count(e.get("ItemCount"))
        if t and n > 0:
            inv.recipes[t] = inv.recipes.get(t, 0) + n
    for e in _rows(data, "PendingRecipes"):
        t = _type(e)
        if t:
            inv.pending.append({"recipe": t, "ready_at": _date(e.get("CompletionDate"))})
    for e in _rows(data, "RawUpgrades"):
        t, n = _type(e), _count(e.get("ItemCount"))
        if t and n > 0:
            inv.mods.setdefault(t, {"unranked": 0, "ranks": []})["unranked"] += n
    for e in _rows(data, "Upgrades"):
        t = _type(e)
        if not t:
            continue
        try:
            fp = e.get("UpgradeFingerprint")
            lvl = _count((json.loads(fp) if isinstance(fp, str) else fp or {}).get("lvl", 0))
        except (ValueError, AttributeError, TypeError):
            lvl = 0
        inv.mods.setdefault(t, {"unranked": 0, "ranks": []})["ranks"].append(lvl)
    foundry = data.get("InfestedFoundry")
    if isinstance(foundry, dict):
        inv.helminth_fed = [
            c["s"]
            for c in foundry.get("ConsumedSuits") or []
            if isinstance(c, dict) and isinstance(c.get("s"), str)
        ]
    if isinstance(data.get("QuestKeys"), list):
        inv.quests = {}
        for e in _rows(data, "QuestKeys"):
            t = _type(e)
            if t:
                inv.quests[t] = inv.quests.get(t, False) or e.get("Completed") is True
    focus = data.get("FocusXP")
    if isinstance(focus, dict):
        inv.focus = {k: n for k, v in focus.items() if isinstance(k, str) and (n := _count(v)) > 0}
    for e in _rows(data, "EvolutionProgress"):
        t = _type(e)
        if t:
            inv.evolutions[t] = _count(e.get("Rank"))
    if isinstance(data.get("Affiliations"), list):
        inv.affiliations = {}
        for e in _rows(data, "Affiliations"):
            tag = e.get("Tag")
            if isinstance(tag, str) and tag:
                # ranks and standing go below zero with opposed syndicates
                inv.affiliations[tag] = (_amount(e.get("Title")) or 0, _amount(e.get("Standing")) or 0)
    daily = {
        k.removeprefix("DailyAffiliation") or "Default": n
        for k, v in data.items()
        if isinstance(k, str) and k.startswith("DailyAffiliation") and (n := _amount(v)) is not None
    }
    inv.daily_left = daily or None
    inv.synced_at = _oid_time(data.get("LastInventorySync"))
    inv.founder = _amount(data.get("Founder"))
    # wallet values end up on screen: only whole numbers get through, whatever the file says
    inv.endo = _amount(data.get("FusionPoints"))
    inv.regal_aya = _amount(data.get("PrimeTokens"))
    inv.credits = _amount(data.get("RegularCredits"))
    paid, free = _amount(data.get("PremiumCredits")), _amount(data.get("PremiumCreditsFree"))
    inv.platinum = None if paid is None and free is None else (paid or 0) + (free or 0)
    return inv


def _amount(v) -> int | None:
    """A wallet amount as an int, or None when it is missing or not a number."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v == v and abs(v) != float("inf"):
        return int(v)
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        return int(v.strip())
    if isinstance(v, dict):  # MongoDB-style {"$numberLong": "123"}
        return _amount(v.get("$numberLong") or v.get("$numberInt"))
    return None


def _oid_time(v) -> datetime | None:
    """The time inside a MongoDB ObjectId ({"$oid": "<24 hex>"}): its first 4 bytes are Unix seconds."""
    oid = v.get("$oid") if isinstance(v, dict) else None
    if not isinstance(oid, str) or len(oid) != 24:
        return None
    try:
        return datetime.fromtimestamp(int(oid[:8], 16), UTC)
    except (ValueError, OverflowError, OSError):
        return None


def unwrap(data):
    """The inventory itself. Some tools wrap it as {"InventoryJson": <object or JSON text>}."""
    if isinstance(data, dict) and "InventoryJson" in data:
        raw = data["InventoryJson"]
        return json.loads(raw) if isinstance(raw, str) else raw
    return data


def load_inventory(path: Path) -> Inventory:
    data = unwrap(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    inv = parse_inventory(data, source=str(path))
    # when the inventory was saved, not when it was read: an old file must look old
    with contextlib.suppress(OSError):
        inv.loaded_at = datetime.fromtimestamp(Path(path).stat().st_mtime, UTC)
    return inv
