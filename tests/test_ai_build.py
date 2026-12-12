import json
from types import SimpleNamespace

import app_gui
import game_plan
from game_plan import GamePlanService
from snapshots import SnapshotStore
from tests.test_game_plan import FakeMessages, fake_response, scout


def test_resolve_items_keeps_only_real_items():
    items = GamePlanService.resolve_items({
        "boots": {"name": "Plated Steelcaps", "reason": "Mucho daño físico"},
        "core": ["Liandry's Torment", "Espada Inventada", "zhonyas hourglass", "Liandry's Torment"],
        "situational": [{"name": "Thornmail", "reason": "Anti-curación contra Yuumi"},
                        {"name": "Objeto Falso", "reason": "x"}],
    })
    assert items["boots"]["id"] == 3047 and items["boots"]["reason"] == "Mucho daño físico"
    assert [i["id"] for i in items["core"]] == [6653, 3157]  # inventado y repetido fuera; nombre sin apóstrofe ok
    assert [i["name"] for i in items["situational"]] == ["Thornmail"]
    assert items["core"][0]["icon"].endswith("/img/item/6653.png")
    assert GamePlanService.resolve_items({"boots": {"name": "Nada", "reason": ""}, "core": [], "situational": []}) is None
    assert GamePlanService.resolve_items(None) is None


def test_prompt_includes_base_build_and_catalog(monkeypatch):
    monkeypatch.setattr(game_plan, "get_setting",
                        lambda key, default=None: "sk-ant-test" if key == "anthropic_api_key" else default)
    builds = []

    def provider(champ, role):
        builds.append((champ, role))
        return {"most_popular": {"items": {"starting": [{"name": "Doran's Blade"}],
                                           "core": [{"name": "Liandry's Torment"}, {"name": "Zhonya's Hourglass"}]},
                                 "skills": {"priority": "EWQ"}}}

    svc = GamePlanService(build_provider=provider)
    data = {"headline": "h", "plan": [{"kind": "lane", "title": "L", "text": "t"}],
            "items": {"boots": {"name": "Mercury's Treads", "reason": "CC rival"}, "core": ["Liandry's Torment"],
                      "situational": [{"name": "Thornmail", "reason": "Sustain de Yuumi"}]}}
    messages = FakeMessages(SimpleNamespace(stop_reason="end_turn", model="m",
                                            content=[SimpleNamespace(type="text", text=json.dumps(data))]))
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(beta=SimpleNamespace(messages=messages)))

    result = svc.get_plan(scout())
    prompt = messages.calls[0]["messages"][0]["content"]
    assert builds == [("Lux", "jungle")]
    assert "Build base de Lolalytics para Lux" in prompt
    assert "core en orden de compra Liandry's Torment, Zhonya's Hourglass" in prompt and "habilidades E > W > Q" in prompt
    assert "Thornmail" in prompt and "Plated Steelcaps" in prompt  # catálogo del parche
    # Catálogo de inicio con precios (sin el trinket gratuito)
    assert "Catálogo de inicio" in prompt and "Doran's Blade (450)" in prompt and "Stealth Ward" not in prompt.split("Catálogo de inicio")[1]
    schema = messages.calls[0]["output_config"]["format"]["schema"]["properties"]["items"]
    assert schema["required"] == ["starting", "build_order", "situational", "skills"]
    assert "items" in messages.calls[0]["output_config"]["format"]["schema"]["required"]
    assert result["items"]["boots"]["name"] == "Mercury's Treads"
    assert result["items"]["situational"][0]["reason"] == "Sustain de Yuumi"


def test_inject_ai_item_set(tmp_path):
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._showing_last_game = False
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._last_scout = {"allies": [{"is_me": True, "champion_name": "Lux"}],
                       "enemies": [{"champion_name": "Zed"}, {"champion_name": "Jinx"}]}
    api._last_plan = {"items": GamePlanService.resolve_items({
        "boots": {"name": "Plated Steelcaps", "reason": "AD"}, "core": ["Liandry's Torment"],
        "situational": [{"name": "Thornmail", "reason": "Sustain"}]})}
    calls = []
    api._lcu = SimpleNamespace(get_champion_id=lambda name: 99,
                               inject_custom_item_set=lambda *args: calls.append(args) or True)
    res = api.inject_ai_item_set()
    assert res["ok"] is True
    champ, champ_id, prefix, title, blocks = calls[0]
    assert (champ, champ_id, prefix) == ("Lux", 99, "IA - Lux") and title == "IA - Lux vs Zed, Jinx"
    assert [b["items"][0]["id"] for b in blocks] == ["3047", "6653", "3075"]

    api._last_plan = {"items": None}
    assert api.inject_ai_item_set()["ok"] is False


