from team_balance import calculate_team_balance


def player(name, tier="GOLD", wr=50.0, streak=None, count=0, kda=2.0, champ_id=99):
    return {"name": name, "rank": {"tier": tier, "winrate": wr}, "recent_wr": wr, "streak_type": streak,
            "streak_count": count, "kda_ratio": kda, "badges": [], "champion_id": champ_id,
            "champion_name": "X", "assigned_position": "middle"}


def test_balanced_teams_are_close_to_50():
    allies = [player(f"a{i}") for i in range(5)]
    enemies = [player(f"e{i}") for i in range(5)]
    tb = calculate_team_balance(allies, enemies)
    assert tb["ally_win_prob"] == 50.0 and tb["enemy_win_prob"] == 50.0
    assert tb["verdict_type"] == "balanced"


def test_stronger_team_is_favored_and_capped():
    allies = [player(f"a{i}", tier="DIAMOND", wr=60, streak="W", count=5, kda=4) for i in range(5)]
    enemies = [player(f"e{i}", tier="IRON", wr=40, streak="L", count=5, kda=1) for i in range(5)]
    tb = calculate_team_balance(allies, enemies)
    assert 50 < tb["ally_win_prob"] <= 66.0
    assert tb["ally_win_prob"] + tb["enemy_win_prob"] == 100.0


def test_no_weak_link_label():
    tb = calculate_team_balance([player("a")], [player("e1"), player("e2")])
    assert set(tb["key_players"]) == {"ally_mvp", "enemy_threat"}


def test_damage_profile_uses_ddragon_classes():
    enemies = [player("e1", champ_id=99), player("e2", champ_id=99), player("e3", champ_id=99),
               player("e4", champ_id=99), player("e5", champ_id=238)]
    tb = calculate_team_balance([player("a")], enemies)
    assert tb["enemies_stats"]["damage_profile"]["ap_pct"] == 80
    assert tb["enemies_stats"]["damage_profile"]["alert"]


def test_empty_teams():
    assert calculate_team_balance([], [player("e")]) is None


def test_players_without_data_do_not_skew_balance():
    allies = [player(f"a{i}") for i in range(5)]
    # Un rival real y cuatro bots/cuentas sin datos
    enemies = [player("real", tier="GOLD")] + [{**player(f"bot{i}"), "has_data": False, "rank": {"tier": "UNRANKED"},
                                                "recent_wr": 0.0, "kda_ratio": 0.0} for i in range(4)]
    tb = calculate_team_balance(allies, enemies)
    assert tb["known_players"] == {"allies": 5, "enemies": 1}
    assert tb["key_players"]["enemy_threat"]["name"] == "real"
    assert tb["enemies_stats"]["avg_winrate"] == 50.0


def test_no_known_players_means_no_key_players_and_warning():
    blank = {"has_data": False, "rank": {"tier": "UNRANKED"}, "recent_wr": 0.0, "kda_ratio": 0.0, "badges": [],
             "champion_id": 99, "champion_name": "X", "assigned_position": "", "name": "Bot"}
    tb = calculate_team_balance([dict(blank)], [dict(blank)])
    assert tb["key_players"] == {"ally_mvp": None, "enemy_threat": None}
    assert "poco fiable" in tb["verdict_desc"]
