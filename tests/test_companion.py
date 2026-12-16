import json
from types import SimpleNamespace

import pytest
import config
from companion import CompanionViews, favorite_build, patch_delta
from game_plan import GamePlanService
from hotkey_manager import GlobalHotkeyManager
from lcu_connector import LCUConnector
from lolalytics import LolalyticsClient, LolalyticsUnavailable
from progress import monthly_usage, progress, recent_report, record_profile, usage_event

NOW = 1797000000


def profile():
    return {"account_key": "a", "ranked": {"soloq": {"tier": "GOLD", "division": "I", "lp": 30}},
            "matches": [{"game_id": k, "played_at": NOW - k * 86400, "champion_name": "Lux",
                         "is_remake": k == 3, "win": k == 1, "lane": "middle", "is_sr": True,
                         "kill_participation": None if k == 1 else 50, "kda_ratio": 3, "cs_per_min": 6.0,
                         "allies": [{"name": "not-for-ai"}]} for k in (1, 2, 3, 9)]}


def test_progress_per_account_no_duplicates_or_remakes():
    p = profile()
    record_profile(p, NOW)
    record_profile(p, NOW + 1)
    stats = progress(p, 7, NOW)
    assert stats["current"]["games"] == 2 and stats["current"]["wr"] == 50
    assert stats["current"]["kp"] == 50 and stats["previous"]["games"] == 1
    assert stats["roles"][0]["label"] == "middle" and len(stats["ranks"]) == 1
    assert "not-for-ai" not in str(stats)
    assert progress(p, 30, NOW)["current"]["games"] == 3
    assert progress({"account_key": "b"}, 7, NOW)["current"]["games"] == 0


def test_cached_history_without_dates_excludes_hour_buckets():
    p = profile()
    for row in p["matches"]:
        del row["played_at"]
    r = recent_report(p, NOW)
    assert r["current"]["games"] == 3 and not r["hours"]
    assert r["games"][-1]["game_id"] == 1 and r["ranks"][0]["at"] == NOW


def test_coach_only_receives_aggregates(monkeypatch):
    service = GamePlanService()
    monkeypatch.setattr(service, "provider", lambda: "gemini")
    def answer(provider, task, prompt, body, schema, label):
        assert task == "coach" and "game_id" not in body and "not-for-ai" not in body
        assert "ranks" not in body and "account_key" not in body
        return json.dumps(dict(goal="test", practice="test", pattern="test")), "fixture"
    monkeypatch.setattr(service, "_call_ai", answer)
    assert service.coach(recent_report(profile(), NOW))["model"] == "fixture"


def test_usage_keeps_models_and_cache_tokens_separate():
    usage_event("claude", "c", SimpleNamespace(input_tokens=100, output_tokens=200, cache_read_input_tokens=12,
                                              cache_creation_input_tokens=13))
    for _ in range(2):
        usage_event("gemini", "g", SimpleNamespace(prompt_token_count=100, cached_content_token_count=20,
                                                  candidates_token_count=40, thoughts_token_count=10))
    c, g = monthly_usage({"g": [1, 2, 0, 0]})
    assert c["tokens"] == [100, 200, 12, 13] and c["cost"] is None
    assert g["tokens"] == [160, 100, 40, 0] and g["cost"] == pytest.approx(.00036)


def test_vault_migration_and_rotation(monkeypatch):
    store = {}
    def put(k, v):
        ref = "wincred:" + str(len(store))
        store[ref] = v
        return ref
    assert config.set_setting("gemini_api_key", "example-one")
    monkeypatch.setattr(config.vault, "AVAILABLE", True)
    monkeypatch.setattr(config.vault, "put", put)
    monkeypatch.setattr(config.vault, "get", lambda k, ref: store[ref])
    monkeypatch.setattr(config.vault, "discard", lambda k, ref: store.pop(ref, None))
    config.migrate_secrets()
    assert config.get_setting("gemini_api_key") == "example-one"
    assert config.set_setting("gemini_api_key", "example-two")
    assert list(store.values()) == ["example-two"]
    assert config.set_setting("gemini_api_key", "") and store == {}


