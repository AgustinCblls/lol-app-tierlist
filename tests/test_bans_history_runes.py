import json
from types import SimpleNamespace

import game_plan
from game_plan import GamePlanService
from pick_advisor import PickAdvisor, parse_draft, score_ban, score_candidate, summarize_history

NAMES = {99: "Lux", 238: "Zed", 54: "Malphite", 62: "Wukong", 222: "Jinx"}


# ------------------------------------------------------------------ baneos

def ban_session(my_ban_done=False):
    """Fase de baneos: mi baneo (celda 1) en curso; un aliado (celda 0) mira a Malphite."""
    return {
        "localPlayerCellId": 1,
        "myTeam": [{"cellId": 0, "championId": 0, "championPickIntent": 54, "assignedPosition": "top"},
                   {"cellId": 1, "championId": 0, "assignedPosition": "middle"}],
        "theirTeam": [],
        "actions": [[{"actorCellId": 1, "type": "ban", "completed": my_ban_done, "isInProgress": not my_ban_done,
                      "isAllyAction": True, "championId": 0}],
                    [{"actorCellId": 1, "type": "pick", "completed": False, "isInProgress": False, "isAllyAction": True}]],
        "timer": {"phase": "BAN_PICK"},
    }


def test_parse_draft_detects_my_ban():
    d = parse_draft(ban_session(), NAMES.get)
    assert d["my_ban_pending"] is True and d["my_ban_turn"] is True
    assert parse_draft(ban_session(my_ban_done=True), NAMES.get)["my_ban_pending"] is False


def test_score_ban_uses_meta_and_threat_to_my_mains():
    pool = {"Lux": {"Zed": {"winrate": 45.0, "games": 900}}}
    zed = score_ban("Zed", {"winrate": 52.0, "tier": "S"}, pool)
    assert zed["reasons"][0] == "tu Lux tiene 45.0% contra él" and "52.0% WR en tu línea" in zed["reasons"]
    assert zed["score"] == round(2.0 + 5.0 * 1.2, 2)
    assert score_ban("Jinx", {"winrate": 49.0}, pool)["score"] == -1.0


class FakeLCU:
    def __init__(self, history=None):
        self.responses = {
            "/lol-champ-select/v1/pickable-champion-ids": [99, 54, 222, 238, 62],
            "/lol-champion-mastery/v1/local-player/champion-mastery":
                [{"championId": 99, "championPoints": 300000}, {"championId": 222, "championPoints": 200000}],
            "/lol-summoner/v1/current-summoner": {"puuid": "me"},
        }
        self.history = history or []
        self.calls = []

    def request(self, method, path, **kw):
        self.calls.append(path)
        if path.startswith("/lol-match-history/"):
            start = int(path.split("begIndex=")[1].split("&")[0])
            return {"games": {"games": self.history[start:start + 20]}}
        return self.responses.get(path)


class FakeLola:
    def get_tierlist(self, lane):
        return {"champions": [{"name": "Lux", "rank": 1, "winrate": 51.0, "tier": "S"},
                              {"name": "Zed", "rank": 2, "winrate": 52.0, "tier": "S", "banrate": 15.0},
                              {"name": "Malphite", "rank": 3, "winrate": 53.0, "tier": "S"},
                              {"name": "Jinx", "rank": 4, "winrate": 49.0, "tier": "B"}]}

    def get_champion_counters(self, champ, lane):
        return {"matchups": {"Zed": {"winrate": 44.0, "games": 800}} if champ == "Lux" else {}}


def game(champ_id, win, queue=420):
    return {"queueId": queue, "mapId": 11, "participants": [{"championId": champ_id, "stats": {"win": win}}]}


def test_bans_suggested_without_teammate_hover():
    advice = PickAdvisor(FakeLCU(), FakeLola()).analyze(ban_session())
    bans = [b["champion"] for b in advice["ban_suggestions"]]
    assert bans[0] == "Zed"                 # fuerte y le gana a tu Lux
    assert "Malphite" not in bans           # lo está mirando un aliado
    assert len(bans) <= 3
    # Fuera de tu baneo no se calculan
    assert PickAdvisor(FakeLCU(), FakeLola()).analyze(ban_session(my_ban_done=True))["ban_suggestions"] == []


