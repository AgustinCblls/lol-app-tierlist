from types import SimpleNamespace

from lolalytics import LolalyticsClient
from riot_api import RiotAPIClient
from scout import ScoutService

ME = {"puuid": "lcu-me", "gameName": "Yo", "tagLine": "LAS"}


class FakeRiot:
    """Riot API simulada: espectador con 10 jugadores y account-v1 por Riot ID."""
    def __init__(self):
        self.key_invalid = False
        self.platform, self.region = "la2", "americas"
        self.calls = []

    def set_platform(self, platform):
        self.platform = platform

    def get_account_by_riot_id(self, game_name, tag):
        self.calls.append(("account", game_name, tag))
        return {"puuid": f"riot-{game_name}"}

    def get_active_game_by_puuid(self, puuid):
        self.calls.append(("spectator", puuid))
        if puuid != "riot-Yo":
            return None
        champs = [99, 238, 54, 62, 222, 1, 2, 3, 4, 5]
        return {"gameId": 777, "participants": [
            {"puuid": "riot-Yo" if i == 0 else f"riot-p{i}", "riotId": "Yo#LAS" if i == 0 else f"P{i}#LAS",
             "championId": c, "teamId": 100 if i < 5 else 200} for i, c in enumerate(champs)]}


def make_scout(monkeypatch, riot=None):
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    scout.riot_api = riot
    scout._platform_ready = True
    scout._lane_pickrates = {}  # sin red: la deducción de posiciones usa pickrate 0
    monkeypatch.setattr(scout.lcu, "request", lambda *a, **k: None)
    return scout


def test_spectator_first_with_positions_from_game(monkeypatch):
    scout = make_scout(monkeypatch, FakeRiot())
    live = [{"name": "Yo#LAS", "puuid": "lcu-me", "position": "jungle", "champion_name": "Lux", "champion_id": 99,
             "is_me": True, "is_ally": True},
            {"name": "P5#LAS", "puuid": "", "position": "middle", "champion_name": "X", "champion_id": 1,
             "is_me": False, "is_ally": False}]
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: live)
    entries, game_id = scout._resolve_in_game_roster(ME)
    assert game_id == 777 and len(entries) == 10
    me = next(e for e in entries if e["is_me"])
    assert me["puuid"] == "riot-Yo" and me["position"] == "jungle"
    assert next(e for e in entries if e["champion_id"] == 1)["position"] == "middle"
    assert sum(e["is_ally"] for e in entries) == 5
    # Cada jugador ya trae su PUUID: no hace falta buscarlo por nombre
    assert all(e["puuid"] for e in entries)


def test_invalid_key_falls_back_to_local_client(monkeypatch):
    riot = FakeRiot()
    riot.key_invalid = True
    scout = make_scout(monkeypatch, riot)
    live = [{"name": "Yo#LAS", "puuid": "lcu-me", "position": "top", "champion_name": "Lux", "champion_id": 99,
             "is_me": True, "is_ally": True}]
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: live)
    entries, _ = scout._resolve_in_game_roster(ME)
    assert entries == live
    assert not any(c[0] == "spectator" for c in riot.calls)


def test_no_key_uses_local_client(monkeypatch):
    scout = make_scout(monkeypatch, None)
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: [])
    monkeypatch.setattr(scout, "_roster_from_gameflow", lambda puuid: ([{"name": "g", "position": "top"}], 5))
    assert scout._resolve_in_game_roster(ME) == ([{"name": "g", "position": "top"}], 5)


def test_resolve_puuid_prefers_riot_account(monkeypatch):
    riot = FakeRiot()
    scout = make_scout(monkeypatch, riot)
    lcu_calls = []
    monkeypatch.setattr(scout.lcu, "request", lambda *a, **k: lcu_calls.append(a) or None)
    assert scout.resolve_summoner_puuid("Alguien#LAS") == "riot-Alguien"
    assert lcu_calls == []


def test_set_api_key_resets_state():
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    assert scout.riot_api is None and scout.riot_status()["configured"] is False
    scout.set_api_key("RGAPI-test")
    assert isinstance(scout.riot_api, RiotAPIClient)
    scout.set_api_key("")
    assert scout.riot_api is None


def test_riot_client_marks_key_invalid_on_403(monkeypatch):
    client = RiotAPIClient(api_key="RGAPI-expired")
    monkeypatch.setattr(client.session, "get",
                        lambda *a, **k: SimpleNamespace(status_code=403, headers={}, json=lambda: {}))
    assert client.validate() is False and client.key_invalid is True
    monkeypatch.setattr(client.session, "get",
                        lambda *a, **k: SimpleNamespace(status_code=200, headers={}, json=lambda: {"id": "LA2"}))
    assert client.validate() is True and client.key_invalid is False


def test_tagless_names_are_never_looked_up(monkeypatch):
    scout = make_scout(monkeypatch, FakeRiot())
    calls = []
    monkeypatch.setattr(scout.lcu, "request", lambda *a, **k: calls.append(a) or {"puuid": "cuenta-ajena"})
    assert scout.resolve_summoner_puuid("Invocador") is None
    assert scout.resolve_summoner_puuid("") is None
    assert calls == [] and scout.riot_api.calls == []


