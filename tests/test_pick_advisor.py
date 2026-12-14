import json
import math
import time
from types import SimpleNamespace

import app_gui
import game_plan
from game_plan import GamePlanService
from pick_advisor import PickAdvisor, parse_draft, score_candidate, team_needs

NAMES = {99: "Lux", 238: "Zed", 54: "Malphite", 62: "Wukong", 222: "Jinx"}


def session(in_progress_group=2, my_completed=False):
    """Draft: grupo 0 = bans, grupo 1 = pick rival (Zed, hecho), grupo 2 = aliado, grupo 3 = yo."""
    def action(cell, kind, group, ally=True, champ=0):
        return {"actorCellId": cell, "type": kind, "isAllyAction": ally, "championId": champ,
                "completed": group < in_progress_group or (cell == 1 and my_completed),
                "isInProgress": group == in_progress_group}
    return {
        "localPlayerCellId": 1,
        "myTeam": [{"cellId": 0, "championId": 62, "assignedPosition": "jungle"},
                   {"cellId": 1, "championId": 0, "championPickIntent": 99, "assignedPosition": "middle"}],
        "theirTeam": [{"cellId": 5, "championId": 238}],
        "actions": [[action(0, "ban", 0, champ=54)], [action(5, "pick", 1, ally=False, champ=238)],
                    [action(0, "pick", 2, champ=62)], [action(1, "pick", 3, champ=99)]],
        "timer": {"phase": "BAN_PICK", "adjustedTimeLeftInPhase": 21500},
    }


def test_parse_draft_turns_and_picks():
    d = parse_draft(session(in_progress_group=2), NAMES.get)
    assert d["my_role"] == "middle" and d["enemy_ids"] == [238] and d["ban_ids"] == [54]
    assert d["turns_until_mine"] == 1 and d["my_turn"] is False and d["seconds_left"] == 22
    mine = parse_draft(session(in_progress_group=3), NAMES.get)
    assert mine["turns_until_mine"] == 0 and mine["my_turn"] is True
    done = parse_draft(session(in_progress_group=3, my_completed=True), NAMES.get)
    assert done["my_locked"] is True and done["turns_until_mine"] is None
    # La clave cambia cuando cambia el draft (para no reusar respuestas viejas de la IA)
    other = session()
    other["actions"][0][0]["championId"] = 222  # otro ban
    assert d["draft_key"] != parse_draft(other, NAMES.get)["draft_key"]


def test_score_uses_lane_matchup_needs_and_mastery():
    lux = score_candidate("Lux", {"winrate": 51.0, "tier": "A"}, {"opponent": "Zed", "winrate": 55.0, "games": 900},
                          {"ap": True})
    assert "55.0% vs Zed" in lux["reasons"] and "tu equipo no tiene daño AP" in lux["reasons"]
    # Con 900 partidas el matchup se acerca un poco al esperado (51.0): (900*55 + 300*51) / 1200 = 54.0 -> delta = +3.0
    assert lux["lane_wr"] == 54.0 and lux["lane_delta"] == 3.0
    assert lux["breakdown"] == {"meta": 1.0, "matchup": 2.7, "team": 1.5}   # 3.0 * 0.9 sin doble conteo del WR base
    assert lux["score"] == 5.2
    # Pocas partidas en el matchup: no cuenta
    malph = score_candidate("Malphite", {"winrate": 50.0}, {"opponent": "Zed", "winrate": 60.0, "games": 30}, {})
    assert malph["score"] == 0.0 and malph["lane_wr"] is None
    pool = score_candidate("Jinx", None, None, {}, mastery_points=200000, use_mastery=True)
    assert pool["reasons"][0] == "200k de maestría" and "poco jugado en este rol" in pool["reasons"]
    # Fuera de su rol habitual, tu maestría cuenta menos (es del campeón, no del rol)
    assert pool["breakdown"] == {"meta": -3.0, "you": round(min(2.5, math.log10(201) * 1.0) * 0.3, 1)}


def test_niche_picks_count_less():
    niche = score_candidate("Zilean", {"winrate": 55.5, "pickrate": 0.25}, None, {})
    assert "pick de nicho (0.25% de pick)" in niche["reasons"]
    assert niche["breakdown"]["meta"] == 2.5          # 51.5 + (55.5 - 51.5) * 0.25 - 50
    common = score_candidate("Darius", {"winrate": 52.9, "pickrate": 7.0}, None, {})
    assert common["breakdown"]["meta"] == 2.9 and common["score"] > niche["score"]


