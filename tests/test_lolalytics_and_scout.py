from types import SimpleNamespace

import pytest
import requests

import lolalytics
from lolalytics import LolalyticsClient, LolalyticsUnavailable
from scout import ScoutService, game_variant, normalize_game_mode


class FakeResponse:
    status_code = 200
    text = "<html><body>Pagina sin datos</body></html>"

    def raise_for_status(self):
        pass


def test_tierlist_raises_when_format_changes(monkeypatch):
    client = LolalyticsClient()
    monkeypatch.setattr(client.session, "get", lambda *a, **k: FakeResponse())
    with pytest.raises(LolalyticsUnavailable):
        client.get_tierlist("top")


def tier(lanes_pr):
    """Tier lists falsas por línea: {lane: {champ: pickrate}}."""
    def get_tierlist(lane="all", tier="emerald_plus"):
        return {"champions": [{"name": n, "rank": 1, "pickrate": pr} for n, pr in lanes_pr.get(lane, {}).items()]}
    return get_tierlist


def test_viable_roles_from_lane_tierlists(monkeypatch):
    client = LolalyticsClient()
    monkeypatch.setattr(client, "get_tierlist", tier({
        "middle": {"Lux": 4.0}, "support": {"Lux": 6.5}, "bottom": {"Lux": 0.3}, "top": {"Zed": 2.0},
    }))
    assert client.get_champion_viable_roles("Lux") == ["support", "middle"]
    assert client.get_champion_viable_roles("Jinx") == ["default"]


def test_viable_roles_fallback_without_network(monkeypatch):
    client = LolalyticsClient()

    def boom(*a, **k):
        raise LolalyticsUnavailable("sin red")

    monkeypatch.setattr(client, "get_tierlist", boom)
    assert client.get_champion_viable_roles("Lux") == lolalytics.FALLBACK_CHAMPION_ROLES["lux"]


def test_lolalytics_results_are_cached(monkeypatch):
    client = LolalyticsClient()
    calls = []

    def fetch(champ, slug, lane, tier):
        calls.append(lane)
        return {"champion": champ, "lane": lane}

    monkeypatch.setattr(client, "_fetch_champion_build", fetch)
    client.get_champion_build("Lux", "mid")
    client.get_champion_build("Lux", "middle")
    assert calls == ["middle"]


def test_scout_roster_keeps_order_and_splits_teams(monkeypatch):
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    monkeypatch.setattr(scout, "scout_puuid",
                        lambda puuid, summoner_name=None, assigned_position="": {"name": summoner_name, "puuid": puuid,
                                                                                 "badges": []})
    entries = [{"name": f"p{i}", "puuid": f"id{i}", "position": "", "champion_name": "Lux", "champion_id": 99,
                "is_me": i == 0, "is_ally": i % 2 == 0} for i in range(6)]
    allies, enemies = scout._scout_roster(entries)
    assert [p["name"] for p in allies] == ["p0", "p2", "p4"]
    assert [p["name"] for p in enemies] == ["p1", "p3", "p5"]
    assert allies[0]["is_me"] is True


def test_scout_entry_without_puuid_gets_empty_profile(monkeypatch):
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    monkeypatch.setattr(scout, "resolve_summoner_puuid", lambda name: None)
    p = scout._scout_entry({"name": "Nadie#1", "puuid": "", "position": "top", "champion_name": "Zed",
                            "champion_id": 238, "is_me": False, "is_ally": False})
    assert p["name"] == "Nadie#1" and p["rank"]["tier"] == "UNRANKED" and p["champion_name"] == "Zed"