def test_favorites_can_select_runes_independently():
    views = CompanionViews()
    assert views.save_favorite("Lux", "middle", False, True)
    a = dict(runes="a", items="popular", games=1, winrate=50)
    b = dict(runes="b", items="alt", games=2, winrate=52)
    data = dict(most_popular=a, highest_winrate=b)
    result = favorite_build(data, "Lux", "middle")["most_popular"]
    assert result["items"] == "popular" and result["runes"] == "b"
    assert favorite_build(data, "Lux", "aram") == data
    assert views.save_favorite("Lux", "middle", False, True, remove=True)
    assert views.get_preferences()["favorites"] == {}


def test_last_known_good_survives_source_format_change():
    source = LolalyticsClient()
    key = "tierlist:all:emerald_plus"
    ok = {"champions": [{"name": "Lux"}]}
    assert source._cached(key, lambda: ok) == ok
    source._cache.clear()
    def unavailable():
        raise LolalyticsUnavailable("fixture")
    saved = source._cached(key, unavailable)
    assert saved["stale_at"] and saved["champions"] == ok["champions"]
    assert "stale_at" not in ok
    source.flush()


def test_patch_changes_only_same_lane():
    data = lambda patch, wr, lane="middle": {"patch": patch, "champions": [
        {"name": "Lux", "lane": lane, "winrate": wr}]}
    assert not patch_delta(data("16.1", 51))["changes"]
    assert patch_delta(data("16.2", 50))["changes"] == {"Lux|middle": -1}
    assert patch_delta(data("16.2", 49))["changes"] == {"Lux|middle": -2}
    assert not patch_delta(data("16.3", 50, "support"))["changes"]


def test_updates_require_newer_release(monkeypatch):
    tag = ["v2.2.2"]
    monkeypatch.setattr("companion.requests.get", lambda *a, **kw: SimpleNamespace(
        status_code=200, raise_for_status=lambda: None, json=lambda: {"tag_name": tag[0]}))
    assert CompanionViews().check_update()["available"]
    tag[0] = "v1.1.0"
    assert not CompanionViews().check_update()["available"]


def test_migrate_cut_shortcut():
    config.set_setting("hotkey", "ctrl+x")
    assert GlobalHotkeyManager.__new__(GlobalHotkeyManager)._load_saved_hotkey() == "ctrl+shift+x"
    assert config.get_setting("hotkey") == "ctrl+shift+x"


def test_reserved_page_and_map_sets(monkeypatch):
    lcu = LCUConnector()
    saved = []
    def request(method, path, **kwargs):
        if "current-summoner" in path:
            return {"summonerId": 7}
        if method == "GET" and "pages" in path:
            return [{"id": 4, "isEditable": True, "name": "IA: mi página personal"}]
        if method == "GET":
            return {"itemSets": [{"title": "Lolalytics - Lux (Mid)"}, {"title": "Personal"}]}
        saved.append((method, kwargs["json"]))
        return True
    monkeypatch.setattr(lcu, "request", request)
    assert lcu.apply_rune_page("Lolalytics - Lux", 8200, 8300, [])
    assert saved[0][0] == "POST" and saved[0][1]["name"] == "LoL Companion"
    assert lcu.inject_item_set_for_champion("Lux", 99, {"most_popular":{"items":{"core":[{"id":3157}]}}}, "aram")
    sets = saved[-1][1]["itemSets"]
    assert len(sets) == 3 and sets[-1]["associatedMaps"] == [12]


def test_monthly_totals_include_legacy_rows_only_once():
    from contextlib import closing
    from datetime import date
    from progress import database
    with closing(database()) as db, db:
        db.execute("INSERT INTO usage VALUES(?,?,?,1,10,10,0,0)", (date.today().isoformat(), "claude", "test"))
    for task in ("picks", "plan", "plan"):
        usage_event("claude", "test", SimpleNamespace(input_tokens=100, output_tokens=50), task)
    rows = monthly_usage({"test": [1, 2, 0, 0]})
    assert len(rows) == 1 and rows[0]["calls"] == 4 and rows[0]["tokens"] == [310, 160, 0, 0]
    assert rows[0]["cost"] == pytest.approx(.00063)
    assert {t["task"]: t["calls"] for t in rows[0]["tasks"]} == {"legacy": 1, "picks": 1, "plan": 2}
