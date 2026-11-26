import json
from types import SimpleNamespace

import app_gui
import game_plan
from game_plan import GamePlanService
from snapshots import SnapshotStore
from tests.test_game_plan import FakeMessages, fake_response, scout


def test_resolve_items_keeps_only_real_items():
    items = GamePlanService.resolve_items({
        "boots": {"name": "Plated Steelcaps", "reason": "Mucho daño físico"},
        "core": ["Liandry's Torment", "Espada Inventada", "zhonyas hourglass", "Liandry's Torment"],
        "situational": [{"name": "Thornmail", "reason": "Anti-curación contra Yuumi"},
                        {"name": "Objeto Falso", "reason": "x"}],
    })
    assert items["boots"]["id"] == 3047 and items["boots"]["reason"] == "Mucho daño físico"
    assert [i["id"] for i in items["core"]] == [6653, 3157]  # inventado y repetido fuera; nombre sin apóstrofe ok
    assert [i["name"] for i in items["situational"]] == ["Thornmail"]
    assert items["core"][0]["icon"].endswith("/img/item/6653.png")
    assert GamePlanService.resolve_items({"boots": {"name": "Nada", "reason": ""}, "core": [], "situational": []}) is None
    assert GamePlanService.resolve_items(None) is None


def test_prompt_includes_base_build_and_catalog(monkeypatch):
    monkeypatch.setattr(game_plan, "get_setting",
                        lambda key, default=None: "sk-ant-test" if key == "anthropic_api_key" else default)
    builds = []

    def provider(champ, role):
        builds.append((champ, role))
        return {"most_popular": {"items": {"starting": [{"name": "Doran's Blade"}],
                                           "core": [{"name": "Liandry's Torment"}, {"name": "Zhonya's Hourglass"}]}}}

    svc = GamePlanService(build_provider=provider)
    data = {"headline": "h", "plan": [{"kind": "lane", "title": "L", "text": "t"}],
            "items": {"boots": {"name": "Mercury's Treads", "reason": "CC rival"}, "core": ["Liandry's Torment"],
                      "situational": [{"name": "Thornmail", "reason": "Sustain de Yuumi"}]}}
    messages = FakeMessages(SimpleNamespace(stop_reason="end_turn", model="m",
                                            content=[SimpleNamespace(type="text", text=json.dumps(data))]))
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(beta=SimpleNamespace(messages=messages)))

    result = svc.get_plan(scout())
    prompt = messages.calls[0]["messages"][0]["content"]
    assert builds == [("Lux", "jungle")]
    assert "Build base de Lolalytics para Lux" in prompt and "core Liandry's Torment, Zhonya's Hourglass" in prompt
    assert "Thornmail" in prompt and "Plated Steelcaps" in prompt  # catálogo del parche
    assert "items" in messages.calls[0]["output_config"]["format"]["schema"]["required"]
    assert result["items"]["boots"]["name"] == "Mercury's Treads"
    assert result["items"]["situational"][0]["reason"] == "Sustain de Yuumi"


def test_inject_ai_item_set(tmp_path):
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._showing_last_game = False
    api._game_snapshot = SnapshotStore("g", directory=str(tmp_path))
    api._last_scout = {"allies": [{"is_me": True, "champion_name": "Lux"}],
                       "enemies": [{"champion_name": "Zed"}, {"champion_name": "Jinx"}]}
    api._last_plan = {"items": GamePlanService.resolve_items({
        "boots": {"name": "Plated Steelcaps", "reason": "AD"}, "core": ["Liandry's Torment"],
        "situational": [{"name": "Thornmail", "reason": "Sustain"}]})}
    calls = []
    api._lcu = SimpleNamespace(get_champion_id=lambda name: 99,
                               inject_custom_item_set=lambda *args: calls.append(args) or True)
    res = api.inject_ai_item_set()
    assert res["ok"] is True
    champ, champ_id, prefix, title, blocks = calls[0]
    assert (champ, champ_id, prefix) == ("Lux", 99, "IA - Lux") and title == "IA - Lux vs Zed, Jinx"
    assert [b["items"][0]["id"] for b in blocks] == ["3047", "6653", "3075"]

    api._last_plan = {"items": None}
    assert api.inject_ai_item_set()["ok"] is False
