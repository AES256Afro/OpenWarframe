"""Lookups a model requests while it answers: what each one says, their limits, and the way every
server and provider passes them on.

The servers are small fakes on free local ports. No network, no real model.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import threading
from functools import partial
from pathlib import Path

import pytest

from openwarframe.app import ask as app_ask
from openwarframe.app.server import page_source
from openwarframe.ask import ChatError, LocalModel, NameIndex, cloud, find_servers, local, lookups
from openwarframe.ask.facts import SECTIONS, build_facts, estimate_tokens
from openwarframe.ask.lookups import TOOLS, Found, Lookups, converse
from openwarframe.codex import Codex
from openwarframe.codex.drops import MAX_PLACES, what_drops_at
from openwarframe.codex.howto import how_to_get
from test_app import server  # noqa: F401
from test_ask import CHAT, Fake, _ask, _lm, _sse, app, data, fakes  # noqa: F401
from test_ask_cloud import (  # noqa: F401
    KEYS,
    MESSAGES,
    RESPONSES,
    _answered,
    _claude,
    _save,
    _say,
    _start,
    _stop,
    providers,
)
from test_ask_cloud import _model as _cloud_model
from test_codex_build import RHINO, codex_path  # noqa: F401

VOR = {"place": "Captain Vor"}


def _call(name: str, args: dict | None, id: str = "c1") -> local.Call:
    return local.Call(id, name, args)


@pytest.fixture
def looks(app, data):  # noqa: F811
    """The lookups the app would offer for a question, over the test account."""
    ask = app_ask.Ask(app[1])
    big = LocalModel("lmstudio", "LM Studio", "", "m", "M", 32768, tools=True)
    return lambda: ask._messages(big, data, "hi", [])[3]


# -- what each lookup says ---------------------------------------------------------------------


def _item(name: str, category: str = "Melee", owned: bool | None = True, mastery="Mastered", **more) -> dict:
    has = "Owned" if owned else "Not owned"
    row = {"id": f"/{name}", "name": name, "category": category, "owned": owned, "mastery": mastery}
    return {**row, "rank": 0, "mr": 0, "access": "", "state": f"{has}, {mastery.lower()}", **more}


ACCOUNT = {
    "meta": {"mr": 10, "inventory": {"credits": 1}},
    "items": [
        _item("Skana"),
        _item("Skana Prime", mastery="Leveling", rank=12, mr=11),
        _item("Dakra Prime", owned=False, mastery="Never leveled", access="Vaulted: trade only"),
        _item("Fang", owned=False, mastery="Never leveled", access="Available"),
        _item("Lex", category="Secondary"),
    ],
    "relics": [
        {"id": "/n1", "name": "Neo A1", "tier": "Neo", "vaulted": True, "count": 2, "needed": 1, "drops": []},
        {"id": "/n2", "name": "Neo B2", "tier": "Neo", "vaulted": False, "count": 9, "needed": 0, "drops": []},
        {"id": "/n3", "name": "Neo C3", "tier": "Neo", "vaulted": True, "count": 0, "needed": 1, "drops": []},
        {"id": "/l1", "name": "Lith A1", "tier": "Lith", "vaulted": True, "count": 4, "needed": 0, "drops": []},
    ],
    "mods": [
        {"id": "/m1", "name": "Primed Flow", "category": "Mod", "owned": 1, "best_rank": 10, "max_rank": 10},
        {"id": "/m2", "name": "Arcane Energize", "category": "Arcane", "owned": 3, "best_rank": 0, "max_rank": 5},
    ],
    "resources": [
        {"id": "/kuva", "name": "Kuva", "have": 100, "need": 500, "short": 400},
        {"id": "/ferrite", "name": "Ferrite", "have": 900, "need": 100, "short": 0},
    ],
    "farm": {
        "finish": [
            {
                "id": "/fang",
                "name": "Fang",
                "category": "Melee",
                "missing": 1,
                "total": 2,
                "doable": True,
                "pieces": [
                    {"id": "/blade", "name": "Fang Blade", "need": 2, "have": 1, "short": 1, "sources": []},
                    {"id": "/hilt", "name": "Fang Handle", "need": 1, "have": 1, "short": 0, "sources": []},
                ],
            }
        ]
    },
}  # fmt: skip


def _looks(account: dict = ACCOUNT, room: int = 6000, **more) -> Lookups:
    rows = [
        ("/blade", "Fang Blade", "Resource"),
        ("/kuva", "Kuva", "Resource"),
        ("/m1", "Primed Flow", "Mod"),
    ]
    given = {
        "index": NameIndex(rows, account["items"], account["relics"]),
        "sections": {s[0]: list for s in SECTIONS},
        "how_to_get": lambda uid: {"name": "x", "sources": [], "parts": []},
        "about": lambda uid: {"have": None, "used_in": []},
        "drops_at": lambda place: {},
        "room": room,
        **more,
    }
    return Lookups(account, **given)


@pytest.mark.parametrize(
    ("category", "status", "contains", "names"),
    [
        ("Melee", "any", "", ["Skana Prime", "Skana", "Fang", "Dakra Prime"]),
        ("Melee", "owned", "", ["Skana", "Skana Prime"]),
        ("Melee", "not owned", "", ["Fang", "Dakra Prime"]),
        ("Melee", "mastered", "", ["Skana"]),
        ("Melee", "not mastered", "prime", ["Skana Prime", "Dakra Prime"]),
        ("Melee", "owned but not mastered", None, ["Skana Prime"]),
        ("Relic", "owned", "Neo", ["Neo B2", "Neo A1"]),
        ("Relic", "not owned", "", ["Neo C3"]),
        ("Mod", "owned", "", ["Primed Flow"]),
        ("Arcane", "any", "", ["Arcane Energize"]),
    ],
)
def test_a_list_holds_what_was_asked_for(category, status, contains, names):
    args = {"category": category, "status": status, "contains": contains}
    text = _looks().run(_call("list_items", args)).text
    every = [i["name"] for k in ("items", "relics", "mods") for i in ACCOUNT[k]]
    listed = [n for n in every if re.search(rf"(?:: |, |^){n}(?: \(| x|,|$)", text, re.MULTILINE)]
    assert sorted(listed) == sorted(names)
    assert text.startswith(str(len(names)))


def test_a_list_says_what_stands_in_the_way():
    text = _looks().run(_call("list_items", {"category": "Melee", "status": "not mastered"})).text
    assert "3 of 4 Melee items" in text
    assert "Skana Prime (rank 12, needs Mastery Rank 11)" in text
    assert text.index("Fang") < text.index("Dakra Prime")  # what can be had now comes first
    assert "vaulted: trade only (1): Dakra Prime" in text


def test_relics_come_with_the_most_owned_first():
    text = _looks().run(_call("list_items", {"category": "Relic", "status": "any"})).text
    assert re.findall(r"(\w+ \w\d) x(\d)", text) == [
        ("Neo B2", "9"), ("Lith A1", "4"), ("Neo A1", "2"), ("Neo C3", "0")
    ]  # fmt: skip


def test_a_list_does_not_guess_what_it_cannot_know():
    blind = {**ACCOUNT, "meta": {"mr": 10, "inventory": None}, "items": [_item("Skana", owned=None)]}
    for args in ({"category": "Melee", "status": "owned"}, {"category": "Relic", "status": "any"}):
        assert "No inventory is loaded" in _looks(blind).run(_call("list_items", args)).text
    said = _looks().run(_call("list_items", {"category": "Mod", "status": "not owned"})).text
    assert "only the mods and arcanes the player has" in said
    assert "no mastery" in _looks().run(_call("list_items", {"category": "Relic", "status": "mastered"})).text
    assert _looks().run(_call("list_items", {"category": "Amp", "status": "any"})).text.startswith("0 of 0")


def test_an_item_lists_what_is_there_and_what_is_missing():
    about = {"have": 1, "blueprints": 2, "used_in": ["Fang", *(f"Item {n}" for n in range(14))]}
    looks = _looks(about=lambda uid: about)
    found = looks.run(_call("look_up_item", {"name": "fang blade"}))
    assert found.title == "Fang Blade"
    assert "The player has 1 and 2 blueprints for it." in found.text
    assert "Still needed for Fang: Fang Blade (need 2, have 1)" in found.text
    assert "Used to build: Fang, Item 0" in found.text and "and 3 more" in found.text
    kuva = looks.run(_call("look_up_item", {"name": "Kuva"})).text
    assert "you have 100, your blueprints need 500, short 400" in kuva and "The player has" not in kuva


def test_what_an_item_is_made_from_is_only_named(looks, data):  # noqa: F811
    part = {
        "name": "Ferrite",
        "count": 900,
        "component": False,
        "sources": [{"where": "Mars", "detail": "5%"}],
    }
    how = {"name": "Rhino Prime Chassis", "sources": [], "parts": [part]}
    facts = build_facts(data, "how do I get", budget=2000, named=[("/part", how)]).text
    assert "Made from: Ferrite x900." in facts and "Mars" not in facts
    text = looks().run(_call("look_up_item", {"name": "Rhino Prime Chassis"})).text
    assert "Lith R2" in text and "Level 5 - 15 Cetus Bounty" in text
    assert "Made from: Orokin Cell x1." in text and "Used to build: Rhino Prime." in text


def test_an_item_lists_every_kind_of_source_and_counts_the_rest(looks):
    text = looks().run(_call("look_up_item", {"name": "Orokin Cell"})).text
    assert "From missions: Apollodorus (Mercury)" in text and "From enemies: Tusk Thumper" in text
    assert "Sources:" not in text
    many = [{"kind": "node", "where": f"Node {n}", "detail": "5%"} for n in range(11)]
    how = {"name": "x", "sources": many, "parts": []}
    text = _looks(how_to_get=lambda uid: how).run(_call("look_up_item", {"name": "Kuva"})).text
    assert "Node 7 (5%); and 3 more." in text and "Node 8" not in text


def test_a_similar_name_is_offered_not_answered_for():
    looks = _looks()
    for asked, near in (("Neo B3", "Neo B2"), ("Skana Pime", "Skana Prime"), ("Energize", "Arcane Energize")):
        account = {**ACCOUNT, "items": [*ACCOUNT["items"], _item("Arcane Energize", "Arcane")]}
        text = _looks(account).run(_call("look_up_item", {"name": asked})).text
        assert f"no item called {asked}" in text and near in text and "x9" not in text
    assert "Check the spelling" in looks.run(_call("look_up_item", {"name": "zzzz"})).text


@pytest.mark.parametrize(
    ("place", "says"),
    [
        (
            "Apollodorus",
            ["Apollodorus (Mercury), Survival", "Rotation A: Orokin Cell 2.0%", "Mystery Box 1.0%"],
        ),
        ("apollodorus, mercury", ["Apollodorus (Mercury)"]),
        ("Mercury", ["Apollodorus (Mercury)"]),
        ("Cetus bounty", ["Level 5 - 15 Cetus Bounty (Cetus)", "Rotation A Stage 1: Rhino Prime Chassis"]),
        ("Arbitrations", ["Arbitrations, activity", "Orokin Cell 10.0%"]),
        (
            "Tusk Thumper",
            ["enemy; the chance is for this item once the enemy drops", "mod: Orokin Cell 1.5%"],
        ),
        ("Nowhere", ["no place, activity or enemy called Nowhere"]),
        ("??", ["no place, activity or enemy"]),
    ],
)
def test_a_place_lists_its_rewards(looks, place, says):
    text = looks().run(_call("what_drops_at", {"place": place})).text
    assert all(s in text for s in says), text


def _copy(conn: sqlite3.Connection) -> sqlite3.Connection:
    """The game data opens read-only: this one can be changed for a test."""
    out = sqlite3.connect(":memory:")
    out.row_factory = sqlite3.Row
    conn.backup(out)
    conn.close()
    return out


def test_a_place_that_fits_many_lists_their_names(codex_path: Path):  # noqa: F811
    with Codex(codex_path) as cx:
        rows = [(f"Level {n} Cetus Bounty", n) for n in range(MAX_PLACES)]
        cx.conn = _copy(cx.conn)
        cx.conn.executemany(
            "INSERT INTO bounty_reward (region, bounty, rotation, stage, item_name, item, rarity, chance)"
            " VALUES ('Cetus', ?, 'A', 'Stage 1', 'Endo', NULL, 'Common', ?)",
            rows,
        )
        found = what_drops_at(cx, "Cetus")
        assert not found["places"] and len(found["names"]) == MAX_PLACES + 1
        assert what_drops_at(cx, "Level 2 Cetus Bounty")["places"][0]["groups"][0]["drops"][0]["chance"] == 2
    said = _looks(drops_at=lambda place: found).run(_call("what_drops_at", {"place": "Cetus"})).text
    assert said.startswith("5 places fit") and "Level 3 Cetus Bounty (Cetus): bounty" in said


def test_drops_the_player_still_needs_are_marked():
    drops = [{"id": i, "name": n, "chance": 5} for i, n in (("/kuva", "Kuva"), ("/ferrite", "Ferrite"))]
    drops += [
        {"id": "/n3", "name": "Neo C3 Relic", "chance": 1},
        {"id": "/hilt", "name": "Hilt", "chance": 1},
    ]
    place = {"name": "Hydron (Sedna)", "about": "Defense", "groups": [{"title": "", "drops": drops}]}
    text = _looks(drops_at=lambda p: {"places": [place]}).run(_call("what_drops_at", {"place": "x"})).text
    assert text.endswith(
        "Rewards: Kuva 5% (still needed), Ferrite 5%, Neo C3 Relic 1% (still needed), Hilt 1%"
    )


def test_every_section_can_be_asked_for_in_full(looks):
    for title, *_ in SECTIONS:
        found = looks().run(_call("more_facts", {"topic": title}))
        assert found.title == title and found.text


def test_vaulted_is_not_the_whole_story_when_missions_drop_it_too(codex_path: Path):  # noqa: F811
    with Codex(codex_path) as cx:
        [chassis] = cx.conn.execute(
            "SELECT unique_name FROM item WHERE name = 'Rhino Prime Chassis'"
        ).fetchone()
        assert not any("Every relic" in n for n in how_to_get(cx, chassis)["notes"])
        cx.conn = _copy(cx.conn)
        cx.conn.execute("DELETE FROM bounty_reward")
        assert any("Every relic" in n for n in how_to_get(cx, chassis)["notes"])


# -- what a model may get wrong ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "args", "says"),
    [
        ("delete_account", {}, "no lookup called delete_account"),
        ("look_up_item", None, "not valid JSON"),
        ("look_up_item", {}, "argument name is missing"),
        ("look_up_item", {"name": "  "}, "argument name is missing"),
        ("look_up_item", {"name": ["Kuva"]}, "has to be a short text"),
        ("look_up_item", {"name": "x" * 201}, "has to be a short text"),
        ("look_up_item", {"name": "Kuva", "path": "C:/"}, "no argument called path"),
        ("list_items", {"category": "Cars", "status": "any"}, "category has to be one of: Warframe"),
        ("more_facts", {"topic": "Passwords"}, "topic has to be one of"),
        ("_fit", {"lines": "x"}, "no lookup called _fit"),
    ],
)
def test_a_bad_request_is_explained_to_the_model(name, args, says):
    found = _looks().run(_call(name, args))
    assert says in found.text and not found.title


def test_the_same_lookup_is_answered_once():
    looks = _looks()
    assert "short 400" in looks.run(_call("look_up_item", {"name": "Kuva"})).text
    again = looks.run(_call("look_up_item", {"name": " kuva "}))
    assert "already looked that up" in again.text and not again.title


def test_results_stay_inside_their_room():
    many = {**ACCOUNT, "items": [_item(f"Blade {n}") for n in range(4000)]}
    looks = _looks(many, room=2000)
    first = looks.run(_call("list_items", {"category": "Melee", "status": "any"})).text
    assert estimate_tokens(first) <= lookups.MAX_RESULT and first.endswith("(The rest did not fit.)")
    assert re.search(r"Blade \d+\n\(The rest", first)  # cut between two names
    second = looks.run(_call("list_items", {"category": "Melee", "status": "owned"})).text
    assert estimate_tokens(first) + estimate_tokens(second) <= 2000
    looks.room = 50
    assert "no room" in looks.run(_call("look_up_item", {"name": "Kuva"})).text


# -- the conversation --------------------------------------------------------------------------


def _script(*rounds):
    """A model that answers with each of ``rounds`` in turn, and what it was sent."""
    sent, left = [], list(rounds)

    def ask(messages, last):
        sent.append((list(messages), last))
        yield from left.pop(0)

    def answers(turn, texts):
        return [{"role": "tool", "content": t} for t in texts]

    return partial(converse, ask, answers), sent


def _turn(*calls: local.Call) -> tuple:
    return "calls", local.Turn(list(calls), [{"role": "assistant", "content": f"wants {len(calls)}"}])


KUVA = _call("look_up_item", {"name": "Kuva"})


def test_results_go_back_and_the_answer_follows():
    talk, sent = _script([_turn(KUVA)], [("text", "Yes."), ("end", "stop")])
    got = list(talk([{"role": "user", "content": "q"}], _looks()))
    assert isinstance(got[0][1], Found) and got[0][1].title == "Kuva"
    assert got[1:] == [("text", "Yes."), ("end", "stop")]
    assert [m["role"] for m in sent[1][0]] == ["user", "assistant", "tool"]
    assert "short 400" in sent[1][0][-1]["content"]


def test_every_call_gets_an_answer_even_past_the_limit():
    calls = [_call("list_items", {"category": c, "status": "any"}, c) for c in lookups.CATEGORIES[:6]]
    talk, sent = _script([_turn(*calls)], [("text", "Yes."), ("end", "stop")])
    got = list(talk([], _looks()))
    assert len([1 for k, _ in got if k == "lookup"]) == lookups.MAX_CALLS
    results = [m["content"] for m in sent[1][0] if m["role"] == "tool"]
    assert len(results) == 6 and "Only 4 lookups at a time" in results[-1]


def test_a_model_that_only_looks_things_up_is_stopped():
    talk, sent = _script(*([_turn(KUVA)] for _ in range(9)))
    with pytest.raises(ChatError, match="never answered"):
        list(talk([], _looks()))
    assert [last for _, last in sent] == [False] * lookups.MAX_ROUNDS + [True]


# -- how each server and provider passes them on -----------------------------------------------


def _talk(chat, answers, found: str = "Cronus") -> list[tuple]:
    looks = _looks(drops_at=lambda place: {"names": [found]})
    return list(converse(lambda m, last: chat(m, tools=TOOLS, last=last), answers, MESSAGES, looks))


def _local_talk(f: Fake, kind: str = "lmstudio") -> list[tuple]:
    model = LocalModel(kind, kind, f.base, "m", "Model M", 32768, tools=True)
    return _talk(partial(local.stream_chat, model, max_tokens=500), partial(local.answers, model))


def _cloud_talk(pid: str, **more) -> list[tuple]:
    model = _cloud_model(pid, **more)
    chat = partial(cloud.stream_chat, model, KEYS[pid], max_tokens=500)
    return _talk(chat, partial(cloud.answers, model))


def _after(first: list[str], then: list[str]):
    """The first request gets ``first``, every later one ``then``."""
    left = [first]
    return lambda body: left.pop() if left else then


def _shows(got: list[tuple]) -> None:
    kinds = [k for k, _ in got if k != "usage"]
    assert kinds[-3:] == ["lookup", "text", "end"], got
    assert next(v for k, v in got if k == "lookup").title == "Captain Vor drops"


PIECES = [
    {"tool_calls": [{"index": 0, "id": "a1", "type": "function", "function": {"name": "what_drops_at"}}]},
    {"tool_calls": [{"index": 0, "function": {"arguments": '{"place": "Cap'}}]},
    {"tool_calls": [{"index": 0, "function": {"arguments": 'tain Vor"}'}}]},
]


@pytest.mark.parametrize("kind", ["lmstudio", "llamacpp"])
def test_lm_studio_and_llama_cpp(fakes, kind):  # noqa: F811
    [f] = fakes(**{kind: {CHAT: _after(_sse("Wait. ", *PIECES, reason="tool_calls"), _sse("Cronus."))}})
    _shows(_local_talk(f, kind))
    first, second = (b for _, b in f.asked)
    assert first["tools"][0] == {"type": "function", "function": TOOLS[0]} and first["tool_choice"] == "auto"
    assert second["messages"][-2:] == [
        {
            "role": "assistant",
            "content": "Wait. ",
            "tool_calls": [
                {
                    "type": "function",
                    "id": "a1",
                    "function": {"name": "what_drops_at", "arguments": '{"place": "Captain Vor"}'},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "a1",
            "name": "what_drops_at",
            "content": "1 places fit “Captain Vor”. Look one of them up by its name:\nCronus",
        },
    ]


def test_ollama(fakes):  # noqa: F811
    wants = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "what_drops_at", "arguments": VOR}}],
    }
    asks = [json.dumps({"message": wants, "done": False}), json.dumps({"done": True, "done_reason": "stop"})]
    says = [
        json.dumps({"message": {"content": "Cronus."}}),
        json.dumps({"done": True, "done_reason": "stop"}),
    ]
    [f] = fakes(ollama={"/api/chat": _after(asks, says)})
    _shows(_local_talk(f, "ollama"))
    turn, result = f.asked[1][1]["messages"][-2:]
    assert turn["tool_calls"][0]["function"] == {"name": "what_drops_at", "arguments": VOR}
    assert result["role"] == "tool" and result["tool_name"] == "what_drops_at"


def test_the_last_request_forbids_more_lookups(fakes):  # noqa: F811
    for kind, path in (("lmstudio", CHAT), ("ollama", "/api/chat")):
        said = _sse("x") if kind == "lmstudio" else [json.dumps({"message": {"content": "x"}, "done": True})]
        [*_, f] = fakes(**{kind: {path: said}})
        model = LocalModel(kind, kind, f.base, "m", "M", tools=True)
        list(local.stream_chat(model, MESSAGES, max_tokens=9, tools=TOOLS, last=True))
        body = f.asked[-1][1]
        assert body.get("tool_choice") == "none" if kind == "lmstudio" else "tools" not in body


def test_two_whole_calls_without_numbers_are_two_calls():
    calls = local.ToolCalls()
    for name in ("Kuva", "Forma"):
        calls.feed(
            [{"id": name, "function": {"name": "look_up_item", "arguments": json.dumps({"name": name})}}]
        )
    assert [c.args for c in calls.turn("").calls] == [{"name": "Kuva"}, {"name": "Forma"}]


def test_arguments_that_are_not_json_do_not_go_back_as_they_were():
    calls = local.ToolCalls()
    calls.feed([{"index": 0, "function": {"name": "look_up_item", "arguments": '{"name": '}}])
    turn = calls.turn("")
    assert turn.calls[0].args is None and turn.sent[0]["tool_calls"][0]["function"]["arguments"] == "{}"


def test_claude(providers):  # noqa: F811
    use = {"type": "tool_use", "id": "t1", "name": "what_drops_at", "input": {}}
    blocks = [
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "s1g"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_start", "index": 2, "content_block": use},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"place": "Cap'}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": 'tain Vor"}'}},
    ]  # fmt: skip
    f = providers["anthropic"]
    f.routes["/v1/messages"] = _after(
        _claude(_start(), *blocks, *_stop("tool_use")), _claude(_start(), _say("Cronus."), *_stop())
    )
    got = _cloud_talk("anthropic")
    _shows(got)
    assert len([1 for k, _ in got if k == "usage"]) == 2
    first, second = (b for _, b in f.asked)
    assert first["tools"][2]["input_schema"] == TOOLS[2]["parameters"] and first["tool_choice"] == {
        "type": "auto"
    }
    turn, result = second["messages"][-2:]
    assert turn["content"] == [  # the signed reasoning unchanged, the empty text left out
        {"type": "thinking", "thinking": "", "signature": "s1g"},
        {**use, "input": VOR},
    ]
    assert result["role"] == "user" and result["content"][0]["tool_use_id"] == "t1"
    assert second["tools"] == first["tools"] and second["system"] == first["system"]


def test_after_claude_hands_over_only_text_is_kept_from_before():
    use = {"type": "tool_use", "id": "t0", "name": "x", "input": {}}
    switch = {"type": "fallback", "to": {"model": "claude-opus-4-8"}}
    late = {"type": "thinking", "thinking": "", "signature": "new"}
    blocks = [{"type": "thinking", "signature": "old"}, {"type": "text", "text": "Hm."}, use, switch, late]
    blocks.append({**use, "id": "t1", "json": json.dumps(VOR)})
    turn = cloud._claude_turn(blocks)
    assert [c.id for c in turn.calls] == ["t1"]
    assert turn.sent[0]["content"] == [
        {"type": "text", "text": "Hm."}, switch, late, {**use, "id": "t1", "input": VOR}
    ]  # fmt: skip


def test_openai(providers):  # noqa: F811
    reasoning = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "gAAA"}
    call = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "what_drops_at"}
    call["arguments"] = json.dumps(VOR)
    f = providers["openai"]
    f.routes[RESPONSES] = _after(_answered(calls=[reasoning, call]), _answered("Cronus."))
    _shows(_cloud_talk("openai", name="gpt-6-luna"))
    first, second = (b for _, b in f.asked)
    assert first["tools"][0] == {"type": "function", **TOOLS[0], "strict": False}
    assert second["input"][-3:-1] == [reasoning, call]
    assert second["input"][-1]["type"] == "function_call_output"
    assert second["input"][-1]["call_id"] == "call_1" and "Cronus" in second["input"][-1]["output"]
    assert second["store"] is False


def test_google_gets_its_signature_back(providers):  # noqa: F811
    path = "/v1beta/openai/chat/completions"
    signed = {"google": {"thought_signature": "c2ln"}}
    fn = {"name": "what_drops_at", "arguments": json.dumps(VOR)}
    whole = {"tool_calls": [{"id": "g1", "type": "function", "extra_content": signed, "function": fn}]}
    f = providers["google"]
    f.routes[path] = _after(_sse(whole, reason="tool_calls"), _sse("Cronus."))
    _shows(_cloud_talk("google"))
    turn = f.asked[1][1]["messages"][-2]
    assert turn["content"] is None
    assert turn["tool_calls"] == [{"type": "function", "id": "g1", "extra_content": signed, "function": fn}]


def test_openrouter_gets_the_reasoning_back(providers):  # noqa: F811
    path = "/api/v1/chat/completions"
    parts = [
        {"reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "Look", "format": "x"}]},
        {"reasoning_details": [{"type": "reasoning.text", "index": 0, "text": " it up", "signature": "s"}]},
        {"reasoning_details": [{"type": "reasoning.encrypted", "index": 1, "data": "abc"}]},
    ]
    f = providers["openrouter"]
    f.routes[path] = _after(_sse(*parts, *PIECES, reason="tool_calls"), _sse("Cronus."))
    _shows(_cloud_talk("openrouter"))
    assert f.asked[1][1]["messages"][-2]["reasoning_details"] == [
        {"type": "reasoning.text", "index": 0, "text": "Look it up", "format": "x", "signature": "s"},
        {"type": "reasoning.encrypted", "index": 1, "data": "abc"},
    ]


def test_an_answer_cut_off_in_a_request_is_not_acted_on(providers, fakes):  # noqa: F811
    [f] = fakes(lmstudio={CHAT: _sse(*PIECES[:2], reason="length")})
    assert _local_talk(f) == [("end", "length")]
    call = {"type": "function_call", "call_id": "c", "name": "what_drops_at", "arguments": '{"pl'}
    cut = _answered(calls=[call], incomplete_details={"reason": "max_output_tokens"})
    providers["openai"].routes[RESPONSES] = cut
    assert _cloud_talk("openai")[-1] == ("end", "length")


def test_stopping_during_a_lookup_sends_nothing_more(providers, fakes):  # noqa: F811
    stop = threading.Event()

    def drops(place):
        stop.set()
        return {}

    [f] = fakes(lmstudio={CHAT: _sse(*PIECES, reason="tool_calls")})
    call = {"type": "function_call", "call_id": "c", "name": "what_drops_at", "arguments": json.dumps(VOR)}
    providers["openai"].routes[RESPONSES] = _answered(calls=[call])
    on_pc = LocalModel("lmstudio", "LM Studio", f.base, "m", "M", 32768, tools=True)
    gpt = _cloud_model("openai")
    for chat, answers, asked in (
        (partial(local.stream_chat, on_pc), partial(local.answers, on_pc), f.asked),
        (
            partial(cloud.stream_chat, gpt, KEYS["openai"]),
            partial(cloud.answers, gpt),
            providers["openai"].asked,
        ),
    ):
        stop.clear()
        chat = partial(chat, max_tokens=9, stop=stop, tools=TOOLS)
        got = list(
            converse(lambda m, last, c=chat: c(m, last=last), answers, MESSAGES, _looks(drops_at=drops))
        )
        assert got[-1][0] == "lookup" and len(asked) == 1


# -- models without them -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tuning", "refusal", "asked"),
    [
        ({}, (400, "This model does not support function calling"), ["tools", "none"]),
        ({"reasoning": {"effort": "low"}}, (400, "tools are not supported"), ["both", "tuned"]),
        ({"reasoning": {"effort": "low"}}, (400, "Invalid request"), ["both", "tools", "none"]),
        ({}, (404, "No endpoints found that support tool use"), ["tools", "none"]),
    ],
)
def test_a_model_that_refuses_tools_is_asked_without_them(providers, tuning, refusal, asked):  # noqa: F811
    path = "/api/v1/chat/completions"
    f = providers["openrouter"]
    status, why = refusal
    f.routes[path] = lambda b: (status, {"error": {"message": why}}) if "tools" in b else _sse("Yes.")
    model = _cloud_model("openrouter", tuning=tuning)
    names = {(True, True): "both", (True, False): "tools", (False, True): "tuned", (False, False): "none"}
    got = list(cloud.stream_chat(model, KEYS["openrouter"], MESSAGES, max_tokens=9, tools=TOOLS))
    assert got[-1] == ("end", "stop")
    assert [names["tools" in b, "reasoning" in b] for _, b in f.asked] == asked
    assert not cloud.takes_tools(model)
    list(cloud.stream_chat(model, KEYS["openrouter"], MESSAGES, max_tokens=9, tools=TOOLS))
    assert len(f.asked) == len(asked) + 1  # remembered


def test_a_missing_model_is_not_taken_for_missing_tools(providers):  # noqa: F811
    f = providers["openrouter"]
    f.routes["/api/v1/chat/completions"] = (404, {"error": {"message": "No such model"}})
    with pytest.raises(ChatError, match="does not offer"):
        list(cloud.stream_chat(_cloud_model("openrouter"), "k", MESSAGES, max_tokens=9, tools=TOOLS))
    assert len(f.asked) == 1


def test_only_models_that_can_are_offered_lookups(fakes):  # noqa: F811
    can = {**_lm("a", ("a", 32768)), "capabilities": {"trained_for_tool_use": True}}
    caps = {"supports_tools": True, "supports_tool_calls": True}
    llama = {"/v1/models": {"data": [{"id": "z.gguf", "owned_by": "llamacpp", "meta": {}}]}}
    llama["/props"] = {"default_generation_settings": {"n_ctx": 32768}, "chat_template_caps": caps}
    shows = {"a": ["completion", "tools"], "b": ["completion"]}
    fakes(
        lmstudio={"/api/v1/models": {"models": [can, _lm("b", ("b", 32768))]}},
        ollama={
            "/api/version": {"version": "1"},
            "/api/ps": {"models": [{"name": n, "context_length": 32768} for n in shows]},
            "/api/show": lambda body: {"capabilities": shows[body.get("model") or body.get("name")]},
        },
        llamacpp=llama,
    )
    found = {s.id: [m.tools for m in s.models] for s in find_servers()}
    assert found["lmstudio"] == [True, False] and found["ollama"] == [True, False]
    assert found.get("llamacpp", [True]) == [True]


@pytest.mark.parametrize(
    ("tools", "context", "offered"),
    [
        (True, 32768, True),
        (True, 12000, True),
        (True, 8192, False),
        (True, None, False),
        (False, 32768, False),
    ],
)
def test_lookups_need_a_model_that_can_and_room(app, data, tools, context, offered):  # noqa: F811
    model = LocalModel("lmstudio", "LM Studio", "", "m", "M", context, tools=tools)
    messages, _, first, looks = app_ask.Ask(app[1])._messages(model, data, "What next?", [])
    assert (looks is not None) is offered
    assert (lookups.REMINDER in messages[-1]["content"]) is offered
    assert messages[-1]["content"].startswith("What next?")
    assert ("call the tool" in messages[0]["content"]) is offered
    if looks:
        used = sum(estimate_tokens(m["content"]) for m in messages) + looks.room
        used += estimate_tokens(json.dumps(TOOLS))
        assert used + app_ask.room_for(context)[0] <= context and looks.room >= app_ask.MIN_LOOKUPS


# -- in the app --------------------------------------------------------------------------------


def _loaded(first: list[str], then: list[str]) -> dict:
    model = {**_lm("qwen", ("qwen", 32768)), "capabilities": {"trained_for_tool_use": True}}
    return {"/api/v1/models": {"models": [model]}, CHAT: _after(first, then)}


def test_an_answer_names_what_was_looked_up(app, fakes):  # noqa: F811
    wants = _sse("Let me look. ", *[{**p} for p in PIECES], reason="tool_calls")
    for old, new in (("Cap", "Tusk "), ("tain Vor", "Thumper")):
        wants = [x.replace(old, new) for x in wants]
    [f] = fakes(lmstudio=_loaded(wants, _sse("It drops ", "an Orokin Cell.")))
    first, *rest = [e for e in _ask(*app, "What does the Tusk Thumper drop?") if "wait" not in e]
    assert [next(iter(e)) for e in rest] == ["text", "reset", "lookup", "text", "text", "done"]
    shown = next(e for e in rest if "lookup" in e)
    assert shown["lookup"] == "Tusk Thumper drops" and "Orokin Cell 1.5%" in shown["text"]
    sent = json.dumps(f.asked[-1][1])
    assert f.asked[-1][1]["messages"][-1]["content"] == shown["text"]  # the page shows all that was sent
    assert "SomePlayer" not in sent and "0123456789abcdef01234567" not in sent


def test_a_cloud_answer_adds_up_what_every_request_cost(app, providers):  # noqa: F811
    _save(app, "openai")
    call = {"type": "function_call", "call_id": "c", "name": "more_facts", "arguments": '{"topic": "Tau"}'}
    providers["openai"].routes[RESPONSES] = _after(_answered(calls=[call]), _answered("Yes."))
    got = _ask(*app, "What next?", model="cloud|openai|gpt-6-luna")
    assert got[-1] == {"done": True, "cut": False, "tokens": [1800, 40]}
    assert any(e.get("lookup") == "Tau" for e in got)


def test_the_page_shows_lookups_and_escapes_them(tmp_path: Path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    page = page_source()
    esc = re.search(r"^var esc=.*$", page, re.MULTILINE).group(0)
    funcs = page[page.index("function askInline(") : page.index("var askDrawn=")]
    turn = {"q": "q", "model": "M", "server": "S", "facts": "F", "used": ["a"], "text": "Yes."}
    turn["lookups"] = [{"title": "<b>Kuva", "text": "<i>100"}, {"title": "Tau", "text": "T"}]
    js = tmp_path / "looks.js"
    js.write_text(
        f"{esc}\nfunction askLink(){{}}\nvar box={{querySelector:function(){{return null}}}};"
        f"function $(){{return box}}\nvar ASK={{log:[{json.dumps(turn)}]}};\n{funcs}\n"
        "askPaintFacts(0);console.log(JSON.stringify([askAnswerHtml(ASK.log[0]), box.innerHTML]));",
        encoding="utf-8",
    )
    r = subprocess.run([node, str(js)], capture_output=True, text=True, check=True, encoding="utf-8")  # noqa: S603
    answer, told = json.loads(r.stdout)
    assert answer.startswith('<p class="muted">Looked up: &lt;b&gt;Kuva; Tau.</p>') and "Yes." in answer
    assert "(1 section, 2 lookups)" in told
    assert "F\n\n## Looked up: &lt;b&gt;Kuva\n&lt;i&gt;100\n\n## Looked up: Tau\nT</pre>" in told
