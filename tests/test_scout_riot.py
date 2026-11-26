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
