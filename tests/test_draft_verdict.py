import json
import threading
import time
from types import SimpleNamespace

import app_gui
import game_plan
from draft_verdict import analyze_draft, lane_label, parse_final_draft, verdict_summary
from game_plan import GamePlanService

NAMES = {99: "Lux", 62: "Wukong", 54: "Malphite", 222: "Jinx", 238: "Zed",
         1: "Fiora", 2: "Shyvana", 3: "Ahri", 4: "Caitlyn", 5: "Morgana"}
ALLY_POS = {54: "top", 62: "jungle", 99: "middle", 222: "bottom", 238: "utility"}


def session(phase="FINALIZATION", enemy_ids=(1, 2, 3, 4, 5), done=True):
    return {
        "gameId": 42,
        "localPlayerCellId": 2,
        "myTeam": [{"cellId": i, "championId": cid, "assignedPosition": ALLY_POS[cid]}
                   for i, cid in enumerate([54, 62, 99, 222, 238])],
        "theirTeam": [{"cellId": 5 + i, "championId": cid, "assignedPosition": "",
                       "spell1Id": 11 if cid == 2 else 4, "spell2Id": 4} for i, cid in enumerate(enemy_ids)],
        "actions": [[{"type": "pick", "completed": done}]],
        "timer": {"phase": phase},
    }


# Rival de cada línea según el pickrate (Shyvana va a la jungla por el Smite)
PICKRATE = {("Fiora", "top"): 8.0, ("Ahri", "middle"): 9.0, ("Caitlyn", "bottom"): 12.0, ("Morgana", "support"): 7.0}
# Winrate del aliado contra el rival, por línea
WINRATES = {("Malphite", "Fiora"): 47.5, ("Wukong", "Shyvana"): 52.0, ("Lux", "Ahri"): 55.0,
            ("Jinx", "Caitlyn"): 49.5, ("Zed", "Morgana"): 50.0}


def counters(champ, lane):
    return {enemy: {"winrate": wr, "games": 500} for (ally, enemy), wr in WINRATES.items() if ally == champ}


def test_parse_final_draft_ready_only_with_ten_champions():
    assert parse_final_draft(session(), NAMES.get)["ready"] is True
    assert parse_final_draft(session(phase="BAN_PICK", done=False), NAMES.get)["ready"] is False
    assert parse_final_draft(session(enemy_ids=(1, 2, 3, 4, 0)), NAMES.get)["ready"] is False
    d = parse_final_draft(session(), NAMES.get)
    assert d["game_key"] == app_gui.AppAPI._game_key({"allies": [{"champion_id": c} for c in [54, 62, 99, 222, 238]],
                                                      "enemies": [{"champion_id": c} for c in [1, 2, 3, 4, 5]]})


def test_analyze_draft_lanes_comp_and_score():
    draft = parse_final_draft(session(), NAMES.get)
    v = analyze_draft(draft, counters, lambda c, l: PICKRATE.get((c, l), 0.0))
    lanes = {l["lane"]: l for l in v["lanes"]}
    assert lanes["jungle"]["enemy"] == "Shyvana" and lanes["top"]["enemy"] == "Fiora"
    assert lanes["middle"]["is_me"] and lanes["middle"]["winrate"] == 55.0 and lanes["middle"]["label"] == "Muy favorable"
    assert lanes["top"]["label"] == "Difícil" and lanes["top"]["enemy_inferred"] is True
    # Ponderado: mid (tuya) x1.5, jungla x1.25
    expected = (-2.5 * 1 + 2 * 1.25 + 5 * 1.5 - 0.5 + 0) / (1 + 1.25 + 1.5 + 1 + 1)
    comp = sum(1 if a["good"] else -1 for a in v["alerts"])
    assert v["score"] == round(expected + comp, 1)
    assert v["allies_comp"]["tank"] == 1 and v["label"] in ("Favorable", "Parejo")
    assert "Veredicto del draft" in verdict_summary(v)