def test_team_needs():
    assert team_needs([238, 222]) == {"ap": True, "ad": False, "tank": False}   # Zed + Jinx: sin AP
    assert team_needs([99]) == {"ap": False, "ad": False, "tank": False}        # muy pronto para saber
    # Wukong (Fighter + Tank) ya cuenta como frontline para no pedir tanque de más
    assert team_needs([238, 222, 62])["tank"] is False


def test_score_does_not_invert_base_winrate():
    # Un campeón estrictamente mejor (54% base y 53% vs rival) debe puntuar más que uno débil (47% base y 52% vs rival)
    weak = score_candidate("Lux", {"winrate": 47.0, "pickrate": 5.0},
                           {"opponent": "Zed", "winrate": 52.0, "games": 5000}, {})
    strong = score_candidate("Lux", {"winrate": 54.0, "pickrate": 5.0},
                             {"opponent": "Zed", "winrate": 53.0, "games": 5000}, {})
    assert strong["score"] > weak["score"]
    # Y un hard counter (48.5% base, 54.5% vs rival) sigue superando a un meta parejo (52.5% base, 50.5% vs rival)
    counter = score_candidate("Malphite", {"winrate": 48.5, "pickrate": 5.0},
                              {"opponent": "Zed", "winrate": 54.5, "games": 5000}, {})
    even_meta = score_candidate("Lux", {"winrate": 52.5, "pickrate": 5.0},
                                {"opponent": "Zed", "winrate": 50.5, "games": 5000}, {})
    assert counter["score"] > even_meta["score"]


class FakeLCU:
    def __init__(self):
        self.responses = {"/lol-champ-select/v1/pickable-champion-ids": [99, 54, 222, 238, 62],
                          "/lol-champion-mastery/v1/local-player/champion-mastery":
                              [{"championId": 222, "championPoints": 300000}, {"championId": 238, "championPoints": 90000}]}

    def request(self, method, path, **kw):
        return self.responses.get(path)


class FakeLola:
    def get_tierlist(self, lane):
        return {"champions": [{"name": "Lux", "rank": 1, "winrate": 51.0, "tier": "S"},
                              {"name": "Malphite", "rank": 2, "winrate": 50.5, "tier": "A"},
                              {"name": "Zed", "rank": 3, "winrate": 50.0, "tier": "A"}]}

    def get_champion_matchups(self, champ, lane):
        return {"matchups": {"Lux": {"winrate": 45.0, "games": 900}, "Malphite": {"winrate": 53.0, "games": 400}}}


def test_analyze_builds_two_lists_without_taken_champions():
    advice = PickAdvisor(FakeLCU(), FakeLola()).analyze(session())
    assert advice["status"] == "ok" and advice["role_name"] == "Mid" and advice["auto_ai"] is False  # aún no es tu turno
    meta = [c["champion"] for c in advice["meta"]]
    assert meta[0] == "Lux" and "Zed" not in meta     # Zed ya lo eligió el rival
    pool = [c["champion"] for c in advice["pool"]]
    assert pool == ["Jinx"]                             # Zed (pool) está elegido por el rival
    assert advice["enemies"] == ["Zed"] and advice["bans"] == ["Malphite"]


def test_no_role_message():
    s = session()
    s["myTeam"][1]["assignedPosition"] = ""
    assert PickAdvisor(FakeLCU(), FakeLola()).analyze(s)["status"] == "no_role"


ADVICE = {"draft_key": "k1", "role_name": "Mid", "my_role": "middle", "allies_picked": ["Wukong"], "enemies": ["Zed"],
          "bans": [], "needs": {"ap": True}, "lane_opponent": {"champion": "Zed", "inferred": True}, "lane_mode": "counter",
          "meta": [{"champion": "Lux", "winrate": 51.0, "reasons": ["55.0% vs Zed"]}],
          "lane": [{"champion": "Malphite", "winrate": 50.5, "reasons": ["56.0% vs Zed"]}],
          "pool": [{"champion": "Jinx", "winrate": None, "reasons": ["300k de maestría"]}]}


