"""Build en vivo: leer la partida del juego, próxima compra, avisos para adelantar situacionales y la API."""
from types import SimpleNamespace

import pytest

import app_gui
from live_build import _damage_split, live_alerts, next_purchase, parse_game
from snapshots import SnapshotStore
from tests.conftest import FAKE_DDRAGON


def item(name, gold, recipe=(), tags=(), boots=False, purchasable=True, antiheal=False, starter=False):
    return {"name": name, "purchasable": purchasable, "sr": True, "complete": gold >= 1000 or bool(recipe),
            "boots": boots, "gold": gold, "starter": starter, "recipe": list(recipe), "tags": list(tags),
            "antiheal": antiheal}


LIVE_ITEMS = {
    "1001": item("Boots", 300, tags=["Boots"]),
    "3158": item("Ionian Boots of Lucidity", 900, [1001], ["Boots"], boots=True),
    "1028": item("Ruby Crystal", 400, tags=["Health"]),
    "3067": item("Kindlegem", 800, [1028], ["Health", "AbilityHaste"]),
    "4642": item("Bandleglass Mirror", 900, tags=["SpellDamage"]),
    "6617": item("Moonstone Renewer", 2200, [3067, 4642], ["Health", "SpellDamage"]),
    "3865": item("World Atlas", 400, tags=["GoldPer"], starter=True),
    "3867": item("Bounty of Worlds", 400, purchasable=False),
    "3870": item("Dream Maker", 400, [3867]),
    "3916": item("Oblivion Orb", 800, tags=["SpellDamage"], antiheal=True),
    "3123": item("Executioner's Calling", 800, tags=["Damage"], antiheal=True),
    "3190": item("Locket of the Iron Solari", 2200, [3067], ["Health", "Armor", "SpellBlock"]),
    "3222": item("Mikael's Blessing", 2300, tags=["Health", "Tenacity"]),
    "3142": item("Youmuu's Ghostblade", 2800, tags=["Damage", "ArmorPenetration"]),
    "6692": item("Eclipse", 2900, tags=["Damage", "SpellVamp"]),
    "3072": item("Bloodthirster", 3400, tags=["Damage", "LifeSteal"]),
    "3089": item("Rabadon's Deathcap", 3600, tags=["SpellDamage"]),
    "3504": item("Ardent Censer", 2200, tags=["SpellDamage", "AttackSpeed"]),
    "2003": item("Health Potion", 50, tags=["Consumable"], starter=True),
}
ID = {v["name"]: int(k) for k, v in LIVE_ITEMS.items()}


@pytest.fixture(autouse=True)
def live_items(fake_ddragon):
    fake_ddragon._set_data({**FAKE_DDRAGON, "items": LIVE_ITEMS})
    return fake_ddragon


def player(riot_id, champ, team, items=(), k=0, d=0, a=0):
    return {"riotId": riot_id, "summonerName": riot_id, "championName": champ,
            "rawChampionName": f"game_character_displayname_{champ}", "team": team,
            "items": [{"itemID": ID[name], "count": count} for name, count in items],
            "scores": {"kills": k, "deaths": d, "assists": a}}


def game_data(gold=1250, mine=(("Kindlegem", 1), ("Health Potion", 2)), zed=(7, 1, 2),
              zed_items=(("Youmuu's Ghostblade", 1),), others=(), time=845):
    return {"activePlayer": {"riotId": "Yo#LA2", "summonerName": "Yo#LA2", "currentGold": gold + 0.6},
            "allPlayers": [player("Yo#LA2", "Lux", "ORDER", mine),
                           player("Aliado#1", "Jinx", "ORDER"),
                           player("Zed#1", "Zed", "CHAOS", zed_items, *zed),
                           player("Soraka#1", "Soraka", "CHAOS", others)],
            "gameData": {"gameTime": time}}


