"""The Tau goal guide ("Tonight on Tau"): steps per goal from the planner's output. No
codex: the planner output is written out by hand in the shape guide.tau.build_tau gives."""

from __future__ import annotations

from types import SimpleNamespace

from openwarframe.guide import tau_goals as tg

JACK, QUEEN, ACE = "Fornax Alliance Jack Card", "Fornax Alliance Queen Card", "Fornax Alliance Ace Card"
SKITTER, MANTIS = "Blattodea Skitter", "Mantodea Imperatrix"


def _bounty(level: str, card: str, chance: float) -> dict:
    return {
        "kind": "Bounty",
        "place": f"Lastbloom Lounge bounty, level {level}",
        "mission": "Bounty",
        "rotations": [
            {
                "rotation": "Final stage",
                "drops": [
                    {"name": f"4X {card}", "chance": chance, "need": card == QUEEN},
                    {"name": "60000X Chips", "chance": 13.16, "need": False},
                ],
            }
        ],
    }


def _fornax(left: int | None, turned: int = 4000, short: int = 2) -> dict:
    steps = (
        [{"kind": "turn_in", "standing": turned, "items": [{"name": JACK, "count": turned // 1000}]}]
        if turned
        else []
    )
    return {
        "tag": "TauFornaxSyndicate",
        "name": "Fornax Alliance",
        "rank": 2,
        "title": "Feature",
        "daily_left": left,
        "daily_cap": 28000,
        "standing_items": [
            {"name": JACK, "standing": 1000},
            {"name": QUEEN, "standing": 1500},
            {"name": "Fornax Alliance King Card", "standing": 2000},
            {"name": ACE, "standing": 3000},
        ],
        "next": {
            "rank": 3,
            "title": "Headliner",
            "standing_short": 44000,
            "days": 2,
            "ready": False,
            "sacrifice": [
                {
                    "name": QUEEN,
                    "need": 3,
                    "have": 3 - short,
                    "short": short,
                    "where": "Lastbloom Lounge bounty, level 65-70: Final stage - 15.79%",
                    "buy": ["Garvon (Lastbloom Lounge): 5,000 Chips, one per store rotation"],
                }
            ],
        },
        "plan": {"steps": steps, "keep": [{"name": QUEEN, "held": 1, "need": 3}]},
        "later": [
            {
                "name": "Fornax Alliance King Card",
                "need": 4,
                "have": 0,
                "short": 4,
                "ranks": [4],
                "where": "Lastbloom Lounge bounty, level 75-80: Final stage - 16.67%",
                "buy": ["Garvon (Lastbloom Lounge): 5,000 Chips, one per store rotation"],
            },
            {
                "name": "Universal Amniotika",
                "need": 80,
                "have": 0,
                "short": 80,
                "ranks": [4],
                "where": None,
                "buy": [],
            },
        ],
        "tonight": {
            "turn_in_at": "Garvon in Lastbloom Lounge",
            "standing_from": "Fornax bounties",
            "bounty_standing": {"55-60": 4000, "65-70": 6000, "85-90": 12000},
        },
        "shop": {
            "vendor": "Garvon in Lastbloom Lounge",
            "currency": "Chips",
            "price": 5000,
            "spare": 231000,
            "limit": "one each",
        },
    }


def _glaive(left: int | None) -> dict:
    return {
        "tag": "HighMoonSyndicate",
        "name": "Cleaving Glaive",
        "rank": 2,
        "title": "Distrusted",
        "daily_left": left,
        "daily_cap": 28000,
        "standing_items": [{"name": SKITTER, "standing": 2000}, {"name": MANTIS, "standing": 2500}],
        "next": {
            "rank": 3,
            "title": "Tolerated",
            "standing_short": 36000,
            "days": 2,
            "ready": False,
            "sacrifice": [],
        },
        "plan": {"steps": [], "keep": []},
        "tonight": {
            "turn_in_at": "the World-Seeder Oasis on Perita",
            "steel_path_note": "Steel Path Thumper note.",
        },
        "shop": None,
    }


def _tau(fornax: dict, glaive: dict) -> dict:
    mission = {
        "kind": "Mission",
        "place": "Basalt (Perita)",
        "mission": "Convoy",
        "rotations": [
            {"rotation": "A", "drops": [{"name": SKITTER, "chance": 7.22, "need": False}]},
            {
                "rotation": "C",
                "drops": [
                    {"name": "Arcane Glacier", "chance": 13.33, "need": True},
                    {"name": MANTIS, "chance": 6.67, "need": False},
                ],
            },
        ],
    }
    thumper = {
        "kind": "Enemy",
        "place": "Ancient Thumper",
        "mission": "Garnet (Perita) Assassination boss",
        "rotations": [
            {
                "rotation": "per kill",
                "drops": [
                    {"name": SKITTER, "chance": 50.0, "need": False},
                    {"name": MANTIS, "chance": 50.0, "need": False},
                ],
            }
        ],
    }
    sump = [
        {
            "kind": "Enemy",
            "place": name,
            "mission": "Perita",
            "rotations": [
                {"rotation": "per kill", "drops": [{"name": "Caustic Span", "chance": 0.4287, "need": True}]}
            ],
        }
        for name in ("Sump Captor", "Sump Grenadier")
    ]
    items = [
        {
            "name": "Arcane Glacier",
            "category": "Arcane",
            "status": "Missing",
            "need": True,
            "best": "Basalt",
            "slug": "x",
            "parts": [],
        },
        {
            "name": "Caustic Span",
            "category": "Mod",
            "status": "Missing",
            "need": True,
            "best": "Sump Captor: mod - 14.29% - drops mod 3.0%",
            "slug": "caustic_span",
            "parts": [],
        },
        {
            "name": "Blazing Glory",
            "category": "Mod",
            "status": "Missing",
            "need": True,
            "best": "Arbiters of Hexis: 25,000 standing, top rank",
            "slug": "blazing_glory",
            "parts": [],
        },
        {
            "name": "Rauta Prime",
            "category": "Primary",
            "status": "Missing",
            "need": True,
            "best": "Lith R6 relic",
            "slug": "rauta_prime",
            "parts": [
                {"name": "Rauta Prime Barrel", "short": 1, "sources": [{"where": "Meso V18 relic"}]},
                {"name": "Rauta Prime Stock", "short": 0, "sources": [{"where": "Axi K13 relic"}]},
            ],
        },
        {
            "name": "Dabormu",
            "category": "Melee",
            "status": "Owned",
            "need": False,
            "best": None,
            "slug": None,
            "parts": [],
        },
    ]
    return {
        "available": True,
        "quest_done": True,
        "syndicates": [fornax, glaive],
        "runs": [
            _bounty("55-60", JACK, 15.79),
            _bounty("65-70", QUEEN, 15.79),
            _bounty("85-90", ACE, 16.67),
            mission,
        ],
        "enemies": [thumper, *sump],
        "items": items,
    }


def _goal(goals: dict, gid: str) -> dict:
    return next(g for g in goals["goals"] if g["id"] == gid)


def _no_nodes(monkeypatch):
    monkeypatch.setattr(tg, "tau_units", lambda report, route: [])


def test_fornax_with_room_turns_in_then_picks_the_bounty_that_drops_the_missing_card(monkeypatch):
    _no_nodes(monkeypatch)
    goals = tg.build_goals(_tau(_fornax(10000), _glaive(28000)), SimpleNamespace())
    steps = _goal(goals, "TauFornaxSyndicate")["steps"]
    assert (
        steps[0]["do"] == "Turn in at Garvon in Lastbloom Lounge"
        and steps[0]["items"][0] == f"Turn in 4 {JACK} (4,000)"
    )
    assert steps[1]["do"] == f"Get {QUEEN}: 2 more for rank 3"
    assert any(i.startswith("Or buy from Garvon") for i in steps[1]["items"])
    assert steps[2]["do"] == "Later rank-ups still need"
    earn = steps[3]
    # 10,000 left today, 4,000 of it turned in: 6,000 to earn, one level 65-70 bounty by the third-party number
    assert earn["do"] == "Earn the other 6,000 today: run Fornax bounties"
    assert "Pick level 65-70" in earn["detail"] and "about 1 bounty" in earn["items"][0]
    # cards from bounties: the Queens rank 3 is short of first, then by standing (4 Aces at 16.67%)
    assert steps[4]["detail"] == "Sources of cards a rank-up still needs come first."
    assert steps[4]["items"][0] == (
        f"Level 65-70 Fornax bounty (any hub): about 947 standing a bounty (4X {QUEEN} 15.8%). Needed for rank 3"
    )
    assert steps[4]["items"][1].startswith(
        "Level 85-90 Fornax bounty (any hub): about 2,000 standing a bounty"
    )
    assert steps[5]["do"] == "Turn spare Chips into standing" and "5,000 Chips" in steps[5]["detail"]
    assert goals["status"][0] == {
        "name": "Fornax Alliance",
        "rank": 2,
        "title": "Feature",
        "left": 10000,
        "cap": 28000,
        "after": 6000,
    }


def test_at_the_limit_the_goal_switches_to_farming_for_tomorrow(monkeypatch):
    _no_nodes(monkeypatch)
    goals = tg.build_goals(_tau(_fornax(4000), _glaive(0)), SimpleNamespace())
    fornax = _goal(goals, "TauFornaxSyndicate")["steps"]
    assert not any(s["do"].startswith("Earn") for s in fornax)
    limit = next(s for s in fornax if s["flag"] == "limit")
    assert limit["do"] == "Today's Fornax Alliance limit is reached: farm cards for tomorrow"
    glaive = _goal(goals, "HighMoonSyndicate")["steps"]
    assert glaive[0]["flag"] == "limit" and "specimens" in glaive[0]["do"]
    # the Thumper's guaranteed specimen (2,250 a kill) beats a Convoy rotation
    assert glaive[0]["items"][0].startswith(
        "Ancient Thumper (Garnet (Perita) Assassination boss): about 2,250"
    )
    # every limit reached: the mix ends on gear
    tonight = _goal(goals, "tonight")["steps"]
    assert tonight[0]["do"].startswith("Turn in at Garvon")
    assert tonight[-1]["do"].startswith("Every standing limit is reached: run these")


def test_unknown_limit_never_claims_it_is_reached(monkeypatch):
    _no_nodes(monkeypatch)
    goals = tg.build_goals(_tau(_fornax(None, turned=0, short=0), _glaive(None)), SimpleNamespace())
    for g in goals["goals"]:
        assert all(s["flag"] != "limit" for s in g["steps"])
    dos = [s["do"] for s in _goal(goals, "TauFornaxSyndicate")["steps"]]
    assert "Earn standing today: run Fornax bounties" in dos


def test_steel_path_note_shows_only_when_the_steel_path_is_open(monkeypatch):
    _no_nodes(monkeypatch)
    tau = _tau(_fornax(0), _glaive(28000))
    off = _goal(tg.build_goals(tau, SimpleNamespace()), "HighMoonSyndicate")["steps"][0]["items"]
    on = _goal(tg.build_goals(tau, SimpleNamespace(), steel_path_open=True), "HighMoonSyndicate")["steps"][0][
        "items"
    ]
    assert "Steel Path Thumper note." not in off and on[-1] == "Steel Path Thumper note."


def test_gear_leaves_out_rank_up_items_and_groups_the_rest(monkeypatch):
    _no_nodes(monkeypatch)
    steps = _goal(tg.build_goals(_tau(_fornax(0), _glaive(0)), SimpleNamespace()), "gear")["steps"]
    runs = steps[0]["items"]
    # the Queen Card bounty is a rank-up item, not gear
    assert runs == ["Basalt (Perita) Convoy, rotation C: Arcane Glacier 13.3%"]
    assert steps[1]["items"] == ["Sump Captor, Sump Grenadier: 0.4% a kill (Caustic Span)"]
    assert steps[2]["items"] == ["Caustic Span"]
    assert steps[3]["items"] == ["Blazing Glory from Arbiters of Hexis: 25,000 standing, top rank"]
    assert steps[4]["items"] == ["Rauta Prime: Barrel (Meso V18 relic)"]


def test_mastery_lists_nodes_steel_path_and_items(monkeypatch):
    unit = SimpleNamespace(label="Racket (Fornax)", mastery=1000)
    monkeypatch.setattr(tg, "tau_units", lambda report, route: [unit])
    goals = tg.build_goals(_tau(_fornax(0), _glaive(0)), SimpleNamespace(), steel_path_open=True)
    m = _goal(goals, "mastery")
    assert m["summary"].startswith("About 2,000 MP")
    assert [s["do"] for s in m["steps"]] == [
        "Clear 1 Tau node: 1,000 MP",
        "Clear them on the Steel Path: 1,000 MP",
        "Level to 30",
        "Get and level",
    ]
    assert m["steps"][2]["items"] == ["Dabormu"]
    assert m["steps"][3]["items"] == ["Rauta Prime: parts from relics (see New gear)"]
    # the quick node step leads the mix after the turn-ins
    tonight = [s["do"] for s in _goal(goals, "tonight")["steps"]]
    # after the turn-in, the Queen you can buy, and the reminder to keep the King Cards
    assert tonight.index("Clear 1 Tau node: 1,000 MP") == 3


def test_before_the_quest_there_is_one_step():
    tau = _tau(_fornax(0), _glaive(0))
    tau["quest_done"] = False
    [goal] = tg.build_goals(tau, SimpleNamespace())["goals"]
    assert goal["steps"][0]["do"] == "Play the Tau quest"
    assert tg.build_goals({"available": False}, SimpleNamespace()) == {}


def test_later_rank_ups_are_listed_and_their_cards_kept(monkeypatch):
    _no_nodes(monkeypatch)
    goals = tg.build_goals(_tau(_fornax(10000), _glaive(28000)), SimpleNamespace())
    steps = _goal(goals, "TauFornaxSyndicate")["steps"]
    assert steps[0]["items"][-1] == f"Keep 1 {QUEEN}: later rank-ups ask for them"
    later = next(s for s in steps if s["do"] == "Later rank-ups still need")
    assert later["items"][0] == (
        "Fornax Alliance King Card: 4 more for rank 4. Lastbloom Lounge bounty, level 75-80: Final stage - 16.67%;"
        " or buy from Garvon (Lastbloom Lounge): 5,000 Chips, one per store rotation"
    )
    assert later["items"][1] == "Universal Amniotika: 80 more for rank 4"
    assert "Hold on to any Fornax Alliance King Card you pick up" in later["detail"]
    # the mix carries only the reminder about turn-in items
    hold = next(s for s in _goal(goals, "tonight")["steps"] if s["do"].startswith("Keep the Fornax Alliance"))
    assert hold["items"] == ["Fornax Alliance King Card: 4 more for rank 4"]


def test_farming_puts_the_cards_rank_ups_are_short_of_first(monkeypatch):
    _no_nodes(monkeypatch)
    king = "Fornax Alliance King Card"
    tau = _tau(_fornax(0, turned=0), _glaive(0))
    tau["runs"].insert(0, _bounty("75-80", king, 16.67))
    limit = next(
        s for s in _goal(tg.build_goals(tau, SimpleNamespace()), "TauFornaxSyndicate")["steps"] if s["flag"]
    )
    assert [i.split(":")[0] for i in limit["items"]] == [
        "Level 65-70 Fornax bounty (any hub)",  # Queens: rank 3
        "Level 75-80 Fornax bounty (any hub)",  # Kings: rank 4
        "Level 85-90 Fornax bounty (any hub)",  # Aces: worth the most, nothing short
    ]
    assert limit["items"][1].endswith("Needed for rank 4")
    assert limit["detail"].endswith("Sources of cards a rank-up still needs come first.")
    # with the Queens in hand, the bounty to earn standing on is the one with the Kings rank 4 needs
    tau = _tau(_fornax(10000, short=0), _glaive(0))
    tau["runs"].insert(0, _bounty("75-80", king, 16.67))
    earn = next(
        s
        for s in _goal(tg.build_goals(tau, SimpleNamespace()), "TauFornaxSyndicate")["steps"]
        if s["do"].startswith("Earn")
    )
    assert earn["detail"] == f"Pick level 75-80: 16.7% a bounty for 4X {king}, which rank 4 asks for."


def test_source_line_names_only_the_drops_a_rank_up_needs():
    src = {
        "pool": {"kind": "Mission"},
        "label": "Basalt (Perita) Convoy",
        "rotation": "B",
        "standing": 906,
        "top": [{"name": SKITTER, "chance": 7.5}, {"name": MANTIS, "chance": 7.5}],
    }
    line = tg._source_line(src, {MANTIS: [4, 5]})
    assert line.endswith(f"({SKITTER} 7.5%, {MANTIS} 7.5%). {MANTIS}: needed for ranks 4 and 5")
    assert (
        tg._source_line(src)
        == f"Basalt (Perita) Convoy, rotation B: about 906 standing a rotation ({SKITTER} 7.5%, {MANTIS} 7.5%)"
    )


def test_at_the_limit_it_says_how_far_the_spares_go_tomorrow(monkeypatch):
    _no_nodes(monkeypatch)

    def limit_step(tomorrow: dict) -> dict:
        fornax = {**_fornax(0, turned=0, short=0), "tomorrow": tomorrow}
        fornax["next"] = {**fornax["next"], "standing_short": 24500}
        steps = _goal(tg.build_goals(_tau(fornax, _glaive(0)), SimpleNamespace()), "TauFornaxSyndicate")[
            "steps"
        ]
        return next(s for s in steps if s["flag"] == "limit")

    step = limit_step({"cover": 14500, "fits": 28000, "rank_up": None})
    assert step["do"] == "Today's Fornax Alliance limit is reached: farm cards for tomorrow"
    assert (
        "Your spare cards cover 14,500 of the 28,000 that fits tomorrow: about 13,500 more fills it."
        " Rank 3 is 24,500 away: about 10,000 more for that." in step["detail"]
    )
    step = limit_step({"cover": 26500, "fits": 28000, "rank_up": 3})
    assert "about 1,500 more fills it. That reaches rank 3." in step["detail"]
    step = limit_step({"cover": 28000, "fits": 28000, "rank_up": 3})
    assert (
        step["do"] == "Today's Fornax Alliance limit is reached, and your spare cards already fill tomorrow's"
    )
    assert "cover all 28,000 that fits tomorrow; more count for the days after." in step["detail"]
    # no inventory, no plan: nothing claimed
    step = limit_step(None)
    assert "Your spare" not in step["detail"]