# ----------------------------------------------- build completa: inicio, orden de compra y habilidades

def test_resolve_full_build_in_purchase_order():
    items = GamePlanService.resolve_items({
        "starting": ["Doran's Blade", "Health Potion"],
        "build_order": [{"name": "Liandry's Torment", "reason": "quema a los tanques"},
                        {"name": "Mercury's Treads", "reason": "mucho CC"},
                        {"name": "Zhonya's Hourglass", "reason": "esquivar a Zed"}],
        "situational": [{"name": "Thornmail", "reason": "x"}],
        "skills": {"order": "Q > E > W", "reason": "más daño en línea"}})
    assert [i["name"] for i in items["core"]] == ["Liandry's Torment", "Zhonya's Hourglass"]
    assert items["core"][0]["reason"] == "quema a los tanques" and items["core"][0]["gold"] == 3000
    # Las botas van después del primer objeto, como las pidió la IA
    assert items["boots"]["name"] == "Mercury's Treads" and items["boots_after"] == 1
    assert [(i["name"], i["count"]) for i in items["starting"]] == [("Doran's Blade", 1), ("Health Potion", 1)]
    assert items["starting_from_base"] is False
    assert items["skills"] == {"order": "Q > E > W", "reason": "más daño en línea"}


def test_starting_items_with_counts_and_gold_limit():
    resolve = GamePlanService._resolve_starting
    assert [(i["name"], i["count"]) for i in resolve(["2x Health Potion", "Control Ward"])] == \
        [("Health Potion", 2), ("Control Ward", 1)]
    assert resolve(["Doran's Blade", "Doran's Blade"]) is None        # 900 de oro: no cabe en los 500
    assert resolve(["Zhonya's Hourglass"]) is None                    # no es un objeto de inicio
    assert resolve(["Stealth Ward"]) is None                          # el trinket es gratis, no se compra


def test_invalid_answer_falls_back_to_lolalytics():
    base = {"starting": ["Doran's Blade", "Health Potion"], "core": ["Plated Steelcaps", "Liandry's Torment"],
            "skills": ["E", "W", "Q"]}
    items = GamePlanService.resolve_items({
        "starting": ["Zhonya's Hourglass"],
        "build_order": [{"name": "Liandry's Torment", "reason": "x"}],   # sin botas
        "situational": [], "skills": {"order": "Q > Q > R", "reason": ""}}, base)
    assert [i["name"] for i in items["starting"]] == ["Doran's Blade", "Health Potion"] and items["starting_from_base"]
    # Las botas de Lolalytics, donde se suelen comprar (antes del core)
    assert items["boots"]["name"] == "Plated Steelcaps" and items["boots"]["from_base"] and items["boots_after"] == 0
    assert items["skills"] == {"order": "E > W > Q", "reason": "", "from_base": True}


def test_ddragon_classifies_starters_and_support_upgrades():
    from ddragon import DataDragon
    entry = DataDragon._item_entry
    world_atlas = entry({"name": "World Atlas", "gold": {"total": 400, "purchasable": True}, "maps": {"11": True},
                         "tags": ["GoldPer"], "into": ["3866"]})
    upgrade = entry({"name": "Dream Maker", "gold": {"total": 400, "purchasable": True}, "maps": {"11": True},
                     "from": ["3867"]})
    elixir = entry({"name": "Elixir of Iron", "gold": {"total": 500, "purchasable": True}, "maps": {"11": True},
                    "tags": ["Consumable"]})
    boots = entry({"name": "Ionian Boots of Lucidity", "gold": {"total": 900, "purchasable": True},
                   "maps": {"11": True}, "tags": ["Boots"], "from": ["1001"]})
    assert world_atlas["starter"] and not world_atlas["complete"] and world_atlas["gold"] == 400
    assert upgrade["complete"] and not upgrade["starter"]   # la mejora del objeto de support va en el orden de compra
    assert not elixir["starter"]
    assert boots["boots"] and boots["complete"] and not boots["starter"]