def fake_gemini(monkeypatch, answer):
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: "AQ.k" if key == "gemini_api_key" else default)
    svc = GamePlanService()
    calls = []
    models = SimpleNamespace(generate_content=lambda **kw: calls.append(kw) or SimpleNamespace(text=json.dumps(answer)))
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(models=models))
    return svc, calls


def test_suggest_picks_only_keeps_candidates(monkeypatch):
    answer = {"best": {"champion": "Malphite", "reason": "le gana a Zed y da frontline"}, "summary": "s",
              "meta": [{"champion": "Lux", "reason": "gana a Zed"}, {"champion": "Yasuo", "reason": "x"}],
              "pool": [{"champion": "Jinx", "reason": "tu main"}]}
    svc, calls = fake_gemini(monkeypatch, answer)
    result = svc.suggest_picks(ADVICE)
    assert result["status"] == "ok" and [e["champion"] for e in result["meta"]] == ["Lux"]  # Yasuo no era candidato
    assert result["pool"][0]["reason"] == "tu main" and result["draft_key"] == "k1"
    assert result["best"] == {"champion": "Malphite", "reason": "le gana a Zed y da frontline"}  # de la 3.ª lista
    assert calls[0]["model"] == game_plan.DEFAULT_GEMINI_MODEL == "gemini-3.5-flash-lite"  # el de más cuota
    prompt = calls[0]["contents"]
    assert "El rival ya eligió: Zed" in prompt and "55.0% vs Zed" in prompt
    assert "Mi rival de línea (deducido por su campeón): Zed" in prompt and "Counters de Zed en mi línea" in prompt


def test_picks_prompt_shows_combined_patches_and_each_patch(monkeypatch):
    svc, calls = fake_gemini(monkeypatch, {"best": None, "summary": "s", "meta": [], "pool": []})
    lux = {"champion": "Lux", "winrate": 51.0, "reasons": ["55.0% vs Zed"],
           "matchup": {"opponent": "Zed", "winrate": 55.0, "games": 1400,
                       "patches": [{"patch": "16.24", "winrate": 58.12, "games": 400},
                                   {"patch": "16.23", "winrate": 54.0, "games": 5000}]}}
    svc.suggest_picks({**ADVICE, "meta": [lux], "data_patches": ["16.24", "16.23", "16.22"]})
    prompt = calls[0]["contents"]
    assert "Matchups combinando los parches 16.24, 16.23, 16.22 (el actual es 16.24" in prompt
    assert "[vs Zed por parche: 16.24: 58.1% en 400 partidas, 16.23: 54.0% en 5000 partidas]" in prompt
    svc.suggest_picks(ADVICE)                                   # sin datos de parches: ni la línea ni el desglose
    assert "Matchups combinando" not in calls[1]["contents"] and "por parche" not in calls[1]["contents"]


def test_suggest_picks_best_outside_lists_is_dropped_and_blind_prompt(monkeypatch):
    answer = {"best": {"champion": "Yasuo", "reason": "x"}, "summary": "s", "meta": [], "pool": []}
    svc, calls = fake_gemini(monkeypatch, answer)
    blind = {**ADVICE, "lane_opponent": None, "lane_mode": "blind"}
    assert svc.suggest_picks(blind)["best"] is None
    assert "elijo a ciegas" in calls[0]["contents"] and "Picks más seguros a ciegas" in calls[0]["contents"]


def make_api(advice, ai_result):
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    import threading
    api._pick_lock = threading.Lock()
    api._pick_ai, api._pick_ai_pending, api._pick_ai_errors = {}, set(), {}
    api._pick_session, api._pick_auto_done = None, False
    api._lcu = SimpleNamespace(get_champ_select_session=lambda: {"x": 1})
    api._pick_advisor = SimpleNamespace(analyze=lambda s: dict(advice))
    calls = []
    api._game_plan = SimpleNamespace(is_configured=lambda: True,
                                     suggest_picks=lambda a: calls.append(a["draft_key"]) or ai_result)
    return api, calls


def wait_ai(api):
    for _ in range(50):
        if not api._pick_ai_pending:
            return
        time.sleep(0.02)


