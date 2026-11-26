from lolalytics import LolalyticsClient
from positions import infer_team_positions
from scout import ScoutService

# Pickrate (%) de cada campeón en cada línea, al estilo de las tier lists por línea de Lolalytics
PICKRATES = {
    "Volibear": {"top": 2.5, "jungle": 3.0}, "Fiora": {"top": 4.5, "middle": 0.3},
    "Ziggs": {"middle": 0.8, "bottom": 1.6}, "Morgana": {"support": 5.0}, "Shyvana": {"jungle": 2.0},
}


def pickrate(champ, lane):
    return PICKRATES.get(champ, {}).get(lane, 0.0)


def team(**known):
    names = ["Volibear", "Morgana", "Ziggs", "Fiora", "Shyvana"]
    return [{"champion_name": n, "position": known.get(n, ""), "has_smite": n == "Shyvana"} for n in names]


def test_smite_goes_jungle_and_rest_by_pickrate():
    players = team(Morgana="support")
    assert infer_team_positions(players, pickrate) is True
    pos = {p["champion_name"]: (p["position"], p.get("position_inferred", False)) for p in players}
    assert pos["Shyvana"] == ("jungle", True)          # Smite
    assert pos["Morgana"] == ("support", False)        # dada por el juego, no se toca
    # Volibear casi nunca va mid, así que el mejor reparto global es Volibear top y Fiora mid
    # (lo que pasó en la partida real de la captura)
    assert pos["Volibear"] == ("top", True) and pos["Fiora"] == ("middle", True) and pos["Ziggs"] == ("bottom", True)
    assert len({p["position"] for p in players}) == 5   # sin posiciones repetidas


def test_nothing_to_infer():
    players = team(Volibear="top", Morgana="support", Ziggs="bottom", Fiora="middle", Shyvana="jungle")
    assert infer_team_positions(players, pickrate) is False
    assert not any(p.get("position_inferred") for p in players)


def profile(name, pos, inferred, ally=False, champ_id=0):
    return {"champion_name": name, "champion_id": champ_id, "assigned_position": pos, "position_inferred": inferred,
            "is_me": ally and name == "Jarvan IV", "rank": {"tier": "GOLD"}, "badges": [], "has_data": False}


def test_real_positions_replace_inferred_ones_in_game(monkeypatch):
    """La partida de la captura: Fiora se dedujo top, pero el juego confirma que va mid."""
    scout = ScoutService(riot_api_key="", lolalytics=LolalyticsClient())
    scout._lane_pickrates = {lane: {c: v.get(lane, 0.0) for c, v in PICKRATES.items()}
                             for lane in ("top", "jungle", "middle", "bottom", "support")}
    data = {"allies": [profile("Jarvan IV", "jungle", False, ally=True, champ_id=59)],
            "enemies": [profile("Volibear", "middle", True, champ_id=106), profile("Morgana", "support", False, champ_id=25),
                        profile("Ziggs", "bottom", True, champ_id=115), profile("Fiora", "top", True, champ_id=114),
                        profile("Shyvana", "jungle", True, champ_id=102)]}
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: [
        {"champion_id": 114, "position": "middle"}, {"champion_id": 106, "position": "top"}])
    monkeypatch.setattr(scout, "_build_in_game_result", lambda allies, enemies: {"allies": allies, "enemies": enemies})

    result = scout._refresh_positions(data)
    pos = {p["champion_name"]: (p["assigned_position"], p["position_inferred"]) for p in result["enemies"]}
    assert pos["Fiora"] == ("middle", False) and pos["Volibear"] == ("top", False)
    assert pos["Ziggs"] == ("bottom", True)             # sigue deducida, pero ya sin pisar a Fiora
    # Si el juego no confirma nada nuevo, no se rehace el resultado
    monkeypatch.setattr(scout, "_roster_from_live_client", lambda puuid: [])
    assert scout._refresh_positions(data) is None
