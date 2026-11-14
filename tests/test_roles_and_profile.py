from player_profile import (empty_profile, parse_lcu_match_history, parse_lcu_rank, parse_riot_match,
                            parse_riot_rank, summarize_recent_games)
from roles import normalize_lane


def test_normalize_lane_variants():
    assert normalize_lane("mid") == "middle"
    assert normalize_lane("UTILITY") == "support"
    assert normalize_lane("adc") == "bottom"
    assert normalize_lane("Jungle") == "jungle"
    assert normalize_lane("all") is None
    assert normalize_lane("") is None
    assert normalize_lane(None) is None


def game(win, k=5, d=5, a=5, champ="Lux"):
    return {"win": win, "kills": k, "deaths": d, "assists": a, "champion_name": champ, "champion_id": 99, "role": ""}


def test_summary_win_streak_and_badges():
    games = [game(True, 10, 2, 8)] * 4 + [game(False)] * 2
    s = summarize_recent_games(games)
    assert s["streak"] == "+4 W"
    assert s["streak_type"] == "W" and s["streak_count"] == 4
    assert s["recent_wr"] == round(4 / 6 * 100, 1)
    assert any("EN RACHA" in b for b in s["badges"])
    assert s["top_champions"][0].startswith("Lux (6P")


def test_summary_never_labels_players_negatively():
    games = [game(False, 0, 12, 1, "Zed")] * 10
    s = summarize_recent_games(games)
    assert s["streak"] == "-10 L"
    assert s["streak_type"] == "L"
    joined = " ".join(s["badges"]).upper()
    for word in ("TILT", "MUERE", "BAJA"):
        assert word not in joined


def test_summary_main_badge():
    games = [game(True, champ="Lux")] * 8 + [game(False, champ="Zed")] * 2
    assert any("MAIN LUX" in b for b in summarize_recent_games(games)["badges"])


def test_summary_empty():
    s = summarize_recent_games([])
    assert s["streak"] == "N/A" and s["badges"] == [] and s["recent_wr"] == 0.0


def test_parse_lcu_rank():
    data = {"queueMap": {"RANKED_SOLO_5x5": {"tier": "GOLD", "division": "II", "leaguePoints": 40, "wins": 30, "losses": 10}}}
    r = parse_lcu_rank(data)
    assert r == {"tier": "GOLD", "division": "II", "lp": 40, "wins": 30, "losses": 10, "winrate": 75.0}
    assert parse_lcu_rank(None)["tier"] == "UNRANKED"
    assert parse_lcu_rank({"queueMap": {"RANKED_SOLO_5x5": {"tier": "UNRANKED"}}})["tier"] == "UNRANKED"


def test_parse_riot_rank():
    entries = [{"queueType": "RANKED_FLEX_SR", "tier": "SILVER"},
               {"queueType": "RANKED_SOLO_5x5", "tier": "EMERALD", "rank": "IV", "leaguePoints": 12, "wins": 1, "losses": 1}]
    assert parse_riot_rank(entries)["tier"] == "EMERALD"
    assert parse_riot_rank([])["tier"] == "UNRANKED"


def test_parse_lcu_match_history():
    data = {"games": {"games": [
        {"participants": [{"championId": 99, "stats": {"win": True, "kills": 3, "deaths": 1, "assists": 9},
                           "timeline": {"lane": "MIDDLE"}}]},
        {"participants": []},
    ]}}
    games = parse_lcu_match_history(data, lambda cid: {99: "Lux"}.get(cid))
    assert games == [{"win": True, "kills": 3, "deaths": 1, "assists": 9, "champion_name": "Lux",
                      "champion_id": 99, "role": "middle"}]


def test_parse_riot_match():
    match = {"info": {"participants": [
        {"puuid": "other", "championId": 1},
        {"puuid": "me", "championId": 222, "championName": "Jinx", "win": False, "kills": 1, "deaths": 2,
         "assists": 3, "teamPosition": "BOTTOM"},
    ]}}
    g = parse_riot_match(match, "me")
    assert g["champion_name"] == "Jinx" and g["role"] == "bottom" and g["win"] is False
    assert parse_riot_match(match, "nadie") is None


def test_empty_profile_shape():
    p = empty_profile("Alguien", "top")
    assert p["name"] == "Alguien" and p["rank"]["tier"] == "UNRANKED" and p["badges"] == []
