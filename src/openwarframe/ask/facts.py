"""What the model is told about the account: short lines of facts, picked for the question.

The app has already worked out what is missing, where it drops and what to run, so the model
only has to choose and explain. A local model often holds just 4,000 to 8,000 tokens, far less
than the account, so sections the question is about come first and the rest fills what is left.
Every line is whole: a section is cut between lines, never inside one.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

CHARS_PER_TOKEN = 3  # item names and numbers take more tokens than plain English (about 4)
MAX_NAMED = 4  # items looked up from one question

_RULES = """You answer questions inside OpenWarframe, an app for players of the game Warframe. \
The app worked out the facts below from the player's account and the current game data.

Rules:
- Take every item name, place, drop chance, count and date from the facts. What you remember about \
Warframe may be out of date, so never add a drop place, a chance or a number that is not in the facts.
- When the facts do not answer the question, {first}say so in one sentence and name the app view to open: \
All items (how to get any item), What to farm, Live, Tau, Relics, Build workbench.
- When the player asks for a mod build, tell them to open Build workbench, where the app calculates one. \
Never write a build yourself.
- Start with the one thing to do first and why. Then at most five short bullet points.
- Copy names exactly as the facts write them. Write in English, unless the question is in another language: \
then write in that one."""
INSTRUCTIONS = _RULES.format(first="")
INSTRUCTIONS_WITH_LOOKUPS = _RULES.format(
    first="call the tool that can. Its result counts as facts. Only when no tool has it, "
)


@dataclass
class Facts:
    text: str
    used: list[str] = field(default_factory=list)  # titles of the sections that are in the text
    left_out: list[str] = field(default_factory=list)  # titles that had something but no room


def estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


# -- names in the question -----------------------------------------------------------------------

GEAR = frozenset(
    ["Warframe", "Archwing", "Primary", "Secondary", "Melee", "Archgun", "Archmelee", "Amp", "K-Drive"]
    + ["Necramech", "Companion", "Companion Weapon", "Railjack Weapon", "Modular Part"]
)
OTHER = frozenset(["Resource", "Gear", "Mod", "Arcane", "Quest", "Extractor", "Special", "Railjack Mod"])
# One-word names that are also everyday words count only when written with their capital letter.
# One-word mods (Flow, Reach, Rush, Hunt) always need it: most of them are such words.
EVERYDAY = re.compile(
    r"war|hate|dread|despair|pride|wrath|harmony|shade|temple|slap|zip|mire|mark|stock|boot|"
    r"locker|salvage|scrap|seed|drip|bile|numb|unity|arsenal|credits|infection|nightwave|"
    r"railjack|override|chips|runway|splat|twitch|boar|seer|stitch|tremor|talons|pennant|"
    r"armchair|insignia|quanta",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W_]+(?:['\u2019-][^\W_]+)*")


def _norm(text: str) -> str:
    return " ".join(w.lower().replace("\u2019", "'") for w in _WORD.findall(text))


class NameIndex:
    """Finds the items a question names. Built once per game database and data set."""

    def __init__(self, rows, items: list[dict] = (), relics: list[dict] = ()) -> None:
        self.by_name: dict[str, tuple[str, str]] = {}  # normalised name -> (id, category)
        self.titles: dict[str, str] = {}  # normalised name -> the name as it is written
        for uid, name, category in rows:
            if category in GEAR or category in OTHER:
                self._add(name, uid, category)
        for i in items:  # what the app shows, which may be in another language
            self._add(i["name"], i["id"], i["category"], force=True)
        for r in relics:
            self._add(r["name"], r["id"], "Relic", force=True)
        self.longest = max((n.count(" ") + 1 for n in self.by_name), default=0)

    def _add(self, name: str, uid: str, category: str, *, force: bool = False) -> None:
        key = _norm(name or "")
        if not key or key.isdigit():
            return
        have = self.by_name.get(key)
        if have is None or force or (category in GEAR and have[1] not in GEAR):
            self.by_name[key] = (uid, category)
            self.titles[key] = name

    def lookup(self, name: str) -> tuple[str, str] | None:
        """(id, name) of the item with this name, however it is capitalised."""
        key = _norm(name)
        for k in (key, key.removesuffix(" relic"), key.removesuffix(" blueprint"), key.removesuffix("s")):
            if k in self.by_name:
                return self.by_name[k][0], self.titles[k]
        return None

    def similar(self, name: str, limit: int = 8) -> list[str]:
        """Names that hold every word of ``name``, else names spelled much like it."""
        key = _norm(name)
        words = set(key.split())
        hits = [k for k in self.by_name if words and words <= set(k.split())]
        hits = sorted(hits, key=len) or difflib.get_close_matches(key, self.by_name, limit, 0.75)
        return [self.titles[k] for k in hits[:limit]]

    def find(self, text: str, limit: int = MAX_NAMED) -> tuple[list[str], str]:
        """Ids of the items named in ``text``, and the text without those names.

        The longest names win and each word is used once, so "Rhino Prime" is not also "Rhino".
        """
        words = _WORD.findall(text)
        low = [_norm(w) for w in words]
        taken = [False] * len(words)
        hits: list[tuple[int, str]] = []
        for size in range(min(self.longest, len(words)), 0, -1):
            for at in range(len(words) - size + 1):
                if any(taken[at : at + size]):
                    continue
                key = " ".join(low[at : at + size])
                hit = self.by_name.get(key) or self.by_name.get(key.removesuffix("s"))  # Orokin Cells
                if hit is None or (size == 1 and not self._meant(words[at], at, hit[1])):
                    continue
                taken[at : at + size] = [True] * size
                hits.append((at, hit[0]))
        rest = " ".join(w for w, t in zip(words, taken, strict=True) if not t)
        return list(dict.fromkeys(uid for _, uid in sorted(hits)))[:limit], rest

    @staticmethod
    def _meant(word: str, at: int, category: str) -> bool:
        if category in ("Mod", "Arcane", "Railjack Mod") or EVERYDAY.fullmatch(word):
            return word[:1].isupper() and at > 0
        return len(word) > 2


# -- sections ------------------------------------------------------------------------------------


def _n(v) -> str:
    return f"{v:,}" if isinstance(v, int | float) else "unknown"


def _ago(iso: str | None, now: datetime) -> str:
    try:
        hours = (now - datetime.fromisoformat(iso or "")).total_seconds() / 3600
    except (TypeError, ValueError):
        return "at an unknown time"
    if hours < 1.5:
        return f"{max(0, round(hours * 60))} minutes ago"
    return f"{round(hours)} hours ago" if hours < 48 else f"{round(hours / 24)} days ago"


def _span(minutes: float) -> str:
    h, m = divmod(max(0, int(minutes)), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def _left(minutes) -> str:
    return "time left unknown" if minutes is None else f"{_span(minutes)} left"


def _list(parts, limit: int) -> str:
    parts = [str(p) for p in parts if p]
    more = len(parts) - limit
    return ", ".join(parts[:limit]) + (f" and {more} more" if more > 0 else "")


def account_lines(d: dict, now: datetime) -> list[str]:
    m, inv = d["meta"], d["meta"].get("inventory")
    short = (m.get("next") or 0) - (m.get("estimate") or 0)
    reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    out = [
        f"Now: {now:%Y-%m-%d %H:%M} UTC. Daily limits reset in {_span((reset - now).total_seconds() / 60)}.",
        f"Mastery Rank {m.get('mr')}. About {_n(m.get('estimate'))} mastery points (estimate); "
        f"rank {(m.get('mr') or 0) + 1} needs {_n(m.get('next'))}"
        + (f", {_n(short)} more." if short > 0 else "."),
        "The Steel Path is open." if m.get("steel_path_unlocked") else "The Steel Path is not open yet.",
        f"Profile read {_ago(m.get('profile_checked') or m.get('snapshot'), now)}.",
    ]
    if inv:
        out.append(
            f"Inventory read {_ago(inv.get('loaded'), now)}: {_n(inv.get('credits'))} credits, "
            f"{_n(inv.get('platinum'))} platinum, {_n(inv.get('endo'))} endo, {_n(inv.get('ducats') or 0)} ducats."
        )
    else:
        out.append(
            "No inventory is loaded, so what the player owns (relics, parts, blueprints, resources) is unknown."
        )
    return out


def _piece(p: dict, ways: int = 1) -> str:
    """A part that is still missing, with the best ``ways`` to get it.

    Written out on purpose: a 12B model took "crack Lith A8, you have 3" for the relic's name and
    mixed up its count with the part's.
    """
    count = f" (need {p['need']}, have {p['have']})" if p.get("have") is not None and p["need"] > 1 else ""
    if p.get("crack"):
        way = "open " + " or ".join(
            (
                f"one of your {c['have']} {c['relic']} relics"
                if c["have"] > 1
                else f"your one {c['relic']} relic"
            )
            + f" ({c['rarity']}: {c['intact']}% from an intact relic, {c['radiant']}% from a radiant one)"
            for c in p["crack"][:ways]
        )
    elif p.get("farm_relic"):
        way = f"you own no relic for it; farm {p['farm_relic']['relic']} on {p['farm_relic']['where']}"
    elif p.get("relic_only"):
        way = "only in vaulted relics you do not own; trade for it"
    else:
        way = "; ".join((p.get("sources") or [])[: ways + 1]) or "source unknown"
    return f"{p['name']}{count}: {way}"


def _card(c: dict, ways: int = 1) -> str:
    if not c["missing"]:
        return f"{c['name']} ({c['category']}): every part is ready, build it in the Foundry."
    short = [p for p in c["pieces"] if p["short"] != 0]
    head = f"{c['name']} ({c['category']}), {c['missing']} of {c['total']} pieces missing"
    return f"{head}: " + " | ".join(_piece(p, ways) for p in short[:4])


def goal_lines(d: dict, goals: list[str], names: dict[str, str]) -> list[str]:
    cards = {c["id"]: c for c in (d.get("farm") or {}).get("finish") or []}
    items = {i["id"]: i for i in d.get("items") or []}
    out = []
    for g in goals:
        if g in cards:
            out.append(_card(cards[g]))
        elif g in items:
            out.append(f"{items[g]['name']}: {items[g].get('state') or items[g]['mastery']}")
        elif names.get(g):
            out.append(names[g])
    return out


def _source(s: dict) -> str:
    own = f", you have {s['owned']}" if s.get("owned") else ""
    vault = ", vaulted" if s.get("vaulted") else ""
    return f"{s.get('where')} ({str(s.get('detail') or '').replace(' · ', ': ')}{vault}{own})"


def named_lines(d: dict, uid: str, how: dict | None) -> list[str]:
    """Everything known about one item the question names."""
    relic = next((r for r in d.get("relics") or [] if r["id"] == uid), None)
    if relic:
        have = f"you have {relic['count']}" if relic.get("count") is not None else "count unknown"
        out = [
            f"{relic['name']} relic: {'vaulted, no longer drops' if relic['vaulted'] else 'still drops'}, {have}."
        ]
        return out + [
            f"  {x['part']}: {x['rarity']}, {x['intact']}% intact, {x['radiant']}% radiant"
            + (", still needed" if x["needed"] else "")
            for x in relic.get("drops") or []
        ]
    item = next((i for i in d.get("items") or [] if i["id"] == uid), None)
    card = next((c for c in (d.get("farm") or {}).get("finish") or [] if c["id"] == uid), None)
    res = next((r for r in d.get("resources") or [] if r["id"] == uid), None)
    mod = next((r for r in d.get("mods") or [] if r["id"] == uid), None)
    how = how if how and not how.get("error") else None
    name = (item or card or res or mod or how or {}).get("name")
    if not name:
        return []
    out = []
    if item:
        mr = d["meta"].get("mr") or 0
        req = f", needs Mastery Rank {item['mr']} and you are {mr}" if (item.get("mr") or 0) > mr else ""
        rank = f", rank {item['rank']}" if item.get("rank") is not None else ""
        # "Vaulted: trade only" would contradict a card that says which owned relic to crack
        access = "" if card else f" Access: {item['access']}."
        out.append(f"{name} ({item['category']}): {item.get('state') or item['mastery']}{rank}{req}.{access}")
    elif res:
        out.append(
            f"{name}: you have {_n(res['have'])}, your blueprints need {_n(res['need'])}, short {_n(res['short'])}."
        )
    elif mod:
        out.append(
            f"{name} ({mod['category']}): you have {mod['owned']}, best rank {mod['best_rank']} of {mod['max_rank']}."
        )
    else:
        out.append(f"{name}:")
    # a card that says how to get every missing piece needs no general note, which would contradict it:
    # "every relic is vaulted, trade for it" made a model skip the relics the player holds
    told = card and all(
        p.get("crack") or p.get("farm_relic") or p.get("relic_only") or p.get("sources")
        for p in card["pieces"]
        if p["short"] != 0
    )
    if how and not told:
        out += [f"  Note: {n}" for n in how.get("notes") or []]
    if card:  # only what is still missing; relics for parts the player has would mislead
        out.insert(1, "  " + _card(card, ways=3))
    elif how:
        if how.get("sources"):
            out.append("  Sources: " + "; ".join(_source(s) for s in how["sources"][:6]))
        raw = [p for p in how.get("parts") or [] if not item and not p.get("component")]
        if raw:  # where the Ferrite for a Prime part drops: a model led its answer with that
            out.append("  Made from: " + _list([f"{p['name']} x{p.get('count') or 1}" for p in raw], 8) + ".")
        for p in how.get("parts") or []:
            if p.get("sources") and p not in raw:
                out.append(
                    f"  Part {p['name']} x{p.get('count') or 1}: "
                    + "; ".join(_source(s) for s in p["sources"][:3])
                )
    return out


def win_lines(d: dict) -> list[str]:
    when = {"now": "a menu away", "short": "a mission or two", "longer": "takes a while"}
    out = []
    for w in (d.get("wins") or {}).get("wins") or []:
        if w.get("done"):
            continue
        items = [i["name"] + (f" ({i['note']})" if i.get("note") else "") for i in w.get("items") or []]
        gain = f", {_n(w['mastery'])} mastery points" if w.get("mastery") else ""
        line = f"{w['title']} [{when.get(w['effort'], w['effort'])}{gain}]"
        out.append(f"{line}: {_list(items, 6)}" if items else line)
    return out


def mission_lines(d: dict) -> list[str]:
    return [
        f"{m['place']}, {m['mission']}{', level ' + m['level'] if m['level'] else ''}, rotation {m['best_rotation']}: "
        f"{_list([g.replace(' · ', ' ') for g in m['gives']], 5)}. Drops {m['needed_count']} things you need."
        for m in (d.get("farm") or {}).get("missions") or []
        if not m["place"].startswith("Operation:")  # the drop tables keep past events
    ]


def finish_lines(d: dict) -> list[str]:
    cards = [c for c in (d.get("farm") or {}).get("finish") or [] if c["doable"] is not False]
    return [_card(c) for c in sorted(cards, key=lambda c: c["missing"])]


def crack_lines(d: dict) -> list[str]:
    return [
        f"{r['name']}, you have {r['count']}{' (vaulted)' if r['vaulted'] else ''}: "
        + _list([f"{x['part']} ({x['rarity']})" for x in r["drops"] if x["needed"]], 4)
        for r in (d.get("farm") or {}).get("crack") or []
        if r["needed"]
    ]


def live_lines(live: dict | None) -> list[str]:
    if not live or live.get("error"):
        return []
    out = []
    baro = live.get("baro")
    if baro and baro["here"]:
        wanted = [f"{s['name']} ({s['ducats']} ducats)" for s in baro["stock"] if s["for_mastery"]]
        out.append(
            f"Baro Ki'Teer is at {baro['where']} for {_n(baro['hours_left'])} more hours. "
            + (
                f"New for your mastery: {_list(wanted, 8)}."
                if wanted
                else "Nothing there is new for mastery."
            )
        )
    elif baro and baro.get("hours_until") is not None:
        out.append(f"Baro Ki'Teer arrives at {baro['where']} in {_n(baro['hours_until'])} hours.")
    useful = [f for f in live.get("fissures") or [] if f["useful_relics"]]
    for f in useful[:14]:
        have = f", you have {f['best_relic_count']}" if f.get("best_relic_count") else ""
        out.append(
            f"{f['tier']} fissure{' (Steel Path)' if f['steel_path'] else ''}: {f['mission']} on {f['where']}, "
            f"{_left(f['minutes_left'])}. Bring {f['best_relic']} ({f['best_relic_needed']} needed parts{have})."
        )
    for i in live.get("invasions") or []:
        if i["worth_it"]:
            gives = [
                f"{r['count']} {r['name']} (fight for {r['faction']})" for r in i["rewards"] if r["flag"]
            ]
            out.append(f"Invasion on {i['where']}: {_list(gives, 2)}.")
    return out


def level_lines(d: dict) -> list[str]:
    items = d.get("items") or []
    total, done = Counter(), Counter()
    for i in items:
        total[i["category"]] += 1
        done[i["category"]] += i["mastery"] == "Mastered"
    out = ["Mastered so far: " + ", ".join(f"{c} {done[c]} of {n}" for c, n in total.most_common()) + "."]
    own = [i for i in items if i["mastery"] == "Leveling" and i.get("owned") is not False]
    own.sort(key=lambda i: -(i.get("rank") or 0))
    return out + [f"{i['name']} ({i['category']}) is at rank {i['rank']}, not mastered yet." for i in own]


def tau_lines(d: dict) -> list[str]:
    goals = (d.get("tau") or {}).get("goals") or {}
    out = [
        f"{s['name']}: rank {s['rank']} ({s['title']}), {_n(s['left'])} of {_n(s['cap'])} standing left to earn today."
        for s in goals.get("status") or []
    ]
    tonight = next((g for g in goals.get("goals") or [] if g.get("id") == "tonight"), {})
    for n, s in enumerate(tonight.get("steps") or [], 1):
        items = s.get("items") or []
        out.append(f"Tau step {n}: {s['do']}. {s.get('detail') or ''}".strip())
        out += [f"  {i if isinstance(i, str) else i.get('name', '')}" for i in items[:3]]
    return out


def standing_lines(d: dict) -> list[str]:
    left = d["meta"].get("standing_left")
    if not left:
        return []
    return ["Standing left to earn today: " + ", ".join(f"{k} {_n(v)}" for k, v in left.items()) + "."]


def resource_lines(d: dict) -> list[str]:
    rows = [r for r in d.get("resources") or [] if r.get("short")]
    return [
        f"{r['name']}: short {_n(r['short'])} (have {_n(r['have'])}, need {_n(r['need'])}) for {_list(r['used_by'], 3)}."
        + (f" Farm: {r['farm']}." if r.get("farm") else "")
        for r in rows
    ]


def foundry_lines(d: dict) -> list[str]:
    rows = d.get("foundry") or []
    out = [f"{r['name']} is finished: claim it." for r in rows if r["ready"]]
    return out + [f"{r['name']} is done in {_n(r['hours_left'])} hours." for r in rows if not r["ready"]]


def sell_lines(d: dict) -> list[str]:
    rows = sorted((r for r in d.get("sell") or [] if r["spare"]), key=lambda r: -r["ducats_total"])
    if not rows:
        return []
    out = [f"All spare Prime parts together: {_n(sum(r['ducats_total'] for r in rows))} ducats."]
    return out + [f"{r['name']}: {r['spare']} spare, {_n(r['ducats_total'])} ducats." for r in rows]


# (title, words in a question that make it the first thing to tell, lines when it is asked
# about, lines when it only fills the room that is left)
SECTIONS: tuple[tuple[str, str, int, int], ...] = (
    ("Your goals", r"goal|next|tonight|today|first|plan", 12, 8),
    ("Easy wins", r"easy|quick|next|tonight|today|first|bored|short on time|minutes|mastery|\bmr\b", 14, 8),
    ("Closest to finished", r"finish|close|build|craft|part|piece|missing|prime|next|tonight", 14, 6),
    ("Live now", r"live|right now|fissure|baro|void trader|invasion|event|tonight|today|current", 18, 6),
    ("Missions that drop the most you need", r"farm|mission|run|drop|where|node|tonight|next", 10, 5),
    ("Relics to crack", r"relic|crack|fissure|void|radian|lith|meso|neo\b|axi", 14, 4),
    ("Leveling", r"level|master|\bmr\b|rank up|affinity|forma\b|xp\b", 24, 5),
    ("Tau", r"\btau\b|fornax|glaive|perita|garvon|portau|specimen|tonight", 24, 4),
    ("Daily standing", r"standing|syndicate|daily|reputation|\brep\b", 2, 1),
    ("Resources you are short of", r"resource|material|short of|need more|farm|kuva|orokin", 16, 4),
    ("Foundry", r"foundry|claim|building|build|craft|ready", 14, 3),
    ("Spare Prime parts to sell", r"sell|ducat|baro|platinum|\bplat\b|trade|spare|earn|money", 16, 2),
)


def section_makers(
    data: dict, live: dict | None, goals: list[str], goal_names: dict[str, str]
) -> dict[str, Callable[[], list[str]]]:
    """Title of a section -> what writes its lines."""
    return {
        "Your goals": lambda: goal_lines(data, goals, goal_names),
        "Easy wins": lambda: win_lines(data),
        "Closest to finished": lambda: finish_lines(data),
        "Live now": lambda: live_lines(live),
        "Missions that drop the most you need": lambda: mission_lines(data),
        "Relics to crack": lambda: crack_lines(data),
        "Leveling": lambda: level_lines(data),
        "Tau": lambda: tau_lines(data),
        "Daily standing": lambda: standing_lines(data),
        "Resources you are short of": lambda: resource_lines(data),
        "Foundry": lambda: foundry_lines(data),
        "Spare Prime parts to sell": lambda: sell_lines(data),
    }


def build_facts(
    data: dict,
    question: str,
    *,
    budget: int,
    live: dict | None = None,
    goals: list[str] = (),
    goal_names: dict[str, str] | None = None,
    named: list[tuple[str, dict | None]] = (),
    now: datetime | None = None,
) -> Facts:
    """The facts for one question in at most ``budget`` tokens (estimated).

    ``named`` is the items the question names, each with how to get it; ``question`` is then the
    rest of its words (NameIndex.find), so an item called "... Prime" doesn't ask for all parts.
    """
    now = now or datetime.now(UTC)
    make = section_makers(data, live, list(goals), goal_names or {})
    room = budget * CHARS_PER_TOKEN
    out: list[str] = []
    facts = Facts("")

    def add(title: str, lines: list[str], limit: int) -> None:
        nonlocal room
        if not lines:
            return
        took: list[str] = []
        size = len(title) + 5
        for line in lines[:limit]:
            line = f"  - {line.strip()}" if line.startswith("  ") else f"- {line}"
            more = f"- ({len(lines)} more in the app)" if len(took) + 1 < len(lines) else ""
            if size + len(line) + 1 + len(more) + 1 > room:
                break
            took.append(line)
            size += len(line) + 1
        if not took:
            facts.left_out.append(title)
            return
        if len(took) < len(lines):
            took.append(f"- ({len(lines) - len(took)} more in the app)")
            size += len(took[-1]) + 1
        out.extend([f"## {title}", *took, ""])
        facts.used.append(title)
        room -= size

    add("Your account", account_lines(data, now), 20)
    for uid, how in named:
        lines = named_lines(data, uid, how)
        if lines:
            add(re.split(r"[:(]", lines[0])[0].strip(), lines, 16)
    asked = [s for s in SECTIONS if re.search(s[1], question, re.IGNORECASE)]
    for title, _, full, brief in asked:
        # a broad question ("what next?") asks for many sections: shorter ones, so all fit
        add(title, make[title](), full if len(asked) <= 2 else (full + brief) // 2)
    if not named:  # a question about one item is answered by that item; the rest would distract
        for title, _, _full, brief in SECTIONS:
            if title not in {a[0] for a in asked}:
                add(title, make[title](), brief)
    facts.text = "\n".join(out).strip()
    return facts
