from types import SimpleNamespace

import app_gui
from snapshots import SnapshotStore


def test_snapshot_roundtrip_and_update(tmp_path):
    store = SnapshotStore("demo", directory=str(tmp_path))
    assert store.load() is None
    saved_at = store.save({"a": 1})
    store.update(b=2)
    fresh = SnapshotStore("demo", directory=str(tmp_path))  # como al reabrir la app
    entry = fresh.load()
    assert entry["data"] == {"a": 1, "b": 2} and entry["saved_at"] == saved_at
    fresh.clear()
    assert SnapshotStore("demo", directory=str(tmp_path)).load() is None


def test_snapshot_update_is_atomic_and_isolated(tmp_path):
    store = SnapshotStore("atomic", directory=str(tmp_path))
    store.save({"a": 1})
    loaded = store.load()
    loaded["data"]["mutated"] = True
    # Mutar el dict devuelto por load() no altera la memoria interna del store
    assert "mutated" not in store.load()["data"]
    # Un update no serializable no corrompe ni el disco ni la memoria
    store.update(bad=object())
    assert store.load()["data"] == {"a": 1}
    assert SnapshotStore("atomic", directory=str(tmp_path)).load()["data"] == {"a": 1}
    assert not (tmp_path / "atomic.json.tmp").exists()


def make_api(tmp_path, profile=None, scout=None, plan=None):
    """AppAPI sin hilos ni atajo global, con servicios simulados."""
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._profile_snapshot = SnapshotStore("p", directory=str(tmp_path))
    api._postgame_snapshot = SnapshotStore("pg", directory=str(tmp_path))
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._showing_last_game = False
    api._last_scout = None
    api._profile_service = SimpleNamespace(get_full_profile=lambda: profile[0])
    api._scout = SimpleNamespace(scout_active_match=lambda force=False: scout[0])
    api._game_plan = SimpleNamespace(get_plan=lambda s, force=False: plan[0])
    return api


def test_profile_is_shown_from_cache_when_client_closed(tmp_path):
    profile = [{"status": "connected", "summoner": {"name": "Yo#LAS"}}]
    api = make_api(tmp_path, profile=profile)
    live = api.get_user_profile()
    assert live["from_cache"] is False and live["saved_at"]

    profile[0] = {"status": "disconnected", "message": "Abre el cliente"}
    offline = api.get_user_profile()
    assert offline["status"] == "connected" and offline["from_cache"] is True
    assert offline["summoner"]["name"] == "Yo#LAS" and offline["offline_message"] == "Abre el cliente"


def test_profile_without_cache_stays_disconnected(tmp_path):
    api = make_api(tmp_path, profile=[{"status": "disconnected", "message": "Abre el cliente"}])
    assert api.get_user_profile()["status"] == "disconnected"


GAME = {"status": "in_game", "allies": [{"champion_id": 62, "is_me": True}], "enemies": [{"champion_id": 54}]}
PLAN = {"status": "ok", "plan": [{"kind": "lane", "title": "LÍNEA", "text": "x"}], "headline": "h", "cached": False}


def test_last_game_stays_after_it_ends_with_its_plan(tmp_path):
    scout, plan_calls = [dict(GAME)], []
    api = make_api(tmp_path, scout=scout, plan=[PLAN])
    api._game_plan = SimpleNamespace(get_plan=lambda s, force=False: plan_calls.append(force) or PLAN)

    assert api.get_lobby_scout()["status"] == "in_game"
    assert api.get_game_plan()["status"] == "ok"

    scout[0] = {"status": "idle", "allies": [], "enemies": []}
    last = api.get_lobby_scout()
    assert last["status"] == "last_game" and last["allies"] == GAME["allies"] and last["saved_at"]
    # La estrategia guardada se muestra sin volver a llamar a la IA
    shown = api.get_game_plan()
    assert shown["status"] == "ok" and shown["cached"] is True and plan_calls == [False]


def test_last_game_without_plan_does_not_call_ai(tmp_path):
    scout = [dict(GAME)]
    api = make_api(tmp_path, scout=scout, plan=[PLAN])
    api.get_lobby_scout()
    scout[0] = {"status": "disconnected"}
    api.get_lobby_scout()
    api._game_plan = SimpleNamespace(get_plan=lambda s, force=False: (_ for _ in ()).throw(AssertionError("sin IA")))
    assert api.get_game_plan()["status"] == "waiting"