def test_qwik_resolve_does_not_corrupt_short_strings_or_negative_indices(monkeypatch):
    import json
    # Construimos un pool Qwik grande (>1200 entradas) donde "Vi" (base36 = 1134) y "Q" (26) y "-1"
    # antes se resolvían recursivamente como índices en objs y se corrompían.
    objs = ["BASURA"] * 1200
    objs[1] = {"1055": "2", "3157": "3"}        # item_names
    objs[2] = "Vi"                              # base36("Vi") == 1134 < 1200 -> antes devolvía "BASURA"!
    objs[3] = "Zhonya's Hourglass"
    objs[4] = {"8229": "5"}                     # rune_names
    objs[5] = "Q"                               # base36("Q") == 26 < 1200 -> antes devolvía "BASURA"!
    objs[6] = {"4": "7"}                        # spell_names
    objs[7] = "Flash"
    objs[8] = {"items": "1", "runes": "4", "spells": "6", "champions": "9"}
    objs[9] = {}
    objs[10] = {"skillpriority": "b", "runes": "c", "items": "h", "sums": "m", "wr": "o", "n": "p"}
    objs[11] = {"id": "u", "wr": "o", "n": "p"}  # b = 11
    objs[12] = {"set": "d"}                     # c = 12
    objs[13] = {"pri": "e", "sec": "f", "mod": "g"}  # d = 13
    objs[14] = ["q"]                            # e = 14 -> 8229
    objs[15] = []                               # f = 15
    objs[16] = []                               # g = 16
    objs[17] = {"start": "i", "core": "k"}      # h = 17
    objs[18] = {"set": "j"}                     # i = 18
    objs[19] = ["r"]                            # j = 19 -> 1055
    objs[20] = {"set": "l"}                     # k = 20
    objs[21] = ["s"]                            # l = 21 -> 3157
    objs[22] = {"ids": "n"}                     # m = 22
    objs[23] = ["t"]                            # n = 23 -> 4
    objs[24] = 52.3                             # o = 24
    objs[25] = 1000                             # p = 25
    objs[26] = 8229                             # q = 26 (justo la posición de base36("Q")!)
    objs[27] = 1055                             # r = 27
    objs[28] = 3157                             # s = 28
    objs[29] = 4                                # t = 29
    objs[30] = "QWE"                            # u = 30
    objs[-1] = "ULTIMO_ELEMENTO"
    objs[1]["-1"] = "-1"                        # índice negativo literal no debe leer objs[-1]

    html = f'<html><script type="qwik/json">{json.dumps({"objs": objs})}</script></html>'
    client = LolalyticsClient()
    monkeypatch.setattr(client.session, "get",
                        lambda *a, **k: type("R", (), {"status_code": 200, "text": html, "raise_for_status": lambda s: None})())
    data = client._fetch_champion_build("Lux", "lux", "middle", "emerald_plus")
    pop = data["most_popular"]
    assert pop["items"]["starting"][0]["name"] == "Vi"
    assert pop["runes"]["primary_runes"][0]["name"] == "Q"
    assert pop["skills"]["priority"] == "QWE"


def test_lolalytics_cached_singleflight_deduplicates_concurrent_requests():
    import threading
    import time

    client = LolalyticsClient()
    calls = []
    barrier = threading.Barrier(5)

    def slow_loader():
        calls.append(1)
        time.sleep(0.08)
        return {"ok": True}

    results = []

    def worker():
        barrier.wait()
        results.append(client._cached("tierlist:top:emerald_plus", slow_loader))

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(calls) == 1
    assert results == [{"ok": True}] * 5


def test_scout_aram_mode_skips_lane_inference_and_propagates_game_mode(monkeypatch):
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: [])
    monkeypatch.setattr(scout.lcu, "request", lambda method, ep, **kw: {
        "phase": "InProgress",
        "gameData": {
            "gameId": 555,
            "queue": {"gameMode": "ARAM"},
            "teamOne": [
                {"puuid": "p1", "championId": 99, "summonerName": "Me", "selectedPosition": ""},
                {"puuid": "p2", "championId": 222, "summonerName": "Ally2", "selectedPosition": ""},
            ],
            "teamTwo": [
                {"puuid": "e1", "championId": 238, "summonerName": "Enemy1", "selectedPosition": ""},
            ],
        },
    })
    entries, game_id = scout._resolve_in_game_roster({"puuid": "p1"})
    assert game_id == 555
    assert scout._last_game_mode == "ARAM"
    assert all(e["position"] == "" and not e.get("position_inferred") for e in entries)
    res = scout._build_in_game_result([], [])
    assert res["game_mode"] == "ARAM"


def test_scout_profile_cache_never_leaks_previous_support_role_into_aram():
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    # Simulamos que en la partida anterior jugaste Support y tu PUUID quedó cacheado
    scout._profile_cache.set("lcu:p1", {"name": "Yo#LAS", "assigned_position": "support", "badges": []})
    # En ARAM la posición llega vacía: no debe heredar "support"
    aram_profile = scout.scout_puuid("p1", summoner_name="Yo#LAS", assigned_position="", puuid_source="lcu")
    assert aram_profile["assigned_position"] == ""


def test_scout_aram_champ_select_detects_aram_via_bench(monkeypatch):
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    monkeypatch.setattr(scout, "_scout_roster", lambda entries: (
        [{"name": "Yo", "assigned_position": entries[0]["position"], "champion_name": "Lux", "is_me": True}], []
    ))
    session = {
        "localPlayerCellId": 0,
        "benchEnabled": True,
        "myTeam": [{"cellId": 0, "championId": 99, "assignedPosition": "utility", "puuid": "p123456"}],
        "theirTeam": [],
        "actions": [],
    }
    res = scout._build_champ_select_result(session)
    assert res["game_mode"] == "ARAM"
    assert res["allies"][0]["assigned_position"] == ""