def test_inject_full_build_with_start_and_order(tmp_path):
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._showing_last_game = False
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._last_scout = {"allies": [{"is_me": True, "champion_name": "Lux"}], "enemies": [{"champion_name": "Zed"}]}
    api._last_plan = {"items": GamePlanService.resolve_items({
        "starting": ["Control Ward", "2x Health Potion"],
        "build_order": [{"name": "Liandry's Torment", "reason": "a"}, {"name": "Plated Steelcaps", "reason": "b"},
                        {"name": "Zhonya's Hourglass", "reason": "c"}],
        "situational": [{"name": "Thornmail", "reason": "d"}],
        "skills": {"order": "QEW", "reason": ""}})}
    calls = []
    api._lcu = SimpleNamespace(get_champion_id=lambda name: 99,
                               inject_custom_item_set=lambda *args: calls.append(args) or True)
    assert api.inject_ai_item_set()["ok"] is True
    blocks = calls[0][4]
    assert blocks[0]["type"] == "Inicio (IA) · Habilidades Q > E > W"
    assert blocks[0]["items"] == [{"id": "2055", "count": 1}, {"id": "2003", "count": 2}]
    assert blocks[1]["type"] == "Orden de compra (IA)"
    assert [i["id"] for i in blocks[1]["items"]] == ["6653", "3047", "3157"]     # botas entre los dos objetos
    assert blocks[2]["items"] == [{"id": "3075", "count": 1}]


# --------------------------------------------- qué cambió la IA frente a la build habitual de Lolalytics

def test_marks_what_the_ai_changed_from_lolalytics():
    base = {"starting": ["Doran's Blade", "Health Potion"], "core": ["Liandry's Torment", "Plated Steelcaps", "Zhonya's Hourglass"],
            "situational": ["Thornmail"], "skills": ["Q", "E", "W"]}
    items = GamePlanService.resolve_items({
        "starting": ["Control Ward", "Health Potion"],
        "build_order": [{"name": "Zhonya's Hourglass", "reason": "Zed"}, {"name": "Mercury's Treads", "reason": "CC"},
                        {"name": "Thornmail", "reason": "x"}, {"name": "Liandry's Torment", "reason": "y"}],
        "situational": [], "skills": {"order": "Q > W > E", "reason": "r"}}, base)
    changes = {i["name"]: i.get("change") for i in items["core"]}
    assert changes["Zhonya's Hourglass"] == {"kind": "earlier"}          # lo habitual es de segundo
    assert changes["Liandry's Torment"] == {"kind": "later"}
    assert changes["Thornmail"] is None                                  # habitual como siguiente objeto
    assert items["boots"]["change"] == {"kind": "instead", "of": "Plated Steelcaps"}
    assert items["starting_usual"] == "Doran's Blade + Health Potion"
    assert items["skills"]["usual"] == "Q > E > W"


def test_marks_replaced_and_new_items():
    base = {"core": ["Liandry's Torment", "Plated Steelcaps", "Zhonya's Hourglass"], "situational": [], "skills": ["Q", "E", "W"]}
    items = GamePlanService.resolve_items({
        "starting": [], "build_order": [{"name": "Liandry's Torment", "reason": "a"}, {"name": "Plated Steelcaps", "reason": "b"},
                                        {"name": "Thornmail", "reason": "c"}],
        "situational": [], "skills": {"order": "Q > E > W", "reason": ""}}, base)
    assert items["core"][1]["change"] == {"kind": "instead", "of": "Zhonya's Hourglass"}
    assert "change" not in items["core"][0] and "change" not in items["boots"]   # mismo objeto, mismo momento
    assert "usual" not in items["skills"]
    new = GamePlanService.resolve_items({
        "starting": [], "build_order": [{"name": "Liandry's Torment", "reason": "a"}, {"name": "Zhonya's Hourglass", "reason": "b"}],
        "situational": [], "skills": {"order": "QEW", "reason": ""}}, {"core": ["Liandry's Torment"], "situational": []})
    assert new["core"][1]["change"] == {"kind": "new"}


def test_ddragon_keeps_recipes_tags_and_antiheal():
    from ddragon import DataDragon
    orb = DataDragon._item_entry({"name": "Oblivion Orb", "gold": {"total": 800, "purchasable": True}, "maps": {"11": True},
                                  "from": ["1052"], "tags": ["SpellDamage"],
                                  "description": "<stats>...</stats>Dealing magic damage applies <status>Grievous Wounds</status>"})
    thorn = DataDragon._item_entry({"name": "Thornmail", "gold": {"total": 2450, "purchasable": True}, "maps": {"11": True},
                                    "description": "reflect damage and apply 40% Wounds for 3 seconds"})
    assert orb["recipe"] == [1052] and orb["tags"] == ["SpellDamage"] and orb["antiheal"] and thorn["antiheal"]


