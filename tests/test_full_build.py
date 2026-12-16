"""Build completa de la IA: 6 huecos, objetos que encajan con el campeón, anticuración sin repetir y alternativas."""
import pytest

import game_plan
from game_plan import GamePlanService
from lolalytics import LolalyticsClient

EXTRA_ITEMS = {
    3033: {"name": "Mortal Reminder", "tags": ["Damage", "CriticalStrike", "ArmorPenetration"], "antiheal": True, "gold": 3000},
    3031: {"name": "Infinity Edge", "tags": ["CriticalStrike", "Damage"], "gold": 3450},
    3190: {"name": "Locket of the Iron Solari", "tags": ["Health", "SpellBlock", "Armor", "Aura", "Active"], "gold": 2200},
    3109: {"name": "Knight's Vow", "tags": ["Health", "Armor", "Aura", "Active"], "gold": 2300},
    3065: {"name": "Spirit Visage", "tags": ["Health", "SpellBlock"], "gold": 2700},
    2502: {"name": "Unending Despair", "tags": ["Health", "Armor"], "gold": 2800},
    2524: {"name": "Bandlepipes", "tags": ["Health", "SpellBlock", "Armor", "AttackSpeed"], "gold": 2300},
    6609: {"name": "Chempunk Chainsword", "tags": ["Health", "Damage"], "antiheal": True, "gold": 2800},
    3165: {"name": "Morellonomicon", "tags": ["Health", "SpellDamage"], "antiheal": True, "gold": 2950},
    3089: {"name": "Rabadon's Deathcap", "tags": ["SpellDamage"], "gold": 3500},
    3153: {"name": "Blade of The Ruined King", "tags": ["Damage", "AttackSpeed", "LifeSteal", "OnHit"], "gold": 3200},
    3115: {"name": "Nashor's Tooth", "tags": ["AttackSpeed", "SpellDamage", "OnHit"], "gold": 3000},
    3009: {"name": "Boots of Swiftness", "tags": ["Boots"], "boots": True, "gold": 1000},
    3006: {"name": "Berserker's Greaves", "tags": ["AttackSpeed", "Boots"], "boots": True, "gold": 1100},
    3020: {"name": "Sorcerer's Shoes", "tags": ["Boots", "MagicPenetration"], "boots": True, "gold": 1100},
    3876: {"name": "Solstice Sleigh", "tags": ["Health", "GoldPer"], "recipe": [3866], "gold": 400},
    3869: {"name": "Celestial Opposition", "tags": ["Health", "GoldPer"], "recipe": [3866], "gold": 400},
}

MAOKAI = {"champion": "Maokai", "role": "utility", "damage": "tank"}
# Rivales de la partida del usuario: daño mixto (3 AD y 2 AP), así que no entra el control de resistencias
MIXED_ENEMIES = [{"champion": n, "damage": d} for n, d in
                 (("Ezreal", "ad"), ("Viego", "ad"), ("Smolder", "ad"), ("Gragas", "ap"), ("Soraka", "ap"))]


def pool_entry(item_id, name, pick, wr):
    return {"id": item_id, "name": name, "pick": pick, "wr": wr, "games": 1000}


MAOKAI_BASE = {
    "starting": [], "skills": ["Q", "W", "E"],
    "core": ["Solstice Sleigh", "Boots of Swiftness", "Locket of the Iron Solari"],
    "situational": ["Knight's Vow", "Thornmail", "Spirit Visage"],
    "pool": [pool_entry(3190, "Locket of the Iron Solari", 65.7, 54.0), pool_entry(3876, "Solstice Sleigh", 58.7, 54.6),
             pool_entry(2524, "Bandlepipes", 38.5, 56.8), pool_entry(3869, "Celestial Opposition", 32.3, 51.7),
             pool_entry(3109, "Knight's Vow", 23.7, 58.1), pool_entry(3075, "Thornmail", 20.6, 55.2),
             pool_entry(2502, "Unending Despair", 9.7, 59.0), pool_entry(3065, "Spirit Visage", 9.6, 58.5),
             pool_entry(6653, "Liandry's Torment", 5.6, 50.7), pool_entry(3157, "Zhonya's Hourglass", 0.4, 49.0)],
    "boots_pool": [pool_entry(3009, "Boots of Swiftness", 52.7, 55.1), pool_entry(3047, "Plated Steelcaps", 20.5, 52.5),
                   pool_entry(3111, "Mercury's Treads", 14.3, 52.8)],
}


