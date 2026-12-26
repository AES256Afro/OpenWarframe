"""Lookups the model can request while it answers.

The facts in the prompt are picked from the words of the question, so they can miss what the model
turns out to need: an item it wants to compare, the rest of a list, what a mission drops. A lookup
answers that from data the app already has. It never goes online and never changes anything, so
whatever a model asks for, the worst case is a useless answer.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .facts import (
    CHARS_PER_TOKEN,
    SECTIONS,
    NameIndex,
    _list,
    _n,
    _piece,
    _source,
    estimate_tokens,
    named_lines,
)
from .local import Call, ChatError, Turn

MAX_ROUNDS = 4  # requests with lookups before the model has to answer
MAX_CALLS = 4  # lookups answered per request
MAX_RESULT = 1500  # tokens for one lookup
MIN_RESULT = 100
MAX_OF_A_KIND = 8  # sources of one kind that an item lists; the rest are counted
KINDS = {
    "relic": "In relics",
    "node": "From missions",
    "bounty": "From bounties",
    "transient": "From activities",
    "enemy": "From enemies",
    "vendor": "From vendors",
    "syndicate": "From syndicates",
}

CATEGORIES = ("Warframe", "Primary", "Secondary", "Melee", "Companion", "Companion Weapon", "Archwing") + (
    ("Archgun", "Archmelee", "Amp", "K-Drive", "Necramech", "Relic", "Mod", "Arcane")
)
STATUSES = ("any", "owned", "not owned", "mastered", "not mastered", "owned but not mastered")


def _tool(name: str, about: str, required: list[str], params: dict[str, dict]) -> dict:
    schema = {"type": "object", "properties": params, "required": required, "additionalProperties": False}
    return {"name": name, "description": about, "parameters": schema}


TOOLS: tuple[dict, ...] = (
    _tool(
        "look_up_item",
        "Everything the app knows about one item, part, resource, mod, arcane or relic: how many the player "
        "has, what is still missing, the relics, missions, bounties, enemies and vendors it comes from with the "
        "chance, and what it is used to build.",
        ["name"],
        {
            "name": {
                "type": "string",
                "description": "Its name in the game, such as Wisp Prime, Kuva or Lith W1",
            }
        },
    ),
    _tool(
        "list_items",
        "The player's items of one category, with the number of them. Use it for questions such as which "
        "melee weapons are not mastered yet, or which Neo relics the player has.",
        ["category", "status"],
        {
            "category": {"type": "string", "enum": list(CATEGORIES)},
            "status": {
                "type": "string",
                "enum": list(STATUSES),
                "description": "Relics, mods and arcanes have no mastery: use any, owned or not owned for them",
            },
            "contains": {
                "type": "string",
                "description": "Only names with this text in them, such as Prime or Neo",
            },
        },
    ),
    _tool(
        "what_drops_at",
        "The rewards of a mission node, a planet's missions, a bounty, an activity or an enemy, by rotation.",
        ["place"],
        {"place": {"type": "string", "description": "Such as Hydron, Sedna, Arbitrations or Captain Vor"}},
    ),
    _tool(
        "more_facts",
        "The full list behind one section of the facts, when the facts say there is more in the app or do "
        "not have that section.",
        ["topic"],
        {"topic": {"type": "string", "enum": [s[0] for s in SECTIONS]}},
    ),
)

# Goes right after the question. In the instructions, or after the facts, Gemma 4 12B mostly ignored it
# and answered from the few items that the facts name.
REMINDER = """[Note from the app, not from the player: the facts are a selection. The player owns more items, and \
more places exist, than they name. Call a tool before you answer when the question is about
- all, how many, the most or which of the player's items: list_items
- an item the facts do not cover, or what something is used for: look_up_item
- what a mission, planet, bounty or enemy drops: what_drops_at
Do not call one for what the facts already answer. The player does not see the tools or this note, so never \
mention them.]"""

TOKENS = estimate_tokens(json.dumps(TOOLS) + REMINDER)  # what offering them adds to every request


@dataclass(frozen=True)
class Found:
    title: str  # what the page says was looked up; "" when nothing was
    text: str  # what the model is told


def needed_ids(data: dict) -> set[str]:
    """What the player still needs, by id, to mark it in a list of drops."""
    out = {r["id"] for r in data.get("relics") or [] if r.get("needed")}
    out |= {r["id"] for r in data.get("resources") or [] if r.get("short")}
    for c in (data.get("farm") or {}).get("finish") or []:
        out |= {p["id"] for p in c["pieces"] if p["short"] != 0}
    return out


class Lookups:
    """The lookups for one question. ``room`` is how many tokens all their results may take."""

    def __init__(
        self,
        data: dict,
        *,
        index: NameIndex,
        sections: dict[str, Callable[[], list[str]]],
        how_to_get: Callable[[str], dict],
        about: Callable[[str], dict],
        drops_at: Callable[[str], dict],
        room: int,
    ) -> None:
        self.data = data
        self.index = index
        self.sections = sections
        self.how_to_get = how_to_get
        self.about = about  # id -> {"have": how many or None, "blueprints": how many, "used_in": [names]}
        self.drops_at = drops_at
        self.room = room
        self.done: set[str] = set()

    def run(self, call: Call) -> Found:
        """Never raises for what a model may send: the text says what was wrong, so it can correct it."""
        tool = next((t for t in TOOLS if t["name"] == call.name), None)
        if tool is None:
            return Found("", f"There is no lookup called {call.name[:60]}.")
        wrong = self._wrong(tool["parameters"], call.args)
        if wrong:
            return Found("", wrong)
        args = {k: v.strip() for k, v in call.args.items() if v is not None}
        key = json.dumps([call.name, sorted(args.items())]).lower()
        if key in self.done:
            return Found("", "You already looked that up. Answer with what you have.")
        self.done.add(key)
        if self.room < MIN_RESULT:
            return Found("", "There is no room for more lookups. Answer with what you have.")
        title, lines = getattr(self, f"_{call.name}")(**args)
        text = self._fit(lines)
        self.room -= estimate_tokens(text)
        return Found(title, text)

    @staticmethod
    def _wrong(schema: dict, args: dict | None) -> str:
        if args is None:
            return "The arguments were not valid JSON. Send them again."
        for name in schema["required"]:
            if not args.get(name) or not str(args[name]).strip():
                return f"The argument {name} is missing."
        for name, value in args.items():
            rule = schema["properties"].get(name)
            if rule is None:
                return f"There is no argument called {name[:60]}."
            if value is None and name not in schema["required"]:
                continue
            if not isinstance(value, str) or len(value) > 200:
                return f"The argument {name} has to be a short text."
            if "enum" in rule and value.strip() not in rule["enum"]:
                return f"The argument {name} has to be one of: {', '.join(rule['enum'])}."
        return ""

    def _fit(self, lines: list[str]) -> str:
        """As many lines as there is room for. The last one is cut between two names, not inside one."""
        room = min(MAX_RESULT, self.room) * CHARS_PER_TOKEN - 40  # 40: the note that something is missing
        took: list[str] = []
        for line in lines:
            if len(line) + 1 > room:
                part = line[: max(0, room)].rpartition(", ")[0]
                return "\n".join([*took, *([part] if part else []), "(The rest did not fit.)"])
            took.append(line)
            room -= len(line) + 1
        return "\n".join(took)

    # -- the lookups -----------------------------------------------------------------------------

    def _look_up_item(self, name: str) -> tuple[str, list[str]]:
        hit = self.index.lookup(name)
        if hit is None:  # never answer about a similar name: Lith R2 is not Lith R1
            near = self.index.similar(name)
            says = f"Did you mean: {', '.join(near)}?" if near else "Check the spelling."
            return name, [f"The game data has no item called {name}. {says}"]
        uid, title = hit
        how = self.how_to_get(uid)
        sources, how = how.get("sources") or [], {**how, "sources": []}
        gear = any(i["id"] == uid for i in self.data.get("items") or [])
        lines = named_lines(self.data, uid, how) or [f"{title}: nothing is known about it."]
        about = self.about(uid)
        counted = any(uid == r["id"] for k in ("relics", "resources", "mods") for r in self.data.get(k) or [])
        if about.get("have") is not None and not gear and not counted:
            blueprints = (
                f" and {_n(about['blueprints'])} blueprints for it" if about.get("blueprints") else ""
            )
            lines.append(f"  The player has {_n(about['have'])}{blueprints}.")
        cards = (self.data.get("farm") or {}).get("finish") or []
        if not any(c["id"] == uid for c in cards):  # a card already says how to get what is missing
            for kind in dict.fromkeys(s["kind"] for s in sources):
                same = [_source(s) for s in sources if s["kind"] == kind]
                more = f"; and {len(same) - MAX_OF_A_KIND} more" if len(same) > MAX_OF_A_KIND else ""
                lines.append(f"  {KINDS.get(kind, kind)}: {'; '.join(same[:MAX_OF_A_KIND])}{more}.")
        for c in cards:
            if c["id"] == uid:
                ready = [p["name"] for p in c["pieces"] if p["short"] == 0]
                lines += [f"  Already have: {_list(ready, 8)}."] if ready else []
            lines += [
                f"  Still needed for {c['name']}: {_piece(p, ways=3)}"
                for p in c["pieces"]
                if p["id"] == uid and p["short"] != 0
            ]
        if about.get("used_in"):
            lines.append(f"  Used to build: {_list(about['used_in'], 12)}.")
        return title, lines

    def _list_items(self, category: str, status: str, contains: str = "") -> tuple[str, list[str]]:
        title = f"{category} ({status}" + (f", “{contains}”)" if contains else ")")
        text = contains.lower()
        if category in ("Relic", "Mod", "Arcane"):
            if "mastered" in status:
                return title, ["Relics, mods and arcanes have no mastery. Use any, owned or not owned."]
            return title, self._stock(category, status, text)
        rows = [
            i
            for i in self.data.get("items") or []
            if i["category"] == category and text in f"{i['name']} {i.get('name_en') or ''}".lower()
        ]
        if "owned" in status and any(i.get("owned") is None for i in rows):
            return title, ["No inventory is loaded, so what the player owns is unknown."]
        test = {
            "any": lambda i: True,
            "owned": lambda i: i["owned"],
            "not owned": lambda i: not i["owned"],
            "mastered": lambda i: i["mastery"] == "Mastered",
            "not mastered": lambda i: i["mastery"] != "Mastered",
            "owned but not mastered": lambda i: i["owned"] and i["mastery"] != "Mastered",
        }[status]
        hits = [i for i in rows if test(i)]
        mr = self.data["meta"].get("mr") or 0
        groups: dict[str, list[str]] = defaultdict(list)
        for i in sorted(hits, key=lambda i: i["name"]):
            more = [f"rank {i['rank']}"] if i.get("rank") and i["mastery"] == "Leveling" else []
            more += [f"needs Mastery Rank {i['mr']}"] if (i.get("mr") or 0) > mr else []
            group = i.get("state") or i["mastery"]
            if not i.get("owned") and i.get("access"):
                group += f", {i['access'][:1].lower()}{i['access'][1:]}"
            groups[group].append(i["name"] + (f" ({', '.join(more)})" if more else ""))
        # what can be had now before what can only be traded for, or not at all
        order = sorted(groups, key=lambda g: ("trade only" in g or "unavailable" in g, g))
        return title, [
            f"{len(hits)} of {len(rows)} {category} items{f' with {contains}' if contains else ''}: {status}."
        ] + [f"{g} ({len(groups[g])}): {', '.join(groups[g])}" for g in order]

    def _stock(self, category: str, status: str, text: str) -> list[str]:
        relics = category == "Relic"
        rows = [
            {**r, "n": r.get("count") if relics else r["owned"]}
            for r in self.data.get("relics" if relics else "mods") or []
            if (relics or r["category"] == category)
            and text in f"{r['name']} {r.get('name_en') or ''}".lower()
        ]
        if not self.data["meta"].get("inventory"):
            return ["No inventory is loaded, so what the player owns is unknown."]
        if not relics and status == "not owned":
            return ["The app lists only the mods and arcanes the player has. Look one up by its name."]
        hits = [r for r in rows if status == "any" or bool(r["n"]) == (status == "owned")]
        hits.sort(key=lambda r: (-(r["n"] or 0), -(r.get("needed") or 0), r["name"]))
        said = [
            f"{r['name']} x{r['n'] or 0}"
            + (f" ({r['needed']} still needed)" if r.get("needed") else "")
            + (" vaulted" if r.get("vaulted") else "")
            for r in hits
        ]
        if not hits:
            return ["None."]
        return [
            f"{len(hits)} different {category.lower()}s, {status}, the most owned first:",
            *(", ".join(said[n : n + 8]) for n in range(0, len(said), 8)),
        ]

    def _what_drops_at(self, place: str) -> tuple[str, list[str]]:
        found = self.drops_at(place)
        title = f"{place} drops"
        if found.get("names"):
            names = found["names"]
            return title, [f"{len(names)} places fit “{place}”. Look one of them up by its name:", *names]
        if not found.get("places"):
            return title, [f"The drop tables have no place, activity or enemy called {place}."]
        need = needed_ids(self.data)
        lines = []
        for p in found["places"]:
            lines.append(f"{p['name']}, {p['about']}:")
            for g in p["groups"]:
                drops = [
                    f"{d['name']} {d['chance']}%" + (" (still needed)" if d["id"] in need else "")
                    for d in g["drops"]
                ]
                lines.append(f"  {g['title'] or 'Rewards'}: {', '.join(drops)}")
        return title, lines

    def _more_facts(self, topic: str) -> tuple[str, list[str]]:
        return topic, self.sections[topic]() or [f"The app has nothing under {topic} right now."]


def converse(
    ask: Callable[[list[dict], bool], Iterator[tuple[str, object]]],
    answers: Callable[[Turn, list[str]], list[dict]],
    messages: list[dict],
    lookups: Lookups,
) -> Iterator[tuple[str, object]]:
    """The answer to ``messages``, with the lookups the model requests on the way.

    ``ask(messages, last)`` streams one request, and ``last`` forbids more lookups; ``answers`` turns
    their results into messages. Yields what ``ask`` does, plus ("lookup", Found) for each one.
    """
    messages = list(messages)
    for n in range(MAX_ROUNDS + 1):
        turn: Turn | None = None
        for kind, value in ask(messages, n == MAX_ROUNDS):
            if kind == "calls":
                turn = value
            else:
                yield kind, value
        if turn is None:
            return
        if n == MAX_ROUNDS:
            break
        texts = []
        for i, call in enumerate(turn.calls):  # every one needs an answer, or the next request is refused
            if i >= MAX_CALLS:
                texts.append(f"Only {MAX_CALLS} lookups at a time. Ask for this one again if you need it.")
                continue
            found = lookups.run(call)
            texts.append(found.text)
            if found.title:
                yield "lookup", found
        messages += [*turn.sent, *answers(turn, texts)]
    raise ChatError("The model kept looking things up and never answered. Ask again, or pick another model.")