def test_aram_variants_are_recognized_by_map_and_queue_not_only_by_mode_name():
    """ARAM: Mayhem y otras colas del Abismo no llegan con el modo «ARAM»: se reconocen por el mapa y la cola."""
    assert normalize_game_mode("OTRO", 12) == "ARAM"                  # mapa del Abismo de los Lamentos
    assert normalize_game_mode("OTRO", None, 2400) == "ARAM"          # cola de ARAM: Mayhem
    assert normalize_game_mode("aram") == "ARAM" and normalize_game_mode("", "12") == "ARAM"
    assert normalize_game_mode("CLASSIC", 11, 420) == "CLASSIC" and normalize_game_mode("cherry", 30) == "CHERRY"
    assert normalize_game_mode() == ""
    assert game_variant(2400) == "MAYHEM" and game_variant("2400") == "MAYHEM"
    assert game_variant(450) == "" and game_variant(None) == ""


def test_scout_mayhem_skips_lane_inference_and_marks_the_variant(monkeypatch):
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: [])
    monkeypatch.setattr(scout.lcu, "request", lambda method, ep, **kw: {
        "phase": "InProgress",
        "gameData": {
            "gameId": 556,
            "queue": {"gameMode": "OTRO", "id": 2400, "mapId": 12},
            "map": {"id": 12},
            "teamOne": [{"puuid": "p1", "championId": 17, "summonerName": "Me", "selectedPosition": ""},
                        {"puuid": "p2", "championId": 222, "summonerName": "Ally2", "selectedPosition": ""}],
            "teamTwo": [{"puuid": "e1", "championId": 238, "summonerName": "Enemy1", "selectedPosition": ""}],
        },
    })
    entries, game_id = scout._resolve_in_game_roster({"puuid": "p1"})
    assert game_id == 556 and scout._last_game_mode == "ARAM"
    # Sin carriles deducidos: Teemo ya no queda como «support»
    assert all(e["position"] == "" and not e.get("position_inferred") for e in entries)
    res = scout._build_in_game_result([], [])
    assert res["game_mode"] == "ARAM" and res["game_variant"] == "MAYHEM"


def test_scout_live_client_confirms_aram_by_the_game_map(monkeypatch):
    """Si el cliente no dice el mapa ni la cola, el juego (puerto 2999) lo confirma con mapNumber."""
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    players = [{"name": "Me", "champion_id": 17, "champion_name": "Teemo", "position": "", "is_me": True, "is_ally": True},
               {"name": "Rival", "champion_id": 238, "champion_name": "Zed", "position": "", "is_me": False,
                "is_ally": False}]
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: [dict(p) for p in players])
    monkeypatch.setattr(scout.lcu, "request", lambda method, ep, **kw: {"gameData": {"gameId": 9, "queue": {"gameMode": "OTRO"}}})
    stats = {"gameMode": "OTRO", "mapNumber": 12}
    monkeypatch.setattr(scout._live_session, "get",
                        lambda url, timeout=None: SimpleNamespace(status_code=200, json=lambda: stats))
    entries, game_id = scout._resolve_in_game_roster({"puuid": "p1"})
    assert game_id == 9 and scout._last_game_mode == "ARAM"
    assert all(e["position"] == "" and not e.get("position_inferred") for e in entries)
    stats["mapNumber"] = 11                                   # en la Grieta sigue siendo el modo que informa
    assert scout._live_game_mode() == "OTRO"


def test_aram_build_reads_the_lolalytics_aram_page():
    client = LolalyticsClient.__new__(LolalyticsClient)
    client.BASE_URL = "https://lolalytics.com/lol"
    urls = []

    def get(url, params=None, timeout=None):
        urls.append((url, params))
        raise requests.ConnectionError("sin red en los tests")
    client.session = SimpleNamespace(get=get)
    with pytest.raises(requests.ConnectionError):
        client._fetch_champion_build("Lux", "lux", None, "emerald_plus", aram=True)
    with pytest.raises(requests.ConnectionError):
        client._fetch_champion_build("Lux", "lux", "support", "emerald_plus")
    assert urls == [("https://lolalytics.com/lol/lux/aram/build/", {}),
                    ("https://lolalytics.com/lol/lux/build/", {"lane": "support"})]