@pytest.fixture(autouse=True)
def items(fake_ddragon):
    dd = fake_ddragon
    dd._data["items"][3866] = {"name": "Runic Compass", "purchasable": False, "sr": True}
    for item_id, data in EXTRA_ITEMS.items():
        dd._data["items"][item_id] = {"purchasable": True, "sr": True, "complete": True, **data}
    dd._data["items"][3075].update(tags=["Health", "Armor"], antiheal=True)
    dd._data["items"][3047]["tags"] = ["Armor", "Boots"]
    dd._data["items"][3111]["tags"] = ["Boots", "SpellBlock", "Tenacity"]
    dd._data["items"][6653]["tags"] = ["Health", "SpellDamage"]
    dd._data["items"][3157]["tags"] = ["Armor", "SpellDamage", "Active"]
    return dd


def names(items):
    return [i["name"] for i in items]


def test_user_case_maokai_without_adc_item_or_second_antiheal():
    """La partida del usuario: Mortal Reminder (de tirador, y otra anticuración) a un Maokai support con Thornmail."""
    raw = {"starting": [], "skills": {"order": "Q > W > E", "reason": ""},
           "build_order": [{"name": "Solstice Sleigh", "reason": "a"}, {"name": "Plated Steelcaps", "reason": "b"},
                           {"name": "Locket of the Iron Solari", "reason": "c"}, {"name": "Thornmail", "reason": "d"}],
           "situational": [{"name": "Mortal Reminder", "reason": "Anticuración contra Soraka", "replaces": "Thornmail"},
                           {"name": "Spirit Visage", "reason": "Si Gragas se alimenta", "replaces": "Locket of the Iron Solari"},
                           {"name": "Knight's Vow", "reason": "Para Yasuo", "replaces": "Thornmail [armadura]"}]}
    items = GamePlanService.resolve_items(raw, MAOKAI_BASE, MIXED_ENEMIES, MAOKAI)
    # Build completa: botas + 5 objetos; los que faltaban, de los más comprados (sin el 2.º objeto de support
    # ni el Knight's Vow que la IA quería como alternativa)
    assert names(items["core"]) == ["Solstice Sleigh", "Locket of the Iron Solari", "Thornmail", "Bandlepipes",
                                    "Unending Despair"]
    assert items["boots"]["name"] == "Plated Steelcaps" and items["boots_after"] == 1
    filled = items["core"][3]
    assert filled["from_base"] and filled["reason"] == ("Habitual en Lolalytics: lo compra el 38,5% de los Maokai de "
                                                        "tu rol (56,8% de victorias).")
    assert "change" not in filled
    # Sin Mortal Reminder; cada alternativa con el objeto de la build al que reemplaza
    assert names(items["situational"]) == ["Spirit Visage", "Knight's Vow"]
    assert [i.get("replaces") for i in items["situational"]] == ["Locket of the Iron Solari", "Thornmail"]
    # Otras opciones habituales: ni el otro objeto de support ni lo que ya está, ni lo que casi nadie compra
    assert names(items["options"]) == ["Liandry's Torment"]
    assert items["options"][0]["pick"] == 5.6 and items["options"][0]["wr"] == 50.7


def test_second_antiheal_only_as_replacement_of_the_first():
    raw = {"starting": [], "skills": {"order": "QWE", "reason": ""},
           "build_order": [{"name": "Thornmail", "reason": "a"}, {"name": "Boots of Swiftness", "reason": "b"}],
           "situational": [{"name": "Chempunk Chainsword", "reason": "x", "replaces": "Boots of Swiftness"},
                           {"name": "Morellonomicon", "reason": "y", "replaces": ""}]}
    tank = {"champion": "Sion", "role": "top", "damage": "tank"}
    items = GamePlanService.resolve_items(raw, None, None, tank)
    assert names(items["situational"]) == []    # Chempunk choca con Thornmail; Morellonomicon no es de tanque
    raw["situational"][0]["replaces"] = "Thornmail"
    items = GamePlanService.resolve_items(raw, None, None, tank)
    assert names(items["situational"]) == ["Chempunk Chainsword"] and items["situational"][0]["replaces"] == "Thornmail"


