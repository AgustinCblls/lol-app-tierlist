import time

from player_profile import find_local_participant, parse_lcu_match_history
from postgame_service import PostGameService
from profile_service import ProfileService
from roles import resolve_match_lane


class FakeLCU:
    def __init__(self, me, ranked, summaries, details, champ_names):
        self.session = object()
        self.port = 12345
        self._me = me
        self._ranked = ranked
        self._summaries = summaries
        self._details = details
        self._champ_names = champ_names
        self.detail_calls = []

    def connect(self):
        return True

    def get_current_summoner(self):
        return self._me

    def get_champion_name(self, champ_id):
        return self._champ_names.get(champ_id)

    def get_match_details(self, game_id):
        self.detail_calls.append(game_id)
        return self._details.get(game_id)

    def request(self, method, endpoint, **kwargs):
        if endpoint.startswith("/lol-ranked/v1/ranked-stats/"):
            return self._ranked
        if endpoint.startswith("/lol-match-history/v1/products/lol/"):
            return {"games": {"games": self._summaries}}
        if endpoint.startswith("/lol-match-history/v1/games/"):
            gid = int(endpoint.rsplit("/", 1)[-1])
            self.detail_calls.append(gid)
            return self._details.get(gid)
        return None


def make_participant(pid, team_id, champ_id, win, k, d, a, cs=0, lane="BOTTOM", role="DUO_SUPPORT",
                     vision=0, items=None):
    stats = {
        "win": win, "kills": k, "deaths": d, "assists": a, "champLevel": 14,
        "totalMinionsKilled": cs, "neutralMinionsKilled": 0,
        "totalDamageDealtToChampions": 12000, "goldEarned": 9500, "visionScore": vision,
    }
    for idx, it in enumerate((items or [])[:7]):
        stats[f"item{idx}"] = it
    return {
        "participantId": pid, "teamId": team_id, "championId": champ_id,
        "spell1Id": 4, "spell2Id": 14, "stats": stats,
        "timeline": {"lane": lane, "role": role},
    }


def make_10p_game(game_id, my_pid, my_puuid, my_part, ally_kills=18, duration=1800,
                  queue_id=420, game_mode="CLASSIC"):
    my_team = my_part["teamId"]
    other_team = 200 if my_team == 100 else 100
    participants = []
    identities = []
    # Distribuye kills entre aliados para probar el P/Kill real de 5 jugadores
    ally_extra = [ally_kills, 0, 0, 0]
    ally_idx = 0
    for pid in range(1, 11):
        if pid == my_pid:
            participants.append(my_part)
            identities.append({"participantId": pid, "player": {
                "puuid": my_puuid, "gameName": "MiCuenta", "tagLine": "LAS"}})
        elif pid <= 5:
            team = my_team if my_pid <= 5 else other_team
            k = ally_extra[ally_idx] if team == my_team else 4
            if team == my_team:
                ally_idx += 1
            participants.append(make_participant(pid, team, 222 if pid == 1 else 238,
                                                 my_part["stats"]["win"] if team == my_team else not my_part["stats"]["win"],
                                                 k, 3, 5, cs=180, lane="MIDDLE", role="SOLO"))
            identities.append({"participantId": pid, "player": {
                "puuid": f"puuid-{pid}", "gameName": f"Player{pid}", "tagLine": "LAS"}})
        else:
            team = other_team if my_pid <= 5 else my_team
            k = ally_extra[ally_idx] if team == my_team else 5
            if team == my_team:
                ally_idx += 1
            participants.append(make_participant(pid, team, 54 if pid == 6 else 62,
                                                 my_part["stats"]["win"] if team == my_team else not my_part["stats"]["win"],
                                                 k, 4, 3, cs=170, lane="TOP", role="SOLO"))
            identities.append({"participantId": pid, "player": {
                "puuid": f"puuid-{pid}", "gameName": f"Enemy{pid}", "tagLine": "LAS"}})

    return {
        "gameId": game_id,
        "gameCreation": int(time.time() * 1000) - 600_000,
        "gameDuration": duration,
        "queueId": queue_id,
        "gameMode": game_mode,
        "participants": participants,
        "participantIdentities": identities,
    }


