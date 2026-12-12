"""Asesor de picks: rival de línea, counters, picks seguros a ciegas, descarga en segundo plano y hover."""
import time
from types import SimpleNamespace

import app_gui
from pick_advisor import PickAdvisor, blind_risk, find_lane_opponent

# Ids del Data Dragon de prueba (conftest): 99 Lux, 238 Zed, 54 Malphite, 62 Wukong, 222 Jinx


def test_lane_opponent_is_deduced_by_pickrate():
    rates = {("Zed", "middle"): 6.0, ("Zed", "jungle"): 0.5, ("Jinx", "bottom"): 9.0, ("Pantheon", "support"): 3.0,
             ("Pantheon", "middle"): 1.5, ("Pantheon", "top"): 1.0, ("Rell", "support"): 4.0}
    pickrate = lambda champ, lane: rates.get((champ, lane), 0.0)
    assert find_lane_opponent(["Jinx", "Zed"], "middle", pickrate) == {"champion": "Zed", "inferred": True}
    assert find_lane_opponent(["Jinx"], "middle", pickrate) is None          # tu rival aún no eligió
    assert find_lane_opponent(["Pantheon"], "middle", pickrate) is None      # lo más probable: que sea support
    # Con un support de verdad en su equipo, Pantheon pasa a ser tu rival de mid
    assert find_lane_opponent(["Pantheon", "Rell"], "middle", pickrate)["champion"] == "Pantheon"


def test_blind_risk_uses_common_available_counters():
    page = {"Vladimir": {"winrate": 45.0, "games": 3000}, "Syndra": {"winrate": 52.0, "games": 4000},
            "Ahri": {"winrate": 50.0, "games": 5000}, "Singed": {"winrate": 40.0, "games": 200},
            "Zed": {"winrate": 49.0, "games": 2500}}
    risk = blind_risk(page, 52.0, common={"Vladimir", "Syndra", "Ahri", "Zed"})   # Singed: casi nadie lo juega
    assert [c["champion"] for c in risk["counters"]] == ["Vladimir"] and risk["risk"] < -3
    # Con Vladimir baneado (ya no es un rival posible) eres mucho más seguro a ciegas
    safer = blind_risk(page, 52.0, common={"Syndra", "Ahri", "Zed"})
    assert safer["risk"] > risk["risk"] and safer["counters"] == []
    assert blind_risk(page, 52.0, common={"Ahri"}) is None                       # muy pocos datos


MID = [{"name": "Lux", "rank": 1, "winrate": 52.0, "pickrate": 5.0, "tier": "S"},
       {"name": "Malphite", "rank": 2, "winrate": 51.0, "pickrate": 2.0, "tier": "A"},
       {"name": "Zed", "rank": 3, "winrate": 50.0, "pickrate": 6.0, "tier": "A"},
       # Rivales habituales de mid que no están en el Data Dragon de prueba (solo cuentan como rivales posibles)
       {"name": "Syndra", "rank": 4, "winrate": 51.0, "pickrate": 7.0},
       {"name": "Vladimir", "rank": 5, "winrate": 51.0, "pickrate": 4.0},
       {"name": "Ahri", "rank": 6, "winrate": 51.0, "pickrate": 8.0}]
TIERS = {"middle": MID, "bottom": [{"name": "Jinx", "winrate": 52.0, "pickrate": 9.0}],
         "jungle": [{"name": "Wukong", "winrate": 51.0, "pickrate": 4.0}], "top": [], "support": []}