def test_second_antiheal_in_the_build_is_removed():
    raw = {"starting": [], "skills": {"order": "QWE", "reason": ""}, "situational": [],
           "build_order": [{"name": "Thornmail", "reason": "a"}, {"name": "Chempunk Chainsword", "reason": "b"}]}
    items = GamePlanService.resolve_items(raw, None, None, {"champion": "Sion", "role": "top", "damage": "tank"})
    assert "warning" not in items["core"][0]
    assert names(items["core"]) == ["Thornmail"]


def test_full_build_is_trimmed_to_six_slots_and_one_support_item():
    order = ["Solstice Sleigh", "Celestial Opposition", "Boots of Swiftness", "Locket of the Iron Solari", "Knight's Vow",
             "Thornmail", "Bandlepipes", "Unending Despair", "Spirit Visage"]
    raw = {"starting": [], "skills": {"order": "QWE", "reason": ""}, "situational": [],
           "build_order": [{"name": n, "reason": "r"} for n in order]}
    items = GamePlanService.resolve_items(raw, None, None, MAOKAI)
    assert names(items["core"]) == ["Solstice Sleigh", "Locket of the Iron Solari", "Knight's Vow", "Thornmail",
                                    "Bandlepipes"]
    assert items["boots"]["name"] == "Boots of Swiftness" and items["boots_after"] == 1


def test_situational_boots_replace_the_boots_and_fixed_boots_are_not_repeated():
    raw = {"starting": [], "skills": {"order": "QWE", "reason": ""},
           "build_order": [{"name": "Mercury's Treads", "reason": "a"}, {"name": "Thornmail", "reason": "b"}],
           "situational": [{"name": "Plated Steelcaps", "reason": "si el AD se alimenta", "replaces": "Thornmail"},
                           {"name": "Boots of Swiftness", "reason": "más movilidad", "replaces": ""}]}
    ad_team = [{"champion": f"C{i}", "damage": d} for i, d in enumerate(("ad", "ad", "ad", "ad", "ap"))]
    items = GamePlanService.resolve_items(raw, None, ad_team, {"champion": "Sion", "role": "top", "damage": "tank"})
    # Las botas de RM se corrigen antes de leer los situacionales: Steelcaps ya está en la build
    assert items["boots"]["name"] == "Plated Steelcaps" and items["boots"]["change"]["kind"] == "fixed"
    assert names(items["situational"]) == ["Boots of Swiftness"]
    assert items["situational"][0]["replaces"] == "Plated Steelcaps"


@pytest.mark.parametrize("damage, role, item, fits", [
    ("tank", "utility", "Mortal Reminder", False),          # crítico: de tirador
    ("tank", "utility", "Rabadon's Deathcap", False),       # daño puro
    ("tank", "top", "Chempunk Chainsword", True),           # daño con vida
    ("tank", "utility", "Bandlepipes", True),
    ("tank", "utility", "Berserker's Greaves", False),
    ("ap", "middle", "Blade of The Ruined King", False),    # daño físico para un AP
    ("ap", "middle", "Nashor's Tooth", True),
    ("ap", "middle", "Infinity Edge", False),
    ("ad", "bottom", "Rabadon's Deathcap", False),          # poder de habilidad sin nada de AD
    ("ad", "bottom", "Nashor's Tooth", True),
    ("ad", "bottom", "Sorcerer's Shoes", False),
    ("ad", "bottom", "Thornmail", True),
    ("ad", "bottom", "Solstice Sleigh", False),             # objeto de support fuera de support
    ("ad", "utility", "Solstice Sleigh", True),
    (None, "", "Mortal Reminder", True),                    # campeón sin datos: no se descarta nada
])
def test_item_fits_the_champion(fake_ddragon, damage, role, item, fits):
    item_id = fake_ddragon.item_id_by_name(item)
    assert GamePlanService.item_fits(item_id, {"damage": damage, "role": role}) is fits


