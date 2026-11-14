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