def test_parse_game_finds_me_my_gold_and_the_enemies():
    game = parse_game(game_data())
    assert game["gold"] == 1250 and game["game_time"] == 845
    assert game["me"]["champion"] == "Lux" and game["me"]["items"] == [3067, 2003, 2003]   # 2 pociones
    assert [e["champion"] for e in game["enemies"]] == ["Zed", "Soraka"]
    assert game["enemies"][0]["kills"] == 7
    assert parse_game(None) is None
    assert parse_game({**game_data(), "activePlayer": {}}) is None     # espectador o pantalla de carga


ORDER = [ID["Dream Maker"], ID["Moonstone Renewer"], ID["Ionian Boots of Lucidity"], ID["Locket of the Iron Solari"]]


def test_next_purchase_components_whole_item_and_quest():
    owned = [ID["Kindlegem"], ID["Boots"]]
    partial = next_purchase(ORDER, owned, 1250)
    # Dream Maker se completa con la misión; lo siguiente es Moonstone: 2200 menos el Kindlegem que ya tienes
    assert partial["progress"][0] == {"id": ID["Dream Maker"], "done": False, "quest": True}
    assert partial["target"] == ID["Moonstone Renewer"] and partial["remaining"] == 1400 and partial["missing"] == 150
    assert partial["buy"] == [ID["Bandleglass Mirror"]] and partial["spent"] == 900       # el componente que te alcanza
    whole = next_purchase(ORDER, owned, 1400)
    assert whole["buy"] == [ID["Moonstone Renewer"]] and whole["missing"] == 0
    assert next_purchase(ORDER, owned, 500)["buy"] == []                                    # no te alcanza nada
    # Con la Moonstone hecha, las botas: te faltan 600 porque ya tienes las básicas
    boots = next_purchase(ORDER, [ID["Moonstone Renewer"], ID["Boots"]], 700)
    assert boots["target"] == ID["Ionian Boots of Lucidity"] and boots["remaining"] == 600
    assert boots["buy"] == [ID["Ionian Boots of Lucidity"]] and boots["progress"][1]["done"] is True
    done = next_purchase(ORDER, ORDER, 0)
    assert done["target"] is None and all(p["done"] for p in done["progress"])


CANDIDATES = [ID["Mikael's Blessing"], ID["Locket of the Iron Solari"], ID["Ardent Censer"]]


def test_alerts_fed_enemy_and_healing():
    alerts = live_alerts(parse_game(game_data()), CANDIDATES, "ap")
    fed, heal = alerts
    assert fed["text"] == "Zed va 7/1/2: prioriza armadura." and fed["item"] == ID["Locket of the Iron Solari"]
    # Soraka pasado el minuto 10: anticuración. Ningún candidato la tiene: la más barata para un mago
    assert heal["kind"] == "antiheal" and heal["item"] == ID["Oblivion Orb"] and "Soraka" in heal["text"]


def test_healing_alert_timing_lifesteal_and_already_bought():
    calm = game_data(zed=(1, 1, 0), time=300)
    assert live_alerts(parse_game(calm), CANDIDATES, "ap") == []           # Soraka, pero antes del minuto 10
    vamps = game_data(zed=(1, 1, 0), time=300, zed_items=(("Eclipse", 1),), others=(("Bloodthirster", 1),))
    # Robo de vida en dos objetos: anticuración (y, como todo su daño es físico, también armadura)
    assert [a["kind"] for a in live_alerts(parse_game(vamps), CANDIDATES, "ap")] == ["antiheal", "ad"]
    covered = game_data(zed=(1, 1, 0), mine=(("Oblivion Orb", 1),))
    assert live_alerts(parse_game(covered), CANDIDATES, "ap") == []          # ya tienes anticuración


def test_damage_share_alert():
    ap_team = game_data(zed=(1, 1, 0), time=300, zed_items=(("Rabadon's Deathcap", 1),), others=(("Ardent Censer", 1),))
    alert = live_alerts(parse_game(ap_team), CANDIDATES, "ap")[0]
    assert alert["kind"] == "ap" and alert["text"] == "El 100% del oro ofensivo identificado es de perfil mágico: ponte resistencia mágica."
    assert alert["item"] == ID["Locket of the Iron Solari"]
    covered = game_data(zed=(1, 1, 0), time=300, zed_items=(("Rabadon's Deathcap", 1),),
                        others=(("Ardent Censer", 1),), mine=(("Locket of the Iron Solari", 1),))
    assert live_alerts(parse_game(covered), CANDIDATES, "ap") == []
    assert _damage_split([ID["Ardent Censer"]]) == (0, 2200)    # objeto de support: cuenta como mágico