def test_pick_ai_runs_once_in_turn_before_mine():
    api, calls = make_api({**ADVICE, "status": "ok", "auto_ai": True}, {"status": "ok", "summary": "s", "generated_at": 1})
    first = api.get_pick_advice()
    wait_ai(api)
    second = api.get_pick_advice()
    assert calls == ["k1"] and second["ai"]["summary"] == "s" and first["ai_configured"] is True


def test_pick_ai_waits_until_turn_before_mine_unless_button():
    api, calls = make_api({**ADVICE, "status": "ok", "auto_ai": False}, {"status": "ok", "summary": "s"})
    api.get_pick_advice()
    wait_ai(api)
    assert calls == []
    api.get_pick_advice(force_ai=True)
    wait_ai(api)
    assert calls == ["k1"]


def test_pick_ai_error_is_shown_and_retried_with_button():
    api, calls = make_api({**ADVICE, "status": "ok", "auto_ai": True}, {"status": "error", "message": "saturado"})
    api.get_pick_advice()
    wait_ai(api)
    shown = api.get_pick_advice()
    assert shown["ai_error"]["message"] == "saturado" and calls == ["k1"]   # no reintenta solo en bucle
    api.get_pick_advice(force_ai=True)
    wait_ai(api)
    assert calls == ["k1", "k1"]


def test_auto_ai_once_per_champ_select_and_previous_kept_while_regenerating():
    api, calls = make_api({**ADVICE, "status": "ok", "auto_ai": True}, {"status": "ok", "summary": "s", "generated_at": 1})
    api.get_pick_advice()
    wait_ai(api)
    # El draft cambia en tu turno (otra clave): no se vuelve a pedir sola
    api._pick_advisor = SimpleNamespace(analyze=lambda s: {**ADVICE, "draft_key": "k2", "status": "ok", "auto_ai": True})
    after = api.get_pick_advice()
    assert calls == ["k1"] and after["ai"] is None and after["ai_previous"]["summary"] == "s"
    # Con el botón se regenera y, mientras tanto, sigue visible el análisis anterior
    api._game_plan.suggest_picks = lambda a: (time.sleep(0.2), calls.append(a["draft_key"]))[1] or {"status": "ok", "summary": "n"}
    pending = api.get_pick_advice(force_ai=True)
    assert pending["ai_pending"] is True and pending["ai_previous"]["summary"] == "s"
    wait_ai(api)
    assert api.get_pick_advice()["ai"]["summary"] == "n"
    # Nueva selección de campeones: se olvida todo
    api._lcu = SimpleNamespace(get_champ_select_session=lambda: {"gameId": 99})
    fresh = api.get_pick_advice()
    assert fresh.get("ai_previous") is None and api._pick_auto_done is True


def test_emerald_plus_even_matchup_is_neutral_and_never_loses_to_missing_data():
    # Media Esmeralda+ = 51.6%; rival 51.6%, campeón 51.6%, matchup parejo ya desinflado (50.0%, delta2=0.0)
    even = score_candidate("Lux", {"winrate": 51.6, "pickrate": 6.0},
                           {"opponent": "Zed", "winrate": 50.0, "games": 3000, "delta2": 0.0}, {},
                           avg_winrate=51.6, opponent_winrate=51.6)
    no_data = score_candidate("Lux", {"winrate": 51.6, "pickrate": 6.0}, None, {},
                              avg_winrate=51.6, opponent_winrate=51.6)
    assert even["score"] == 0.0 and no_data["score"] == 0.0
    assert "parejo vs Zed (50.0%)" in even["reasons"]
    # Un matchup ligeramente favorable (+1.2% delta2) siempre supera a un candidato sin datos
    winning = score_candidate("Lux", {"winrate": 51.6, "pickrate": 6.0},
                              {"opponent": "Zed", "winrate": 51.2, "games": 3000, "delta2": 1.2}, {},
                              avg_winrate=51.6, opponent_winrate=51.6)
    assert winning["score"] > no_data["score"]