def test_bots_and_nameless_players_get_empty_profiles(monkeypatch):
    scout = make_scout(monkeypatch, None)
    monkeypatch.setattr(scout, "scout_puuid", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no debe buscar")))
    bot = scout._scout_entry({"name": "", "puuid": "", "position": "support", "champion_name": "Nami",
                              "champion_id": 267, "is_me": False, "is_ally": False, "is_bot": True})
    assert bot["name"] == "Nami (Bot)" and bot["has_data"] is False and bot["badges"] == ["[i] BOT"]
    hidden = scout._scout_entry({"name": "", "puuid": "", "position": "", "champion_name": "Zed",
                                 "champion_id": 238, "is_me": False, "is_ally": False})
    assert hidden["name"] == "Jugador sin nombre" and hidden["has_data"] is False


def test_riot_validate_returns_none_offline_and_preserves_status(monkeypatch):
    client = RiotAPIClient(api_key="RGAPI-test")
    monkeypatch.setattr(client.session, "get",
                        lambda *a, **k: SimpleNamespace(status_code=503, headers={}, json=lambda: {}))
    assert client.validate() is None
    scout = make_scout(monkeypatch, client)
    assert scout.riot_status(validate=True)["valid"] is None

    # Si antes fue rechazada (403) y ahora hay 503, sigue devolviendo None sin marcarla válida
    client.key_invalid = True
    assert client.validate() is None
    assert client.key_invalid is True


def test_scout_puuid_respects_lcu_vs_riot_scope(monkeypatch):
    riot = FakeRiot()
    riot.get_league_entries_by_puuid = lambda p: riot.calls.append(("league", p)) or [
        {"queueType": "RANKED_SOLO_5x5", "tier": "EMERALD", "rank": "II", "leaguePoints": 50, "wins": 10, "losses": 5}]
    riot.get_recent_matches = lambda p, count=10: riot.calls.append(("matches", p)) or []
    scout = make_scout(monkeypatch, riot)
    lcu_endpoints = []
    monkeypatch.setattr(scout.lcu, "request", lambda m, ep, **k: lcu_endpoints.append(ep) or None)

    # PUUID de origen 'riot': nunca lo manda a /lol-ranked ni /lol-match-history del LCU
    prof = scout.scout_puuid("riot-p1", summoner_name="P1#LAS", assigned_position="top", puuid_source="riot")
    assert prof["rank"]["tier"] == "EMERALD"
    assert not any("riot-p1" in ep for ep in lcu_endpoints)

    # PUUID de origen 'lcu': nunca lo manda directamente a Riot API; traduce primero por account-v1
    riot.calls.clear()
    prof2 = scout.scout_puuid("lcu-xyz", summoner_name="Otro#LAS", assigned_position="mid", puuid_source="lcu")
    assert prof2["rank"]["tier"] == "EMERALD"
    assert ("account", "Otro", "LAS") in riot.calls
    assert ("league", "riot-Otro") in riot.calls
    assert not any(c[1] == "lcu-xyz" for c in riot.calls)


def test_live_client_decodes_unicode_active_player_name(monkeypatch):
    scout = make_scout(monkeypatch, None)
    players = [
        {"riotId": "Rival#LAS", "championName": "Zed", "rawChampionName": "game_character_displayname_Zed",
         "team": "ORDER", "position": "MIDDLE", "summonerSpells": {}},
        {"riotId": "Sofía#LAS", "championName": "Lux", "rawChampionName": "game_character_displayname_Lux",
         "team": "CHAOS", "position": "MIDDLE", "summonerSpells": {}},
    ]

    def fake_get(url, timeout=1):
        if url.endswith("/playerlist"):
            return SimpleNamespace(status_code=200, json=lambda: players)
        if url.endswith("/activeplayername"):
            # El juego suele devolver escapes Unicode JSON (\u00ed)
            return SimpleNamespace(status_code=200, text='"Sof\\u00eda#LAS"', json=lambda: "Sofía#LAS")
        return SimpleNamespace(status_code=404)

    monkeypatch.setattr(scout._live_session, "get", fake_get)
    entries = scout._roster_from_live_client("lcu-me")
    me = next(e for e in entries if e["is_me"])
    enemy = next(e for e in entries if not e["is_me"])
    assert me["name"] == "Sofía#LAS" and me["is_ally"] is True and enemy["is_ally"] is False


def test_refresh_positions_clears_inferred_when_prediction_was_right(monkeypatch):
    scout = make_scout(monkeypatch, None)
    # Ya dedujimos bien (Lux mid, Zed mid), pero siguen marcados position_inferred=True
    data = {
        "status": "in_game",
        "allies": [{"champion_id": 99, "champion_name": "Lux", "assigned_position": "middle", "position_inferred": False}],
        "enemies": [{"champion_id": 238, "champion_name": "Zed", "assigned_position": "middle", "position_inferred": True}],
    }
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda _: [
        {"champion_id": 99, "position": "middle", "is_ally": True},
        {"champion_id": 238, "position": "middle", "is_ally": False},
    ])
    refreshed = scout._refresh_positions(data)
    assert refreshed is not None
    assert refreshed["enemies"][0]["assigned_position"] == "middle"
    assert refreshed["enemies"][0]["position_inferred"] is False