def make_api(tmp_path, data, plan_items=None, other_game=False):
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._showing_last_game = False
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    scout = {"status": "in_game", "enemies": [{"champion_id": 238}],
             "allies": [{"is_me": True, "champion_id": 99, "champion_name": "Lux", "assigned_position": "middle"}]}
    api._last_scout = scout
    if plan_items is not None:
        key = "1,2,3,4,5,6,7,8,9,10" if other_game else api._game_key(scout)
        api._game_snapshot.save({**scout, "game_key": key, "game_plan": {"status": "ok", "items": plan_items}})
    api._scout = SimpleNamespace(live_game_data=lambda: data)
    roles = []
    api._lolalytics = SimpleNamespace(get_champion_build=lambda champ, lane=None: roles.append(lane) or {
        "most_popular": {"items": {"core": [{"name": "Moonstone Renewer"}, {"name": "Ionian Boots of Lucidity"}],
                                   "situational": [{"name": "Locket of the Iron Solari"}]}}})
    return api, roles


def view(name):
    return {"id": ID[name], "name": name}


def test_live_build_api_follows_the_ai_build(tmp_path):
    plan = {"core": [view("Moonstone Renewer"), view("Locket of the Iron Solari")],
            "boots": view("Ionian Boots of Lucidity"), "boots_after": 1, "situational": [view("Mikael's Blessing")]}
    api, roles = make_api(tmp_path, game_data(), plan)
    live = api.get_live_build()
    assert live["status"] == "ok" and live["source"] == "ia" and live["gold"] == 1250 and roles == ["middle"]
    assert [p["name"] for p in live["next"]["progress"]] == ["Moonstone Renewer", "Ionian Boots of Lucidity",
                                                             "Locket of the Iron Solari"]
    assert live["next"]["target"]["name"] == "Moonstone Renewer"
    assert live["next"]["buy"][0]["name"] == "Bandleglass Mirror" and live["next"]["buy"][0]["icon"].endswith("4642.png")
    assert live["alerts"][0]["item"]["name"] == "Locket of the Iron Solari"


def test_live_build_api_without_ai_build_or_game(tmp_path):
    api, _ = make_api(tmp_path, game_data())
    live = api.get_live_build()
    assert live["source"] == "lolalytics" and live["next"]["target"]["name"] == "Moonstone Renewer"
    # La build de la IA de otra partida no se usa nunca
    other, _ = make_api(tmp_path, game_data(), {"core": [view("Rabadon's Deathcap")]}, other_game=True)
    assert other.get_live_build()["source"] == "lolalytics"
    no_game, _ = make_api(tmp_path, None)
    assert no_game.get_live_build() == {"status": "idle"}
    api._showing_last_game = True
    assert api.get_live_build() == {"status": "idle"}


def test_dorans_blade_does_not_trigger_antiheal_at_minute_zero(fake_ddragon):
    fake_ddragon._data["items"][1055] = {
        "name": "Doran's Blade", "purchasable": True, "sr": True, "complete": False,
        "boots": False, "gold": 450, "starter": True, "recipe": [], "tags": ["Damage", "Health", "LifeSteal"],
        "antiheal": False,
    }
    raw = {
        "activePlayer": {"riotId": "Yo#LA2", "summonerName": "Yo#LA2", "currentGold": 500},
        "allPlayers": [
            player("Yo#LA2", "Lux", "ORDER"),
            {"riotId": "Top#1", "summonerName": "Top#1", "championName": "Zed", "rawChampionName": "game_character_displayname_Zed",
             "team": "CHAOS", "items": [{"itemID": 1055, "count": 1}], "scores": {"kills": 0, "deaths": 0, "assists": 0}},
            {"riotId": "Adc#1", "summonerName": "Adc#1", "championName": "Jinx", "rawChampionName": "game_character_displayname_Jinx",
             "team": "CHAOS", "items": [{"itemID": 1055, "count": 1}], "scores": {"kills": 0, "deaths": 0, "assists": 0}},
        ],
        "gameData": {"gameTime": 45},
    }
    assert live_alerts(parse_game(raw), CANDIDATES, "ap") == []