# ---------------------------------------------------------------- historial

def test_summarize_history_only_summoners_rift():
    data = {"games": {"games": [game(222, True), game(222, False), game(99, True, queue=450),
                                {"mapId": 12, "participants": [{"championId": 99, "stats": {"win": True}}]}]}}
    assert summarize_history(data, NAMES.get) == {"Jinx": {"games": 2, "wins": 1}}


def test_history_changes_pool_order_and_reasons():
    jinx_bad = score_candidate("Jinx", None, {}, {}, 300000, True, {"games": 20, "wins": 8})
    assert jinx_bad["reasons"][0] == "solo 40% en tus últimas 20"
    lux_good = score_candidate("Lux", None, {}, {}, 100000, True, {"games": 10, "wins": 7})
    assert lux_good["reasons"][0] == "70% en tus últimas 10"
    few = score_candidate("Lux", None, {}, {}, 100000, True, {"games": 3, "wins": 3})
    assert not any("últimas" in r for r in few["reasons"])   # pocas partidas: no cuenta


def test_advisor_reads_history_pages_once():
    history = [game(222, False)] * 18 + [game(222, True)] * 2 + [game(99, True)] * 10
    lcu = FakeLCU(history)
    advisor = PickAdvisor(lcu, FakeLola())
    advice = advisor.analyze(ban_session(my_ban_done=True))
    jinx = next(c for c in advice["pool"] if c["champion"] == "Jinx")
    assert jinx["history"] == {"games": 20, "wins": 2} and "solo 10% en tus últimas 20" in jinx["reasons"]
    pages = [c for c in lcu.calls if c.startswith("/lol-match-history/")]
    advisor.analyze(ban_session(my_ban_done=True))
    assert len([c for c in lcu.calls if c.startswith("/lol-match-history/")]) == len(pages)  # caché


# -------------------------------------------------------------------- runas

BASE = {"champion": "Lux", "role": "Mid", "primary_style": "Sorcery", "keystone": "Arcane Comet",
        "primary": ["Manaflow Band", "Transcendence", "Scorch"], "secondary_style": "Inspiration",
        "secondary": ["Magical Footwear", "Biscuit Delivery"], "shard_ids": [5008, 5008, 5011]}


def ai_page(**over):
    page = {"primary_style": "Sorcery", "keystone": "Summon Aery", "primary": ["Scorch", "Nimbus Cloak", "Transcendence"],
            "secondary_style": "Inspiration", "secondary": ["Cosmic Insight", "Magical Footwear"], "reason": "más poke"}
    page.update(over)
    return page


def test_resolve_runes_builds_valid_page_in_slot_order():
    r = GamePlanService.resolve_runes(ai_page(), BASE)
    assert r["keystone"]["name"] == "Summon Aery" and [p["name"] for p in r["primary"]] == ["Nimbus Cloak", "Transcendence", "Scorch"]
    assert r["lcu_payload"]["selectedPerkIds"] == [8214, 8275, 8210, 8237, 8304, 8347, 5008, 5008, 5011]
    assert r["lcu_payload"]["primaryStyleId"] == 8200 and r["lcu_payload"]["subStyleId"] == 8300
    assert r["changed"] is True
    same = GamePlanService.resolve_runes(ai_page(keystone="Arcane Comet", primary=["Manaflow Band", "Transcendence", "Scorch"],
                                                 secondary=["Magical Footwear", "Biscuit Delivery"]), BASE)
    assert same["changed"] is False