def test_resolve_match_lane_detects_support_from_lcu_timeline():
    assert resolve_match_lane({"timeline": {"lane": "BOTTOM", "role": "DUO_SUPPORT"}}) == "support"
    assert resolve_match_lane({"timeline": {"lane": "BOTTOM", "role": "DUO_CARRY"}}) == "bottom"
    assert resolve_match_lane({"timeline": {"lane": "NONE", "role": "DUO_SUPPORT"}}) == "support"
    assert resolve_match_lane({"teamPosition": "UTILITY", "timeline": {"lane": "BOTTOM"}}) == "support"
    assert resolve_match_lane({"timeline": {"lane": "JUNGLE", "role": "NONE"}}) == "jungle"


def test_parse_lcu_match_history_detects_support():
    data = {"games": {"games": [
        {"participants": [{"championId": 99, "stats": {"win": True, "kills": 1, "deaths": 2, "assists": 14},
                           "timeline": {"lane": "BOTTOM", "role": "DUO_SUPPORT"}}]}
    ]}}
    games = parse_lcu_match_history(data, lambda cid: {99: "Lux"}.get(cid))
    assert games[0]["role"] == "support"


def test_find_local_participant_uses_identities():
    my_part = make_participant(7, 200, 99, True, 2, 1, 13)
    full = make_10p_game(101, 7, "my-puuid", my_part)
    found = find_local_participant(full, "my-puuid")
    assert found is not None and found["participantId"] == 7
    # Si falta el puuid en identidades, el fallback_pid del resumen también localiza al jugador
    assert find_local_participant(full, "otro-puuid", fallback_pid=7)["participantId"] == 7
    assert find_local_participant(full, "otro-puuid") is None


def test_profile_hydrates_10_players_computes_real_kp_support_remake_and_slugs():
    puuid = "my-puuid"
    # Partida 1: Support (0/2/15) con 20 kills del equipo -> P/Kill real = 75% (antes daba 0% o >100%)
    supp_part = make_participant(4, 100, 99, True, 0, 2, 15, cs=28, lane="BOTTOM", role="DUO_SUPPORT",
                                 vision=55, items=[3157, 3111])
    g1_full = make_10p_game(1001, 4, puuid, supp_part, ally_kills=20, duration=1800, queue_id=420)
    g1_summary = {**g1_full, "participants": [supp_part], "participantIdentities": [g1_full["participantIdentities"][3]]}

    # Partida 2: Remake (<5m) con Nunu & Willump -> excluido del WR reciente, slug 'nunu' sin '&'
    remake_part = make_participant(2, 100, 20, False, 0, 0, 0, cs=12, lane="JUNGLE", role="NONE")
    g2_full = make_10p_game(1002, 2, puuid, remake_part, ally_kills=0, duration=190, queue_id=420)
    g2_summary = {**g2_full, "participants": [remake_part], "participantIdentities": [g2_full["participantIdentities"][1]]}

    lcu = FakeLCU(
        me={"puuid": puuid, "gameName": "MiCuenta", "tagLine": "LAS", "summonerLevel": 150, "profileIconId": 10},
        ranked={},
        summaries=[g1_summary, g2_summary],
        details={1001: g1_full, 1002: g2_full},
        champ_names={99: "Lux", 20: "Nunu & Willump", 222: "Jinx", 238: "Zed", 54: "Malphite", 62: "Wukong"},
    )

    profile = ProfileService(lcu).get_full_profile()
    assert profile["status"] == "connected"
    assert len(profile["matches"]) == 2

    m_supp = profile["matches"][0]
    assert m_supp["kill_participation"] == 75
    assert m_supp["lane"] == "support"
    assert len(m_supp["allies"]) == 5 and len(m_supp["enemies"]) == 5
    assert any(p["is_me"] and p["name"] == "MiCuenta#LAS" for p in m_supp["allies"])
    assert m_supp["item_names"][0] == "Zhonya's Hourglass"
    assert m_supp["item_names"][1] == "Mercury's Treads"

    m_remake = profile["matches"][1]
    assert m_remake["is_remake"] is True
    assert m_remake["champion_slug"] == "nunu"

    # Resumen: solo cuenta la partida real (1V 0D = 100% WR), Support 100% (no ADC!)
    summary = profile["recent_summary"]
    assert summary["total_games"] == 1 and summary["wins"] == 1 and summary["losses"] == 0
    assert summary["winrate"] == 100 and summary["kill_participation"] == 75
    assert summary["role_distribution"]["support"] == 100
    assert summary["role_distribution"]["adc"] == 0