def test_next_purchase_handles_tear_evolution_other_boots_magical_footwear_and_6_slots(fake_ddragon):
    # Añadimos Manamune (3004) -> Muramana (3042), Plated Steelcaps (3047) y Magical Footwear (2422)
    fake_ddragon._data["items"][3004] = item("Manamune", 2900, [], ["Damage"])
    fake_ddragon._data["items"][3042] = item("Muramana", 2900, [], ["Damage"])
    fake_ddragon._data["items"][3047] = item("Plated Steelcaps", 1200, [1001], ["Armor", "Boots"], boots=True)
    fake_ddragon._data["items"][2422] = {"name": "Slightly Magical Footwear", "purchasable": False, "sr": True,
                                         "complete": False, "boots": False, "gold": 300, "starter": False,
                                         "recipe": [], "tags": ["Boots"], "antiheal": False}
    fake_ddragon._data["items"][3340] = {"name": "Stealth Ward", "purchasable": True, "sr": True,
                                         "complete": False, "boots": False, "gold": 0, "starter": False,
                                         "recipe": [], "tags": ["Trinket"], "antiheal": False}

    # Muramana satisface Manamune, y Steelcaps compradas in-game satisfacen el slot de Ionian Boots
    order = [3004, ID["Ionian Boots of Lucidity"], ID["Moonstone Renewer"]]
    res = next_purchase(order, [3042, 3047], 0)
    assert res["progress"][0]["done"] is True and res["progress"][1]["done"] is True
    assert res["target"] == ID["Moonstone Renewer"]

    # Slightly Magical Footwear descuenta los 300g de Boots básicas al mejorar botas
    res_boot = next_purchase([ID["Ionian Boots of Lucidity"]], [2422], 600)
    assert res_boot["remaining"] == 600 and res_boot["buy"] == [ID["Ionian Boots of Lucidity"]]

    # Con 6 objetos en inventario (+ trinket que no ocupa hueco): no recomienda comprar componente nuevo sin hueco
    full_inv = [3042, 3047, ID["Locket of the Iron Solari"], ID["Mikael's Blessing"], ID["Ardent Censer"],
                ID["Health Potion"], ID["Health Potion"], 3340]
    blocked = next_purchase([ID["Moonstone Renewer"]], full_inv, 1000)
    assert blocked["buy"] == []
    # Pero si ya tienes Kindlegem dentro de esos 6 huecos, sí puedes mejorarlo/completar Moonstone (libera hueco)
    upgradable = [3042, 3047, ID["Locket of the Iron Solari"], ID["Mikael's Blessing"], ID["Kindlegem"],
                  ID["Health Potion"], 3340]
    can_finish = next_purchase([ID["Moonstone Renewer"]], upgradable, 1400)
    assert can_finish["buy"] == [ID["Moonstone Renewer"]]


def test_parse_game_prefers_exact_riot_id_over_shared_game_name():
    raw = {
        "activePlayer": {"riotId": "Alex#EUW", "riotIdGameName": "Alex", "currentGold": 500},
        "allPlayers": [
            {"riotId": "Alex#NA1", "riotIdGameName": "Alex", "championName": "Zed",
             "rawChampionName": "game_character_displayname_Zed", "team": "CHAOS", "items": [], "scores": {}},
            {"riotId": "Alex#EUW", "riotIdGameName": "Alex", "championName": "Lux",
             "rawChampionName": "game_character_displayname_Lux", "team": "ORDER", "items": [], "scores": {}},
        ],
        "gameData": {"gameTime": 100},
    }
    g = parse_game(raw)
    assert g["me"]["champion"] == "Lux" and [e["champion"] for e in g["enemies"]] == ["Zed"]