PAGES = {
    # Página de Zed en mid: SU winrate contra cada uno
    ("Zed", "middle"): {"Lux": {"winrate": 46.0, "games": 2000}, "Malphite": {"winrate": 44.0, "games": 900},
                        "Wukong": {"winrate": 40.0, "games": 400}, "Jinx": {"winrate": 30.0, "games": 50}},
    # Páginas de los candidatos: SU winrate contra cada rival
    ("Lux", "middle"): {"Syndra": {"winrate": 49.0, "games": 3000}, "Vladimir": {"winrate": 47.0, "games": 2000},
                        "Ahri": {"winrate": 50.0, "games": 4000}, "Zed": {"winrate": 48.0, "games": 2500}},
    ("Malphite", "middle"): {"Syndra": {"winrate": 51.0, "games": 2000}, "Vladimir": {"winrate": 50.0, "games": 1500},
                             "Ahri": {"winrate": 51.0, "games": 1800}},
}


class LaneLola:
    def __init__(self):
        self.calls = []

    def get_tierlist(self, lane):
        return {"champions": TIERS.get(lane, [])}

    def get_champion_matchups(self, champ, lane):
        self.calls.append((champ, lane))
        return {"matchups": PAGES.get((champ, lane), {})}


class AsyncLola(LaneLola):
    """Como el cliente real: los counters que no están en caché se descargan aparte."""
    def __init__(self):
        super().__init__()
        self.cache = {}

    def cached_champion_matchups(self, champ, lane):
        return self.cache.get((champ, lane))

    def get_champion_matchups(self, champ, lane):
        time.sleep(0.05)
        data = super().get_champion_matchups(champ, lane)
        self.cache[(champ, lane)] = data
        return data


class LCU:
    def request(self, method, path, **kw):
        return {"/lol-champ-select/v1/pickable-champion-ids": [99, 54, 222, 238, 62],
                "/lol-champion-mastery/v1/local-player/champion-mastery": [{"championId": 99, "championPoints": 120000}],
                }.get(path)


def draft(enemies, my_turn=False):
    """Yo en mid (celda 1) y Wukong ya elegido en la jungla; los rivales elegidos son los ids de enemies."""
    return {"localPlayerCellId": 1,
            "myTeam": [{"cellId": 0, "championId": 62, "assignedPosition": "jungle"},
                       {"cellId": 1, "championId": 0, "assignedPosition": "middle"}],
            "theirTeam": [{"cellId": 5 + i, "championId": cid} for i, cid in enumerate(enemies)],
            "actions": [[{"id": 3, "actorCellId": 1, "type": "pick", "completed": False, "isInProgress": my_turn,
                          "isAllyAction": True}]],
            "timer": {"phase": "BAN_PICK"}}


def test_counter_column_when_lane_opponent_picked():
    advice = PickAdvisor(LCU(), LaneLola()).analyze(draft([238]))     # Zed
    assert advice["lane_mode"] == "counter" and advice["lane_opponent"] == {"champion": "Zed", "inferred": True}
    # Los que mejor le ganan a Zed y puedes elegir (Wukong ya es de tu equipo; Jinx: pocas partidas)
    assert [c["champion"] for c in advice["lane"]] == ["Malphite", "Lux"]
    malph = advice["lane"][0]
    assert "56.0% vs Zed" in malph["reasons"] and malph["breakdown"]["matchup"] > 0
    # El matchup también cuenta en las otras listas, y la mejor opción sale de las tres
    lux = next(c for c in advice["pool"] if c["champion"] == "Lux")
    assert "54.0% vs Zed" in lux["reasons"] and lux["breakdown"]["you"] > 0
    assert advice["best"]["champion"] == "Lux" and advice["lane_pending"] is False


