from types import SimpleNamespace
import threading

from app_gui import AppAPI
from lcu_connector import LCUConnector
from game_plan import GamePlanService


def test_full_pages_never_overwrites_personal_page(monkeypatch):
    lcu = LCUConnector()
    calls = []
    def request(method, path, **kwargs):
        calls.append(method)
        if method == "GET":
            return [{"id": 21, "name": "Personal", "isEditable": True, "current": True}]
    monkeypatch.setattr(lcu, "request", request)
    assert not lcu.apply_rune_page("Lolalytics - Lux", 8200, 8300, [])
    assert calls == ["GET", "POST"]


def test_map_filter_and_potion_count(fake_ddragon):
    fake_ddragon._data["items"][8888] = {"purchasable": True, "sr": False, "aram": True,
                                       "gold": 900, "name": "Guardian Test"}
    fake_ddragon._data["items"][1055] = {**fake_ddragon._data["items"][1055], "aram": False}
    build = {"most_popular": {"items": {"starting": [{"id": i} for i in (8888, 1055, 2003, 2003)]}}}
    lcu = LCUConnector()
    assert lcu.create_item_set_blocks(build, "ARAM")[0]["items"] == [
        {"id": "8888", "count": 1}, {"id": "2003", "count": 2}]
    assert lcu.create_item_set_blocks(build, "Mid")[0]["items"][1]["count"] == 2
    assert GamePlanService._resolve_starting(["Guardian Test"], "ARAM")[0]["id"] == 8888
    assert not GamePlanService._resolve_starting(["Guardian Test"], "CLASSIC")


def test_partial_install():
    api = AppAPI.__new__(AppAPI)
    api._apply_lock = threading.Lock()
    page = dict(name="Lolalytics - Lux", primaryStyleId=8200, subStyleId=8300, selectedPerkIds=[])
    api._lolalytics = SimpleNamespace(get_champion_build=lambda *a, **k:
        {"most_popular": {"runes": {"lcu_payload": page}}})
    for r, i in [(True, False), (False, True), (False, False), (True, True)]:
        api._lcu = SimpleNamespace(apply_rune_page=lambda *a: r, get_champion_id=lambda name: 99,
                                  inject_item_set_for_champion=lambda *a, **k: i)
        result = api.apply_runes_and_items("Lux", "middle", False)
        assert (result["runes"], result["items"], result["ok"]) == (r, i, r and i)