def test_new_champ_select_replaces_last_game_and_clear_works(tmp_path):
    scout = [dict(GAME)]
    api = make_api(tmp_path, scout=scout)
    api.get_lobby_scout()
    scout[0] = {"status": "champ_select", "allies": [], "enemies": []}
    assert api.get_lobby_scout()["status"] == "champ_select"
    scout[0] = {"status": "idle"}
    assert api.get_lobby_scout()["status"] == "last_game"
    api.clear_last_game()
    assert api.get_lobby_scout()["status"] == "idle"


def test_new_game_does_not_inherit_previous_plan(tmp_path):
    scout = [dict(GAME)]
    api = make_api(tmp_path, scout=scout, plan=[PLAN])
    api.get_lobby_scout()
    api.get_game_plan()
    scout[0] = {"status": "in_game", "allies": [{"champion_id": 99, "is_me": True}], "enemies": [{"champion_id": 1}]}
    api.get_lobby_scout()
    assert api._game_snapshot.load()["data"]["game_plan"] is None


def test_one_automatic_plan_per_game(tmp_path):
    scout = [dict(GAME)]
    calls = []
    api = make_api(tmp_path, scout=scout)
    api._game_plan = SimpleNamespace(get_plan=lambda s, force=False: calls.append(force) or dict(PLAN))
    api.get_lobby_scout()
    assert api.get_game_plan()["status"] == "ok"
    # Cambian las posiciones confirmadas: no se vuelve a pedir sola, solo se avisa
    scout[0] = {**GAME, "enemies": [{"champion_id": 54, "champion_name": "Malphite", "assigned_position": "top"}]}
    api.get_lobby_scout()
    again = api.get_game_plan()
    assert again["cached"] is True and again["roles_changed"] is True and calls == [False]
    # «Regenerar» sí consulta
    api.get_game_plan(force=True)
    assert calls == [False, True] and api.get_game_plan()["roles_changed"] is False


def test_failed_automatic_plan_is_not_retried_alone(tmp_path):
    scout, calls = [dict(GAME)], []
    api = make_api(tmp_path, scout=scout)
    api._game_plan = SimpleNamespace(get_plan=lambda s, force=False: calls.append(force) or {"status": "error", "message": "429"})
    api.get_lobby_scout()
    api.get_game_plan()
    assert api.get_game_plan()["status"] == "error" and calls == [False]


def test_waits_for_confirmed_positions_before_spending_the_call(tmp_path):
    inferred = {**GAME, "enemies": [{"champion_id": 54, "champion_name": "Malphite", "assigned_position": "top",
                                    "position_inferred": True}]}
    scout, calls = [inferred], []
    api = make_api(tmp_path, scout=scout)
    api._game_plan = SimpleNamespace(get_plan=lambda s, force=False: calls.append(force) or dict(PLAN))
    api.get_lobby_scout()
    assert api.get_game_plan()["status"] == "waiting" and calls == []
    api._auto_plan["seen"] -= app_gui.AppAPI.POSITION_WAIT_SECONDS   # pasó el tiempo de espera
    assert api.get_game_plan()["status"] == "ok" and calls == [False]


def test_archive_even_forced_is_read_only_and_new_game_id_resets_plan(tmp_path):
    scout = [{**GAME, "game_id": 41}]
    api = make_api(tmp_path, scout=scout)
    calls = []
    api._game_plan = SimpleNamespace(get_plan=lambda s, force=False: calls.append(force) or PLAN)
    api.get_lobby_scout()
    api.get_game_plan()
    scout[0] = {"status": "idle"}
    api.get_lobby_scout()
    assert api.get_game_plan(force=True)["cached"] and not api.inject_ai_item_set()["ok"]
    assert calls == [False]
    scout[0] = {**GAME, "game_id": 42}
    api.get_lobby_scout()
    assert not api.clear_last_game()
    api.get_game_plan()
    assert calls == [False, False]


def test_delayed_plan_cannot_overwrite_next_match(tmp_path):
    scout = [{**GAME, "game_id": 41}]
    api = make_api(tmp_path, scout=scout)
    api.get_lobby_scout()

    def delayed(s, force=False):
        scout[0] = {**GAME, "game_id": 42}
        api.get_lobby_scout()
        return PLAN

    api._game_plan = SimpleNamespace(get_plan=delayed)
    assert api.get_game_plan()["status"] == "waiting"
    assert api._game_snapshot.load()["data"]["game_plan"] is None