def test_very_unfavorable_draft_warns_without_deciding():
    bad = {k: 42.0 for k in WINRATES}
    draft = parse_final_draft(session(), NAMES.get)
    v = analyze_draft(draft, lambda c, l: {e: {"winrate": bad[(a, e)], "games": 900} for (a, e) in bad if a == c},
                      lambda c, l: PICKRATE.get((c, l), 0.0))
    assert v["label"] == "Desfavorable" and "la decisión es tuya" in v["warning"]
    assert lane_label(None) == "Sin datos"


def test_analyze_draft_ai_keeps_only_known_lanes(monkeypatch):
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: "AQ.k" if key == "gemini_api_key" else default)
    svc = GamePlanService()
    answer = {"headline": "Mejor draft", "win_condition": "late", "power_curve": "p", "synergies": "s", "danger": "d",
              "lanes": [{"lane": "Mid", "note": "presiona"}, {"lane": "Bot2", "note": "x"}]}
    calls = []
    models = SimpleNamespace(generate_content=lambda **kw: calls.append(kw) or SimpleNamespace(text=json.dumps(answer)))
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(models=models))
    v = analyze_draft(parse_final_draft(session(), NAMES.get), counters, lambda c, l: PICKRATE.get((c, l), 0.0))
    result = svc.analyze_draft(v)
    assert result["status"] == "ok" and result["lanes"] == {"Mid": "presiona"}
    assert calls[0]["model"] == game_plan.DEFAULT_GEMINI_MODEL and "Lux vs Ahri" in calls[0]["contents"]


def make_api(sess, ai_result):
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._verdict_lock = threading.Lock()
    api._verdict_local, api._verdict_ai, api._verdict_pending = {}, {}, set()
    api._verdict_session, api._verdict_auto_done, api._last_verdict = None, False, None
    api._lcu = SimpleNamespace(get_champ_select_session=lambda: sess[0])
    api._lolalytics = SimpleNamespace(get_champion_matchups=lambda c, l: {"matchups": counters(c, l)})
    api._scout = SimpleNamespace(_lane_pickrate=lambda c, l: PICKRATE.get((c, l), 0.0))
    calls = []
    api._game_plan = SimpleNamespace(is_configured=lambda: True,
                                     analyze_draft=lambda v, base=None: calls.append(v["draft_key"]) or dict(ai_result))
    return api, calls


def wait(api):
    for _ in range(50):
        if not api._verdict_pending:
            return
        time.sleep(0.02)


def test_one_ai_call_per_champ_select_and_feeds_strategy(monkeypatch):
    monkeypatch.setattr(app_gui, "get_ddragon", lambda: SimpleNamespace(champion_name=NAMES.get))
    sess = [session(phase="BAN_PICK", done=False)]
    api, calls = make_api(sess, {"status": "ok", "headline": "h", "win_condition": "escalar", "generated_at": 1})
    assert api.get_draft_verdict()["status"] == "waiting" and calls == []
    sess[0] = session()
    api.get_draft_verdict()
    wait(api)
    shown = api.get_draft_verdict()
    assert shown["ai"]["headline"] == "h" and len(calls) == 1
    api.get_draft_verdict()
    wait(api)
    assert len(calls) == 1                    # los refrescos no vuelven a consultar
    api.get_draft_verdict(force_ai=True)
    wait(api)
    assert len(calls) == 2                    # el botón sí
    # La estrategia de la pantalla de carga de esta partida recibe el veredicto
    scout = {"allies": [{"champion_id": c} for c in [54, 62, 99, 222, 238]],
             "enemies": [{"champion_id": c} for c in [1, 2, 3, 4, 5]]}
    assert "escalar" in api._verdict_for(scout)
    assert api._verdict_for({"allies": [{"champion_id": 1}], "enemies": []}) is None