def test_resolve_runes_rejects_invalid_pages():
    bad = [ai_page(keystone="Scorch"),                                  # no es piedra angular
           ai_page(primary=["Scorch", "Gathering Storm", "Transcendence"]),  # dos de la misma fila
           ai_page(secondary=["Magical Footwear", "Nimbus Cloak"]),     # runa de otro árbol
           ai_page(secondary_style="Sorcery"),                          # mismo árbol dos veces
           ai_page(keystone="Inventada")]
    assert all(GamePlanService.resolve_runes(p, BASE) is None for p in bad)
    assert GamePlanService.resolve_runes(ai_page(), None) is None      # sin fragmentos base no se inyecta


def test_base_rune_page_from_lolalytics():
    runes = {"lcu_payload": {"primaryStyleId": 8200, "subStyleId": 8300,
                             "selectedPerkIds": [8229, 8226, 8210, 8237, 8304, 8345, 5008, 5008, 5011]}}
    base = GamePlanService.base_rune_page(runes, "Lux", "Mid")
    assert base == BASE


def test_analyze_draft_returns_runes_and_sends_catalog(monkeypatch):
    monkeypatch.setattr(game_plan, "get_setting", lambda key, default=None: "AQ.k" if key == "gemini_api_key" else default)
    svc = GamePlanService()
    answer = {"headline": "h", "win_condition": "w", "power_curve": "p", "synergies": "s", "danger": "d", "lanes": [],
              "runes": ai_page()}
    calls = []
    models = SimpleNamespace(generate_content=lambda **kw: calls.append(kw) or SimpleNamespace(text=json.dumps(answer)))
    monkeypatch.setattr(svc, "_get_client", lambda provider: SimpleNamespace(models=models))
    verdict = {"label": "Parejo", "score": 0.0, "lanes": [], "allies_comp": {}, "enemies_comp": {}, "alerts": []}
    result = svc.analyze_draft(verdict, BASE)
    assert result["runes"]["keystone"]["name"] == "Summon Aery"
    prompt = calls[0]["contents"]
    assert "Página base de Lolalytics: Sorcery — Arcane Comet" in prompt and "- Sorcery: Arcane Comet, Summon Aery |" in prompt


def test_global_bans_most_banned_and_absurd_winrate():
    from pick_advisor import global_bans
    overall = {"champions": [{"name": "Zed", "banrate": 30.0, "winrate": 50.5, "lane": "middle", "tier": "A"},
                             {"name": "Malphite", "banrate": 20.0, "winrate": 52.0, "lane": "top"},
                             {"name": "Lux", "banrate": 12.0, "winrate": 51.0, "lane": "support"},
                             {"name": "Jinx", "banrate": 3.0, "winrate": 52.0, "lane": "bottom"}]}
    lanes = {"jungle": {"average_winrate": 51.5, "champions": [
                 {"name": "Wukong", "winrate": 55.0, "pickrate": 4.0, "tier": "S+"},
                 {"name": "Jinx", "winrate": 58.0, "pickrate": 0.3}]},          # nicho: no cuenta
             "bottom": {"average_winrate": 51.5, "champions": [{"name": "Jinx", "winrate": 52.0, "pickrate": 9.0}]}}
    out = global_bans(overall, lanes, skip=lambda n: n == "Malphite")       # Malphite: lo mira un aliado
    assert [b["champion"] for b in out["most_banned"]] == ["Zed", "Lux"]    # Jinx: poco baneada
    assert out["most_banned"][0]["reasons"][0] == "30.0% de baneo"
    assert [b["champion"] for b in out["op"]] == ["Wukong"]
    assert out["op"][0]["lane_name"] == "Jungla" and "+3.5 sobre la media" in out["op"][0]["reasons"][0]


def test_analyze_returns_global_bans_only_in_ban_phase():
    advice = PickAdvisor(FakeLCU(), FakeLola()).analyze(ban_session())
    assert set(advice["ban_global"]) == {"most_banned", "op"}
    lane = {b["champion"] for b in advice["ban_suggestions"]}
    assert not lane & {b["champion"] for b in advice["ban_global"]["most_banned"] + advice["ban_global"]["op"]}
    done = PickAdvisor(FakeLCU(), FakeLola()).analyze(ban_session(my_ban_done=True))
    assert done["ban_global"] == {"most_banned": [], "op": []}