def _resist_tags(dd):
    """Etiquetas reales de resistencias en los objetos falsos de Data Dragon."""
    dd._data["items"][3111]["tags"] = ["Boots", "SpellBlock", "Tenacity"]
    dd._data["items"][3047]["tags"] = ["Armor", "Boots"]
    dd._data["items"][3075]["tags"] = ["Health", "Armor"]
    dd._data["items"][6653]["tags"] = ["SpellDamage"]
    dd._data["items"][3157]["tags"] = ["Armor", "SpellDamage", "Active"]


def _enemies(*damages):
    return [{"champion": f"C{i}", "damage": d} for i, d in enumerate(damages)]


AI_BUILD = {"build_order": [{"name": "Mercury's Treads", "reason": "CC de Wukong"},
                            {"name": "Liandry's Torment", "reason": "a"}],
            "situational": [{"name": "Zhonya's Hourglass", "reason": "b"}]}


def test_wrong_resist_boots_are_fixed_against_ad_team(fake_ddragon):
    _resist_tags(fake_ddragon)
    fake_ddragon._data["items"][9100] = {"name": "Force of Nature", "purchasable": True, "sr": True, "complete": True,
                                        "gold": 2800, "tags": ["Health", "SpellBlock"]}
    raw = {**AI_BUILD, "situational": [{"name": "Force of Nature", "reason": "contra Wukong"},
                                       {"name": "Zhonya's Hourglass", "reason": "b"}]}
    items = GamePlanService.resolve_items(raw, None, _enemies("ad", "ad", "ad", "ad", "ap"))
    assert items["boots"]["name"] == "Plated Steelcaps"
    assert items["boots"]["change"] == {"kind": "fixed", "of": "Mercury's Treads"}
    assert "4 AD" in items["boots"]["reason"]
    # Solo RM: aviso, pero el objeto se queda (hay campeones que escalan con RM)
    force, zhonya = items["situational"]
    assert force["name"] == "Force of Nature" and "solo 1 (C4)" in force["warning"]
    assert "warning" not in zhonya and "warning" not in items["core"][0]


def test_wrong_resist_boots_are_fixed_against_ap_team(fake_ddragon):
    _resist_tags(fake_ddragon)
    raw = {**AI_BUILD, "build_order": [{"name": "Plated Steelcaps", "reason": "x"}],
           "situational": [{"name": "Thornmail", "reason": "y"}]}
    items = GamePlanService.resolve_items(raw, None, _enemies("ap", "ap", "ap", "tank", "tank"))
    assert items["boots"]["name"] == "Mercury's Treads"
    assert items["situational"][0]["warning"] == "Da armadura y de los rivales AD hay ninguno"


def test_mixed_team_keeps_ai_build(fake_ddragon):
    _resist_tags(fake_ddragon)
    items = GamePlanService.resolve_items(AI_BUILD, None, _enemies("ad", "ad", "ap", "ap", "tank"))
    assert items["boots"]["name"] == "Mercury's Treads" and "change" not in items["boots"]


def test_prompt_lists_enemy_damage_and_resist_marks(fake_ddragon):
    _resist_tags(fake_ddragon)
    assert game_plan.item_marks(3047) == " [armadura]" and game_plan.item_marks(3111) == " [RM]"
    assert game_plan.item_marks(6653) == ""
    fake_ddragon._data["items"][3075]["antiheal"] = True
    assert game_plan.item_marks(3075) == " [armadura, anticuración]"
    ctx = {"phase": "in_game", "patch": "99.1.1", "allies": [], "enemy_positions_known": True,
           "me": {"champion": "Lux", "role": "middle", "damage": "ap", "rank": "r"},
           "enemies": [{"champion": n, "role": "top", "damage": d, "rank": "r"}
                       for n, d in (("Jayce", "ad"), ("Wukong", "ad"), ("Zoe", "ap"), ("Ashe", "ad"), ("Senna", "ad"))],
           "item_catalog": ["Thornmail" + game_plan.item_marks(3075)]}
    prompt = GamePlanService.format_prompt(ctx)
    assert "Tipo de daño de los rivales: 4 AD (Jayce, Wukong, Ashe, Senna), 1 AP (Zoe), 0 tanques." in prompt
    assert "Thornmail [armadura, anticuración]" in prompt
    # La marca copiada por la IA no impide encontrar el objeto
    assert GamePlanService._resolve_item("Thornmail [armadura]")["id"] == 3075