def test_draft_stays_in_scouting_during_and_after_the_game(monkeypatch, tmp_path):
    from snapshots import SnapshotStore
    monkeypatch.setattr(app_gui, "get_ddragon", lambda: SimpleNamespace(champion_name=NAMES.get))
    sess = [session()]
    api, calls = make_api(sess, {"status": "ok", "headline": "h", "win_condition": "w", "generated_at": 1})
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._showing_last_game, api._last_scout, api._draft_memory = False, None, {}
    api.get_draft_verdict()
    wait(api)
    api.get_draft_verdict()
    api._remember_draft("picks", {"status": "ok", "role_name": "Mid", "ai": {"summary": "Lux"}}, 42)

    # Empieza la partida: ya no hay selección de campeones
    sess[0] = None
    game = {"status": "in_game", "allies": [{"champion_id": c} for c in [54, 62, 99, 222, 238]],
            "enemies": [{"champion_id": c} for c in [1, 2, 3, 4, 5]]}
    scout = [game]
    api._scout = SimpleNamespace(scout_active_match=lambda force=False: scout[0])
    api.get_lobby_scout()
    verdict = api.get_draft_verdict()
    assert verdict["status"] == "ok" and verdict["frozen"] is True and verdict["ai"]["headline"] == "h"
    assert api.get_pick_advice()["ai"]["summary"] == "Lux"

    # Termina la partida (y se reabre la app): sigue en la última partida guardada
    api._draft_memory = {}
    scout[0] = {"status": "idle"}
    assert api.get_lobby_scout()["status"] == "last_game"
    assert api.get_draft_verdict()["frozen"] is True and api.get_pick_advice()["frozen"] is True
    assert len(calls) == 1   # nada de esto vuelve a consultar a la IA


def test_draft_found_when_loading_screen_misses_a_player(monkeypatch, tmp_path):
    """En la carga a veces aparecen 5 aliados y 4 rivales: el draft (y la estrategia) siguen siendo de esta partida."""
    from snapshots import SnapshotStore
    monkeypatch.setattr(app_gui, "get_ddragon", lambda: SimpleNamespace(champion_name=NAMES.get))
    sess = [session()]
    api, calls = make_api(sess, {"status": "ok", "headline": "h", "win_condition": "w", "generated_at": 1})
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._showing_last_game, api._last_scout, api._draft_memory = False, None, {}
    api.get_draft_verdict()
    wait(api)
    api.get_draft_verdict()

    sess[0] = None
    allies = [{"champion_id": c} for c in [54, 62, 99, 222, 238]]
    scout = [{"status": "in_game", "allies": allies, "enemies": [{"champion_id": c} for c in [1, 2, 3, 4]]}]
    api._scout = SimpleNamespace(scout_active_match=lambda force=False: scout[0])
    api.get_lobby_scout()
    assert api.get_draft_verdict()["ai"]["headline"] == "h"
    api._game_snapshot.update(game_plan={"status": "ok", "plan": "p"})

    # Aparece el quinto rival: la misma partida conserva draft y estrategia
    scout[0] = {**scout[0], "enemies": [{"champion_id": c} for c in [1, 2, 3, 4, 5]]}
    api.get_lobby_scout()
    data = api._game_snapshot.load()["data"]
    assert data["draft"]["verdict"]["ai"]["headline"] == "h" and data["game_plan"]["plan"] == "p"
    # Otra partida distinta no se confunde con esta
    assert not api._same_game("1,2,3,4,5,54,62,99,222,238", "10,11,12,13,14,54,62,99,222,238")