def test_profile_without_full_detail_sets_kp_none():
    puuid = "my-puuid"
    p = make_participant(1, 100, 99, True, 2, 1, 10, lane="MIDDLE", role="SOLO")
    summary = {
        "gameId": 2001, "gameCreation": int(time.time() * 1000) - 600_000,
        "gameDuration": 1600, "queueId": 420, "gameMode": "CLASSIC",
        "participants": [p],
        "participantIdentities": [{"participantId": 1, "player": {"puuid": puuid, "gameName": "Yo"}}],
    }
    lcu = FakeLCU(me={"puuid": puuid, "gameName": "Yo"}, ranked={}, summaries=[summary], details={},
                  champ_names={99: "Lux"})
    profile = ProfileService(lcu).get_full_profile()
    assert profile["matches"][0]["kill_participation"] is None
    assert profile["recent_summary"]["kill_participation"] is None


def test_postgame_hydrates_10_players_and_grades_support_on_vision():
    puuid = "my-puuid"
    # Support 2/3/13 en equipo con 20 kills (75% KP), 30 CS, 54 visión en 28m
    supp = make_participant(5, 100, 99, True, 2, 3, 13, cs=30, lane="BOTTOM", role="DUO_SUPPORT", vision=54)
    full = make_10p_game(3001, 5, puuid, supp, ally_kills=18, duration=28 * 60, queue_id=420)
    summary = {**full, "participants": [supp], "participantIdentities": [full["participantIdentities"][4]]}
    lcu = FakeLCU(me={"puuid": puuid, "gameName": "Yo"}, ranked={}, summaries=[summary],
                  details={3001: full}, champ_names={99: "Lux"})

    res = PostGameService(lcu).analyze_last_game()
    assert res["status"] == "ready"
    assert res["lane"] == "support"
    assert res["kill_participation"] == 75
    assert res["has_team_stats"] is True
    assert any("Visión" in s["badge"] for s in res["strengths"])
    assert any("Presencia Global" in s["badge"] for s in res["strengths"])
    # Un support nunca debe ser penalizado por déficit de farmeo
    assert not any("Farmeo" in w["badge"] for w in res["weaknesses"])


def test_postgame_remake_and_short_duration():
    puuid = "my-puuid"
    p = make_participant(1, 100, 20, False, 0, 0, 0, cs=4, lane="JUNGLE", role="NONE")
    full = make_10p_game(3002, 1, puuid, p, ally_kills=0, duration=45, queue_id=420)
    lcu = FakeLCU(me={"puuid": puuid, "gameName": "Yo"}, ranked={}, summaries=[full],
                  details={3002: full}, champ_names={20: "Nunu & Willump"})

    res = PostGameService(lcu).analyze_last_game()
    assert res["is_remake"] is True
    assert res["duration_str"] == "0m 45s"
    assert res["champion_slug"] == "nunu"
    assert res["strengths"] == [] and res["weaknesses"] == []


def test_postgame_aram_skips_lane_cs_criticism_and_jungle_uses_jungle_thresholds():
    puuid = "my-puuid"
    aram_p = make_participant(1, 100, 99, False, 5, 5, 10, cs=45, lane="MIDDLE", role="NONE")
    aram_full = make_10p_game(3003, 1, puuid, aram_p, ally_kills=20, duration=20 * 60, queue_id=450, game_mode="ARAM")
    lcu = FakeLCU(me={"puuid": puuid, "gameName": "Yo"}, ranked={}, summaries=[aram_full],
                  details={3003: aram_full}, champ_names={99: "Lux"})
    res_aram = PostGameService(lcu).analyze_last_game()
    assert not any("Farmeo" in w["badge"] for w in res_aram["weaknesses"])

    jg_p = make_participant(2, 100, 62, True, 6, 2, 7, cs=180, lane="JUNGLE", role="NONE")
    jg_full = make_10p_game(3004, 2, puuid, jg_p, ally_kills=14, duration=25 * 60, queue_id=420)
    lcu_jg = FakeLCU(me={"puuid": puuid, "gameName": "Yo"}, ranked={}, summaries=[jg_full],
                     details={3004: jg_full}, champ_names={62: "Wukong"})
    res_jg = PostGameService(lcu_jg).analyze_last_game()
    assert any("Jungla" in s["badge"] for s in res_jg["strengths"])