def test_mastery_is_damped_against_hard_counter_and_remakes_are_ignored():
    from pick_advisor import summarize_history

    # Main con 300k maestría y 60% en 20 partidas contra un hard counter brutal (44.5%, delta2=-5.5)
    main_countered = score_candidate("Lux", {"winrate": 50.5, "pickrate": 6.0},
                                     {"opponent": "Zed", "winrate": 44.5, "games": 4000, "delta2": -5.5}, {},
                                     mastery_points=300000, use_mastery=True,
                                     history={"games": 20, "wins": 12}, avg_winrate=50.5)
    clean_counter = score_candidate("Malphite", {"winrate": 50.5, "pickrate": 4.0},
                                    {"opponent": "Zed", "winrate": 53.5, "games": 4000, "delta2": 3.5}, {},
                                    avg_winrate=50.5)
    # La maestría se amortigua en hard counters y NO tapa a un counter limpio
    assert clean_counter["score"] > main_countered["score"]
    assert main_countered["breakdown"]["you"] < 2.2

    # summarize_history ignora remakes (< 300 s)
    matches = {"games": {"games": [
        {"mapId": 11, "queueId": 420, "gameDuration": 185, "participants": [{"championId": 99, "stats": {"win": False}}]},
        {"mapId": 11, "queueId": 420, "gameDuration": 1800, "participants": [{"championId": 99, "stats": {"win": True}}]},
    ]}}
    assert summarize_history(matches, NAMES.get) == {"Lux": {"games": 1, "wins": 1}}


def test_pick_angles_separates_1v1_bot_synergy_and_anticomp(monkeypatch):
    from ddragon import get_ddragon
    from pick_tactics import build_pick_angles

    # Escenario Support con ADC Jinx aliado y rivales con mucho dash/dive (Zed, Lee Sin, Irelia)
    cands = [
        {"champion": "Lulu", "slug": "lulu", "winrate": 51.8, "tier": "S", "score": 3.1, "lane_wr": 51.2,
         "lane_delta": 0.4, "matchup": {"opponent": "Nautilus", "winrate": 51.2, "games": 2000, "delta": 0.4}},
        {"champion": "Braum", "slug": "braum", "winrate": 51.2, "tier": "A", "score": 3.8, "lane_wr": 54.0,
         "lane_delta": 3.2, "matchup": {"opponent": "Nautilus", "winrate": 54.0, "games": 1800, "delta": 3.2}},
        {"champion": "Poppy", "slug": "poppy", "winrate": 51.0, "tier": "A", "score": 2.4, "lane_wr": 52.0,
         "lane_delta": 1.2, "matchup": {"opponent": "Nautilus", "winrate": 52.0, "games": 900, "delta": 1.2}},
    ]
    before_scores = {c["champion"]: c["score"] for c in cands}
    allies = [{"role": "bottom", "champion": "Jinx", "is_me": False, "hover_id": 0},
              {"role": "support", "champion": None, "is_me": True, "hover_id": 0}]
    angles = build_pick_angles(
        role="support",
        lane_mode="counter",
        lane_opponent={"champion": "Nautilus", "inferred": True},
        allies=allies,
        enemies=["Zed", "Lee Sin", "Irelia", "Nautilus"],
        needs={},
        lane_list=[cands[1], cands[2], cands[0]],
        candidates=cands,
        dd=get_ddragon(),
    )
    by_kind = {a["kind"]: a for a in angles}
    assert set(by_kind) == {"lane", "synergy", "utility"}
    assert by_kind["lane"]["champion"] == "Braum"             # mejor 1v1 puro vs Nautilus
    assert by_kind["synergy"]["champion"] == "Lulu"           # dúo 2v2 con Jinx
    assert "Jinx" in by_kind["synergy"]["reason"]
    assert by_kind["utility"]["champion"] == "Poppy"          # anti-dash + anti-dive contra Zed/Lee/Irelia
    assert "Zed" in by_kind["utility"]["reason"]
    # Nunca modifica ni pisa las puntuaciones estadísticas de ningún candidato
    assert {c["champion"]: c["score"] for c in cands} == before_scores

    # La IA también puede elegir un campeón que llegó por enfoque táctico aunque no estuviera en meta/lane/pool
    svc, calls = fake_gemini(monkeypatch, {
        "best": {"champion": "Poppy", "reason": "frena los dashes"},
        "summary": "s", "meta": [], "pool": [],
    })
    res = svc.suggest_picks({**ADVICE, "angles": angles})
    assert res["best"]["champion"] == "Poppy"
    assert "Enfoques tácticos detectados" in calls[0]["contents"]
    assert "Sinergia 2v2" in calls[0]["contents"]