def test_end_of_game_keeps_last_texts(monkeypatch, tmp_path):
    """Al terminar, nada de lo generado en la partida se pierde: lista parcial, IA tardía o campeones distintos."""
    from snapshots import SnapshotStore
    monkeypatch.setattr(app_gui, "get_ddragon", lambda: SimpleNamespace(champion_name=NAMES.get))
    sess = [session()]
    api, calls = make_api(sess, {"status": "ok", "headline": "h", "win_condition": "w", "generated_at": 1})
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._showing_last_game, api._last_scout, api._draft_memory = False, None, {}
    api._remember_draft("picks", {"status": "ok", "role_name": "Mid", "ai": {"summary": "Lux"}}, 42)
    api.get_draft_verdict()          # la IA del veredicto sigue pendiente al cerrar la selección...
    sess[0] = None
    wait(api)                        # ...y responde ya en la pantalla de carga

    # El juego da una lista con campeones que no cuadran del todo con el draft: el draft reciente vale igual
    allies = [{"champion_id": c} for c in [54, 62, 99, 222, 238]]
    scout = [{"status": "in_game", "allies": allies, "enemies": [{"champion_id": c} for c in [1, 2, 3, 7, 8]]}]
    api._scout = SimpleNamespace(scout_active_match=lambda force=False: scout[0])
    api.get_lobby_scout()
    assert api.get_draft_verdict()["ai"]["headline"] == "h"
    api._game_snapshot.update(game_plan={"status": "ok", "plan": "p"})

    # Al terminar llega solo tu equipo: no pisa la partida guardada
    scout[0] = {"status": "in_game", "allies": allies, "enemies": []}
    api.get_lobby_scout()
    scout[0] = {"status": "idle"}
    api._draft_memory = {}
    shown = api.get_lobby_scout()
    assert shown["status"] == "last_game" and len(shown["enemies"]) == 5
    assert api.get_game_plan()["plan"] == "p"
    assert api.get_draft_verdict()["ai"]["headline"] == "h" and api.get_pick_advice()["ai"]["summary"] == "Lux"


def test_champion_trade_in_finalization_retriggers_ai_verdict(monkeypatch):
    monkeypatch.setattr(app_gui, "get_ddragon", lambda: SimpleNamespace(champion_name=NAMES.get))
    sess = [session()]
    api, calls = make_api(sess, {"status": "ok", "headline": "h", "win_condition": "w", "generated_at": 1})
    api._apply_lock = threading.Lock()
    api.get_draft_verdict()
    wait(api)
    assert len(calls) == 1

    # Dos aliados (Malphite y Wukong) intercambian campeones, pero yo sigo siendo Lux mid: no gasta cuota
    s_other_trade = session()
    s_other_trade["myTeam"][0]["championId"], s_other_trade["myTeam"][1]["championId"] = 62, 54
    sess[0] = s_other_trade
    api.get_draft_verdict()
    wait(api)
    assert len(calls) == 1

    # Yo (cellId 2) intercambio Lux (99) por Zed (238): sí vuelve a pedir veredicto y runas
    s_my_trade = session()
    s_my_trade["myTeam"][2]["championId"], s_my_trade["myTeam"][4]["championId"] = 238, 99
    sess[0] = s_my_trade
    api.get_draft_verdict()
    wait(api)
    assert len(calls) == 2


def test_apply_ai_runes_checks_session_and_persists_manual_status(monkeypatch):
    monkeypatch.setattr(app_gui, "get_ddragon", lambda: SimpleNamespace(champion_name=NAMES.get))
    rune_payload = {"name": "IA: Lux", "primaryStyleId": 8200, "subStyleId": 8300,
                    "selectedPerkIds": [8229, 8226, 8210, 8237, 8304, 8347, 5008, 5008, 5001]}
    ai_runes = {"primary_style": "Sorcery", "secondary_style": "Inspiration", "keystone": {"id": 8229, "name": "Comet"},
                "primary": [], "secondary": [], "shards": [], "reason": "r", "changed": True, "lcu_payload": rune_payload}
    sess = [session()]
    api, _ = make_api(sess, {"status": "ok", "headline": "h", "win_condition": "w", "runes": ai_runes, "generated_at": 1})
    applied = []
    api._apply_lock = threading.Lock()
    api._auto_runes_enabled = False
    api._lcu = SimpleNamespace(
        get_champ_select_session=lambda: sess[0],
        apply_rune_page=lambda *args: applied.append(args) or True,
    )

    api.get_draft_verdict()
    wait(api)

    # En otra selección (gameId distinto) no debe aplicar runas del draft anterior
    sess[0] = {**session(), "gameId": 999}
    stale = api.apply_ai_runes()
    assert stale["ok"] is False and applied == []

    # En la sesión actual sí las aplica y marca applied=True (mode='manual') para los polls siguientes
    sess[0] = session()
    ok = api.apply_ai_runes()
    assert ok["ok"] is True and len(applied) == 1
    polled = api.get_draft_verdict()
    assert polled["ai"]["runes"]["applied"] is True
    assert polled["ai"]["runes"]["applied_mode"] == "manual"


