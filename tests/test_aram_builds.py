"""Builds de ARAM en la app: build en vivo y runas/Item Set automáticos al fijar campeón."""
import threading
from types import SimpleNamespace

import pytest

import app_gui


def test_live_build_in_aram_starts_from_the_aram_build():
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._last_scout = {"status": "in_game", "game_mode": "ARAM",
                       "allies": [{"is_me": True, "champion_name": "Lux", "assigned_position": ""}]}
    calls = []
    api._lolalytics = SimpleNamespace(
        get_aram_build=lambda champ: calls.append(("aram", champ)) or {
            "most_popular": {"items": {"core": [{"name": "Luden's Echo"}], "situational": [{"name": "Zhonya's Hourglass"}]}}},
        get_champion_build=lambda champ, lane=None: calls.append(("grieta", lane)) or {})
    assert api._live_base_build("Lux") == {"core": ["Luden's Echo"], "situational": ["Zhonya's Hourglass"]}
    assert calls == [("aram", "Lux")]
    api._last_scout = {**api._last_scout, "game_mode": "CLASSIC",
                       "allies": [{"is_me": True, "champion_name": "Lux", "assigned_position": "middle"}]}
    api._live_base_build("Lux")
    assert calls[-1] == ("grieta", "middle")


def test_auto_runes_in_aram_apply_the_aram_runes_and_item_set():
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._apply_lock = threading.Lock()
    applied, item_sets, builds = [], [], []
    aram_build = {"aram": True, "most_popular": {"runes": {"lcu_payload": {
        "name": "Lolalytics - Lux (ARAM)", "primaryStyleId": 8200, "subStyleId": 8000, "selectedPerkIds": [8229]}}}}
    api._lolalytics = SimpleNamespace(
        get_aram_build=lambda champ: builds.append(champ) or aram_build,
        get_champion_build=lambda *a, **k: pytest.fail("en ARAM no se usa la build de la Grieta"))
    api._lcu = SimpleNamespace(
        get_champion_id=lambda name: 99,
        apply_rune_page=lambda name, *rest: applied.append(name) or True,
        inject_item_set_for_champion=lambda champ, cid, build, role_name="": item_sets.append((champ, cid, role_name)) or True,
        request=lambda method, endpoint: {"gameData": {"queue": {"gameMode": "OTRO", "id": 2400}, "map": {"id": 12}}})
    assert api._apply_build_for("Lux", 99, "all", aram=True) is True
    assert builds == ["Lux"] and applied == ["Lolalytics - Lux (ARAM)"] and item_sets == [("Lux", 99, "aram")]

    # La selección de ARAM se reconoce por el banquillo o, si no, por el mapa que dice el cliente
    assert api._is_aram_champ_select({"benchEnabled": True}) is True
    assert api._is_aram_champ_select({}) is True
    api._lcu.request = lambda method, endpoint: {"gameData": {"queue": {"gameMode": "CLASSIC", "id": 420}, "map": {"id": 11}}}
    assert api._is_aram_champ_select({}) is False