def test_counter_column_compares_each_patch_from_my_side():
    """La página es la de Zed: lo de cada parche se da vuelta (el winrate de Malphite contra él)."""
    class PatchLola(LaneLola):
        def get_champion_matchups(self, champ, lane):
            data = super().get_champion_matchups(champ, lane)
            if champ == "Zed":
                data = {"matchups": {**data["matchups"], "Malphite": {
                    "winrate": 44.0, "games": 1900, "change": {"patch": "16.24", "points": -3.0},
                    "patches": [{"patch": "16.24", "winrate": 41.0, "games": 900},
                                {"patch": "16.23", "winrate": 45.0, "games": 8000}]}}}
            return data
    advice = PickAdvisor(LCU(), PatchLola()).analyze(draft([238]))     # Zed
    malph = next(c for c in advice["lane"] if c["champion"] == "Malphite")
    assert malph["matchup"]["opponent"] == "Zed" and malph["matchup"]["winrate"] == 56.0
    assert malph["matchup"]["patches"] == [{"patch": "16.24", "winrate": 59.0, "games": 900},
                                           {"patch": "16.23", "winrate": 55.0, "games": 8000}]
    assert "↑ mejor en 16.24 (+3.0)" in malph["reasons"]                # a Zed le va peor: a Malphite, mejor
    assert advice["data_patches"] == ["16.24", "16.23"]


def test_safe_column_when_picking_blind():
    advice = PickAdvisor(LCU(), LaneLola()).analyze(draft([222]))     # Jinx: tu rival de mid aún no eligió
    assert advice["lane_mode"] == "blind" and advice["lane_opponent"] is None
    assert [c["champion"] for c in advice["lane"]] == ["Malphite", "Lux"]   # Zed: sin página, no se lista
    malph, lux = advice["lane"]
    assert "seguro a ciegas" in malph["reasons"]
    assert "fácil de counterear (Vladimir 47.0%)" in lux["reasons"] and lux["breakdown"]["blind"] < 0
    # Zed no tiene datos: carga con el riesgo típico en vez de salir favorecido
    zed = next(c for c in advice["meta"] if c["champion"] == "Zed")
    assert zed["breakdown"]["blind"] < 0 and zed["blind_risk"] is None


def test_lane_data_loads_in_background_and_ai_waits_for_it():
    lola = AsyncLola()
    advisor = PickAdvisor(LCU(), lola)
    first = advisor.analyze(draft([238], my_turn=True))
    assert first["lane_pending"] is True and first["lane"] == [] and first["auto_ai"] is False   # no bloquea
    for _ in range(100):
        if ("Zed", "middle") in lola.cache:
            break
        time.sleep(0.02)
    ready = advisor.analyze(draft([238], my_turn=True))
    assert ready["lane_pending"] is False and ready["lane"][0]["champion"] == "Malphite"
    assert ready["auto_ai"] is True                                    # ahora sí, con los datos del matchup
    assert lola.calls.count(("Zed", "middle")) == 1                    # una sola descarga


def test_failed_counter_pages_are_not_retried_every_refresh():
    class Broken(LaneLola):
        def get_champion_matchups(self, champ, lane):
            self.calls.append((champ, lane))
            raise ValueError("Lolalytics caído")
    lola = Broken()
    advisor = PickAdvisor(LCU(), lola)
    advisor.analyze(draft([238]))
    advisor.analyze(draft([238]))
    assert lola.calls.count(("Zed", "middle")) == 1


def test_hover_pick_marks_my_pending_pick_without_locking():
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    calls = []
    sess = {"localPlayerCellId": 1,
            "actions": [[{"id": 7, "actorCellId": 1, "type": "ban", "completed": True}],
                        [{"id": 9, "actorCellId": 1, "type": "pick", "completed": False}]]}
    api._lcu = SimpleNamespace(get_champ_select_session=lambda: sess,
                               request=lambda method, path, **kw: calls.append((method, path, kw.get("json"))) or True)
    result = api.hover_pick("Lux")
    assert result["ok"] is True
    assert calls == [("PATCH", "/lol-champ-select/v1/session/actions/9", {"championId": 99})]   # sin /complete
    sess["actions"][1][0]["completed"] = True                          # ya fijaste
    assert api.hover_pick("Lux")["ok"] is False and len(calls) == 1
    api._lcu = SimpleNamespace(get_champ_select_session=lambda: None)  # fuera de la selección
    assert api.hover_pick("Lux")["ok"] is False