def test_background_champ_select_triggers_verdict_and_retries_failed_auto_runes(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import config
    monkeypatch.setattr(app_gui, "get_ddragon", lambda: SimpleNamespace(champion_name=NAMES.get))
    sess = session()
    rune_payload = {"name": "IA: Lux", "primaryStyleId": 8200, "subStyleId": 8300,
                    "selectedPerkIds": [8229, 8226, 8210, 8237, 8304, 8347, 5008, 5008, 5001]}
    ai_runes = {"lcu_payload": rune_payload, "changed": True}
    api, calls = make_api([sess], {"status": "ok", "headline": "h", "win_condition": "w", "runes": ai_runes, "generated_at": 1})
    api._verdict_bg_keys = set()
    api._apply_lock = threading.Lock()
    api._apply_state_lock = threading.Lock()
    api._last_applied_key = None
    api._phase = "ChampSelect"
    api._auto_runes_enabled = True
    ai_applied = []
    api._lcu = SimpleNamespace(
        get_champ_select_session=lambda: sess,
        get_my_champ_select_status=lambda s: {"is_locked_in": True, "champion_id": 99, "champion_name": "Lux", "role": s["myTeam"][2]["assignedPosition"]},
        apply_rune_page=lambda *args: ai_applied.append(args) or True,
    )
    build_calls = []
    outcomes = [False, True, True]
    api._apply_build_for = lambda champ, cid, role: build_calls.append((champ, cid, role)) or outcomes.pop(0)
    api._apply_executor = ThreadPoolExecutor(max_workers=1)

    try:
        # Evento WebSocket (aunque el usuario esté en otra pestaña): dispara veredicto + auto-runas IA y Lolalytics
        api._handle_champ_select(sess)
        for _ in range(80):
            if calls and not api._verdict_pending and build_calls:
                break
            time.sleep(0.02)
        api._apply_executor.shutdown(wait=True)
        assert len(calls) == 1 and len(ai_applied) == 1
        # Primer intento de _apply_build_for devolvió False -> _last_applied_key se libera para reintentar
        assert api._last_applied_key is None

        api._apply_executor = ThreadPoolExecutor(max_workers=1)
        api._handle_champ_select(sess)
        api._apply_executor.shutdown(wait=True)
        assert len(build_calls) == 2 and api._last_applied_key == (99, "middle")

        # Cambio de rol con el mismo campeón (Lux middle -> Lux support) vuelve a inyectar
        sess_role_swap = session()
        sess_role_swap["myTeam"][2]["assignedPosition"] = "utility"
        api._apply_executor = ThreadPoolExecutor(max_workers=1)
        api._handle_champ_select(sess_role_swap)
        api._apply_executor.shutdown(wait=True)
        assert len(build_calls) == 3 and api._last_applied_key == (99, "utility")
    finally:
        api._apply_executor.shutdown(wait=True)

    # Persistencia de Auto-Runas en config.json
    assert api.set_auto_runes(False) is False
    assert api.get_auto_runes() is False
    assert config.get_setting("auto_runes") is False
    assert api.set_auto_runes(True) is True
    assert config.get_setting("auto_runes") is True