def test_items_the_champion_builds_always_fit(fake_ddragon):
    galio = {"champion": "Galio", "role": "top", "damage": "tank"}
    rabadon = fake_ddragon.item_id_by_name("Rabadon's Deathcap")
    assert not GamePlanService.item_fits(rabadon, galio)
    base = {"pool": [pool_entry(rabadon, "Rabadon's Deathcap", 2.0, 60.0)]}
    assert GamePlanService.item_fits(rabadon, galio, GamePlanService.pool_ids(base))
    # Casi nadie lo compra: no cuenta como suyo
    rare = {"pool": [pool_entry(rabadon, "Rabadon's Deathcap", 0.1, 60.0)]}
    assert not GamePlanService.item_fits(rabadon, galio, GamePlanService.pool_ids(rare))


def test_prompt_has_the_champion_pool_and_a_catalog_that_fits(monkeypatch, fake_ddragon):
    from tests.test_game_plan import FakeMessages, scout
    from types import SimpleNamespace
    import json
    monkeypatch.setattr(game_plan, "get_setting",
                        lambda key, default=None: "sk-ant-test" if key == "anthropic_api_key" else default)
    svc = GamePlanService(build_provider=lambda champ, role: {
        "most_popular": {"items": {"starting": [], "core": [{"name": "Locket of the Iron Solari"}]}},
        "item_pool": MAOKAI_BASE["pool"], "boots_pool": MAOKAI_BASE["boots_pool"]})
    data = {"headline": "h", "plan": [{"kind": "lane", "title": "L", "text": "t"}],
            "items": {"starting": [], "build_order": [], "situational": [], "skills": {"order": "", "reason": ""}}}
    messages = FakeMessages(SimpleNamespace(stop_reason="end_turn", model="m",
                                            content=[SimpleNamespace(type="text", text=json.dumps(data))]))
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(beta=SimpleNamespace(messages=messages)))
    # El jugador de scout() es Lux (AP) en jungla: ni objetos de tirador ni objetos de support
    svc.get_plan(scout())
    prompt = messages.calls[0]["messages"][0]["content"]
    assert "Objetos que construye Lux en tu rol según Lolalytics" in prompt
    assert "Locket of the Iron Solari (65.7%, 54% WR)" in prompt and "Zhonya's Hourglass (0.4%" not in prompt
    assert "Botas que usa: Boots of Swiftness (52.7%, 55.1% WR)" in prompt
    catalog = prompt.split("Catálogo de objetos del parche que encajan con Lux")[1].split("\n")[1]
    assert "Thornmail [armadura, anticuración]" in catalog and "Morellonomicon [anticuración]" in catalog
    for wrong in ("Mortal Reminder", "Infinity Edge", "Blade of The Ruined King", "Berserker's Greaves"):
        assert wrong not in catalog
    # El rol tiene prioridad incluso si la lista de Lolalytics mezcla objetos de soporte.
    assert "Solstice Sleigh" not in catalog and "Celestial Opposition" not in catalog


def test_inject_includes_alternatives_and_other_options(tmp_path):
    from types import SimpleNamespace
    import app_gui
    from snapshots import SnapshotStore
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._showing_last_game = False
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._last_scout = {"allies": [{"is_me": True, "champion_name": "Maokai"}], "enemies": [{"champion_name": "Soraka"}]}
    api._last_plan = {"items": GamePlanService.resolve_items({
        "starting": [], "skills": {"order": "QWE", "reason": ""},
        "build_order": [{"name": "Solstice Sleigh", "reason": "a"}, {"name": "Plated Steelcaps", "reason": "b"},
                        {"name": "Locket of the Iron Solari", "reason": "c"}, {"name": "Thornmail", "reason": "d"}],
        "situational": [{"name": "Spirit Visage", "reason": "e", "replaces": "Locket of the Iron Solari"}]},
        MAOKAI_BASE, MIXED_ENEMIES, MAOKAI)}
    calls = []
    api._lcu = SimpleNamespace(get_champion_id=lambda name: 57,
                               inject_custom_item_set=lambda *args: calls.append(args) or True)
    assert api.inject_ai_item_set()["ok"] is True
    blocks = {b["type"]: [i["id"] for i in b["items"]] for b in calls[0][4]}
    assert blocks["Orden de compra (IA)"] == ["3047", "3190", "3075", "2524", "3109"]
    assert blocks["Situacionales vs Soraka"] == ["3065", "2502"]   # el de la IA y uno habitual para llegar a 2
    assert blocks["Otras opciones habituales (Lolalytics)"] == ["6653"]