# Selección: el jungla rival eligió primero y el mid después (el cliente no dice sus líneas)
CHAMP_NAMES = {99: "Lux", 64: "Lee Sin", 103: "Ahri"}
LANE_PICKRATES = {"jungle": {"Lee Sin": 12.0, "Ahri": 0.05}, "middle": {"Ahri": 9.0, "Lux": 4.0, "Lee Sin": 0.1}}


def champ_select_banners(monkeypatch, my_champion_id, enemy_ids, role="middle"):
    import scout as scout_module
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    scout._lane_pickrates = LANE_PICKRATES
    monkeypatch.setattr(scout.lcu, "get_champion_name", lambda cid: CHAMP_NAMES.get(cid))
    monkeypatch.setattr(scout.lcu, "request", lambda method, ep, **kw: {
        "gameData": {"queue": {"gameMode": "CLASSIC", "id": 420, "mapId": 11}, "map": {"id": 11}}})
    monkeypatch.setattr(scout, "_scout_roster", lambda entries: ([
        {"name": "Yo", "assigned_position": entries[0]["position"], "champion_name": entries[0]["champion_name"],
         "is_me": True}], []))
    calls, cached = [], {}

    def analysis(me, enemy, lane):
        calls.append(("matchup", me, enemy, lane))
        return cached.setdefault(enemy, {"my_champion": me, "enemy_champion": enemy, "winrate": 51.0})
    monkeypatch.setattr(scout.lolalytics, "get_matchup_analysis", analysis)
    monkeypatch.setattr(scout, "_counter_suggestions", lambda enemy, lane: calls.append(("counters", enemy, lane)) or [])
    monkeypatch.setattr(scout_module, "calculate_team_balance", lambda allies, enemies: {})
    session = {"localPlayerCellId": 0, "actions": [],
               "myTeam": [{"cellId": 0, "championId": my_champion_id, "assignedPosition": role, "puuid": "p123456"}],
               "theirTeam": [{"cellId": 5 + i, "championId": cid} for i, cid in enumerate(enemy_ids)]}
    return scout, scout._build_champ_select_result(session), calls, cached


def test_champ_select_banner_faces_the_lane_rival_not_the_first_enemy_pick(monkeypatch):
    _, res, calls, cached = champ_select_banners(monkeypatch, 99, [64, 103])
    assert calls == [("matchup", "Lux", "Ahri", "middle")]          # antes: contra Lee Sin, el primero que eligió
    assert res["direct_matchup"]["enemy_champion"] == "Ahri" and res["direct_matchup"]["rival_inferred"] is True
    assert "rival_inferred" not in cached["Ahri"]                     # no se toca el análisis de la caché
    assert res["counter_suggestions"] is None

    # Sin campeón elegido: los counters son los de tu rival de línea
    _, res, calls, _ = champ_select_banners(monkeypatch, 0, [64, 103])
    assert calls == [("counters", "Ahri", "middle")] and res["direct_matchup"] is None
    assert res["counter_suggestions"]["enemy_champion"] == "Ahri" and res["counter_suggestions"]["rival_inferred"]


def test_champ_select_banner_waits_for_the_lane_rival_and_needs_a_role(monkeypatch):
    # Solo eligió el jungla: tu rival de línea todavía no eligió, así que no hay banner
    _, res, calls, _ = champ_select_banners(monkeypatch, 99, [64])
    assert calls == [] and res["direct_matchup"] is None and res["counter_suggestions"] is None
    assert [e["champion_name"] for e in res["enemies"]] == ["Lee Sin"]
    # Sin rol (a ciegas o personalizada), tampoco: no se sabe cuál es tu línea
    _, res, calls, _ = champ_select_banners(monkeypatch, 99, [64, 103], role="")
    assert calls == [] and res["direct_matchup"] is None and res["counter_suggestions"] is None


def test_in_game_banner_marks_a_deduced_lane_rival(monkeypatch):
    scout, _, calls, _ = champ_select_banners(monkeypatch, 99, [])
    me = {"is_me": True, "assigned_position": "middle", "champion_name": "Lux"}
    rival = {"assigned_position": "middle", "champion_name": "Ahri", "position_inferred": True}
    assert scout._build_in_game_result([me], [rival])["direct_matchup"]["rival_inferred"] is True
    confirmed = scout._build_in_game_result([me], [{**rival, "position_inferred": False}])
    assert confirmed["direct_matchup"]["rival_inferred"] is False and confirmed["direct_matchup"]["enemy_champion"] == "Ahri"
