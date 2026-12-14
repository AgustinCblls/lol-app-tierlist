import pytest

import lolalytics
from lolalytics import LolalyticsClient, LolalyticsUnavailable
from scout import ScoutService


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