def test_lolalytics_item_table(fake_ddragon):
    rows = [[3190, 54, 65.69, 40216, 15], [123456, 50, 10, 100, 0], "mal", [3876, 54.62, 58.7, 35935, 0],
            [3109, "x", 1, 1, 1], [3075, 55.18, 70.123, 12606, 24]]
    table = LolalyticsClient._item_table(rows, {"3190": "Locket"})
    assert [(i["id"], i["pick"], i["wr"]) for i in table] == [(3075, 70.1, 55.2), (3190, 65.7, 54.0), (3876, 58.7, 54.6)]
    assert table[1]["name"] == "Locket of the Iron Solari" and table[1]["games"] == 40216
    assert LolalyticsClient._item_table(None, {}) == []


def test_exclusive_item_groups_and_cassiopeia_no_boots(fake_ddragon):
    fake_ddragon._data["items"][3135] = {"name": "Void Staff", "purchasable": True, "sr": True, "complete": True,
                                         "gold": 3000, "tags": ["SpellDamage"]}
    fake_ddragon._data["items"][3137] = {"name": "Cryptbloom", "purchasable": True, "sr": True, "complete": True,
                                         "gold": 2850, "tags": ["SpellDamage"]}
    fake_ddragon._data["items"][3053] = {"name": "Sterak's Gage", "purchasable": True, "sr": True, "complete": True,
                                         "gold": 3200, "tags": ["Health", "Damage"]}
    fake_ddragon._data["items"][3156] = {"name": "Maw of Malmortius", "purchasable": True, "sr": True, "complete": True,
                                         "gold": 3100, "tags": ["Damage", "SpellBlock"]}

    # Dos objetos exclusivos de penetración mágica en build_order: solo entra el primero
    raw = {
        "starting": [], "skills": {"order": "QWE", "reason": ""},
        "build_order": [{"name": "Void Staff", "reason": "a"}, {"name": "Cryptbloom", "reason": "b"},
                        {"name": "Sorcerer's Shoes", "reason": "c"}],
        "situational": [
            {"name": "Cryptbloom", "reason": "más curación en TF", "replaces": "Void Staff"},
            {"name": "Zhonya's Hourglass", "reason": "contra Zed", "replaces": "Void Staff"},
        ],
    }
    mage = {"champion": "Lux", "role": "middle", "damage": "ap"}
    items = GamePlanService.resolve_items(raw, None, None, mage)
    assert names(items["core"]) == ["Void Staff"]
    # Cryptbloom SÍ vale como situacional porque reemplaza a Void Staff
    assert "Cryptbloom" in names(items["situational"])

    # Dos situacionales exclusivos entre sí (Sterak's y Maw) son alternativas válidas cuando ninguno está en la build
    raw_alt = {
        "starting": [], "skills": {"order": "QWE", "reason": ""},
        "build_order": [{"name": "Plated Steelcaps", "reason": "a"}, {"name": "Blade of The Ruined King", "reason": "b"}],
        "situational": [
            {"name": "Sterak's Gage", "reason": "anti-burst AD", "replaces": "Blade of The Ruined King"},
            {"name": "Maw of Malmortius", "reason": "anti-burst AP", "replaces": "Blade of The Ruined King"},
        ],
    }
    bruiser = {"champion": "Wukong", "role": "top", "damage": "ad"}
    alt_items = GamePlanService.resolve_items(raw_alt, None, None, bruiser)
    assert names(alt_items["situational"]) == ["Sterak's Gage", "Maw of Malmortius"]

    # Cassiopeia nunca recibe botas (ni de la IA ni del relleno de Lolalytics)
    cass = {"champion": "Cassiopeia", "role": "middle", "damage": "ap"}
    cass_base = {"starting": [], "core": ["Sorcerer's Shoes", "Liandry's Torment"], "skills": ["E", "Q", "W"], "pool": []}
    cass_items = GamePlanService.resolve_items(
        {"starting": [], "skills": {"order": "EQW", "reason": ""},
         "build_order": [{"name": "Sorcerer's Shoes", "reason": "x"}, {"name": "Liandry's Torment", "reason": "y"}],
         "situational": []},
        cass_base, None, cass,
    )
    assert cass_items["boots"] is None and names(cass_items["core"]) == ["Liandry's Torment"]


def test_quest_upgrade_is_not_an_extra_purchase_or_replaced_with_regular_item():
    raw = {"build_order": [{"name": "Solstice Sleigh"}],
           "situational": [{"name": "Spirit Visage", "replaces": "Solstice Sleigh"}]}
    items = GamePlanService.resolve_items(raw, me=MAOKAI)
    assert items["core"][0]["quest"]
    assert "replaces" not in items["situational"][0]
    legacy = {"core": [{"id": 3876, "name": "Solstice Sleigh"}]}
    assert GamePlanService.display_items(legacy)["core"][0]["quest"]
    assert "quest" not in legacy["core"][0]


def test_smart_support_start_and_real_item_stats(items):
    from build_advice import starting_for_role
    items._data["items"][3865] = dict(name="World Atlas", gold=400, tags=["GoldPer", "Lane"],
                                      sr=True, starter=True, purchasable=True, complete=False)
    items._data["items"][1101] = dict(name="Scorchclaw Pup", gold=450, tags=["Jungle"], sr=True, starter=True,
                                      purchasable=True, complete=False)
    items._data["items"][2003]["tags"] = ["Consumable", "Lane", "Jungle"]
    raw = dict(starting=["Scorchclaw Pup"], build_order=["Health Potion", "Scorchclaw Pup",
               {"name": "Locket of the Iron Solari", "reason": "Aporta poder de habilidad."}])
    out = GamePlanService.resolve_items(raw, MAOKAI_BASE, MIXED_ENEMIES, MAOKAI)
    assert [(i["id"], i["count"]) for i in out["starting"]] == [(3865, 1), (2003, 2)]
    assert out["core"][0]["quest"]
    assert not {1101, 2003}.intersection(i["id"] for i in out["core"])
    locket = next(i for i in out["core"] if i["id"] == 3190)
    assert locket["corrected"] and not locket.get("reason") and "escudo" in locket["timing"]
    assert "armadura" in locket["stats"] and set(locket["targets"]) == {"Ezreal", "Viego", "Gragas", "Soraka"}
    jungle = {"role": "jungle"}
    assert starting_for_role([dict(id=1101, count=1), dict(id=2003, count=1)], items, jungle, "CLASSIC")
    assert not starting_for_role([dict(id=2003, count=1)], items, jungle, "CLASSIC")


def test_inventory_recognizes_purchased_alternative_and_blocks_duplicate_antiheal():
    order = [3876, 3190, 3075]
    items = {"situational": [{"id": 3109, "name": "Knight's Vow", "replaces": "Locket of the Iron Solari"}]}
    me = {"items": [3109, 3165], "champion": "Maokai"}
    updated, options, changes = GamePlanService.adapt_inventory(order, [3109, 3075, 3065], items, me,
                                                              {"assigned_position": "utility"}, "CLASSIC")
    assert updated == [3876, 3109] and len(changes) == 2 and changes[-1]["skip"]
    assert 3065 in options and 3075 not in options and 3109 not in options
    assert order == [3876, 3190, 3075]


def test_last_support_upgrade_keeps_its_slot_and_stormsurge_is_not_a_quest(items):
    items._data["items"][4646] = dict(name="Stormsurge", tags=["SpellDamage", "GoldPer"],
                                      sr=True, purchasable=True, complete=True)
    assert GamePlanService.item_fits(4646, {"damage": "ap"}, game_mode="ARAM")
    order = ["Plated Steelcaps", "Locket of the Iron Solari", "Spirit Visage", "Thornmail",
             "Knight's Vow", "Unending Despair", "Solstice Sleigh"]
    build = GamePlanService.resolve_items({"build_order": order}, me=MAOKAI)
    assert len(build["core"]) == 5 and build["boots"]
    assert any(i.get("quest") for i in build["core"])
