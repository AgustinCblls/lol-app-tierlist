"""Perfil de counters de la pestaña de builds: lectura de la tabla de Lolalytics y listas de la API."""
from types import SimpleNamespace

import pytest

import app_gui
from lolalytics import LolalyticsClient
from matchup_patches import combine_patches


def card(slug, name, wr, d1, d2, all_wr, games):
    return (f'<div class="h-[254px] w-[90px]"><a href="/lol/blitzcrank/vs/{slug}/build/">'
            f'<div class="border-b-[1px]">{name}</div></a>'
            f'<div>{wr}<span>%</span> VS</div><div>Δ<sub>1</sub> {d1} • Δ<sub>2</sub> {d2}</div>'
            f'<div>{all_wr}<span>%</span> VS</div><div>{games} Games</div></div>')


def test_counters_page_reads_wr_vs_all_champs_wr_deltas_and_games():
    html = "<html><body>" + card("zac", "Zac", "46.32", "-3.46", "-7.98", "49.78", "326") \
        + card("leona", "Leona", "48.39", "1.89", "-2.64", "46.5", "12,274") + "</body></html>"
    client = LolalyticsClient.__new__(LolalyticsClient)
    client.BASE_URL = "https://lolalytics.com/lol"
    client._slugify_champion = lambda name: name.lower()
    client.session = SimpleNamespace(get=lambda url, params=None, timeout=None: SimpleNamespace(
        status_code=200, text=html))
    data = client._fetch_champion_counters("Blitzcrank", "support")
    zac, leona = data["rows"]
    assert zac == {"name": "Zac", "slug": "zac", "winrate": 46.32, "all_winrate": 49.78, "delta1": -3.46,
                   "delta2": -7.98, "games": 326, "avatar_url": "https://cdn5.lolalytics.com/champx46/zac.webp"}
    assert leona["games"] == 12274 and leona["delta1"] == 1.89
    assert data["matchups"]["Zac"] == {"winrate": 46.32, "games": 326}      # lo que usa el asesor de picks


def row(name, wr, games, all_wr=50.0):
    return {"name": name, "slug": name.lower(), "winrate": wr, "all_winrate": all_wr, "delta1": wr - all_wr,
            "delta2": 0.0, "games": games}


def profile_api(rows, history=(), lanes=None, current_ok=True):
    """La API con un Lolalytics falso: la página del parche actual (rows) y las de los anteriores."""
    def matchups(champ, lane):
        if lanes is not None:
            lanes.append(lane)
        return combine_patches({"patch": "16.24", "rows": rows}, list(history))

    def counters(champ, lane):
        if not current_ok:
            raise ValueError("sin datos del parche actual")
        return {"rows": rows}
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)
    api._lolalytics = SimpleNamespace(get_champion_viable_roles=lambda champ: ["support"],
                                      get_champion_matchups=matchups, get_champion_counters=counters)
    return api


def test_counter_profile_lists_best_and_worst_with_enough_games_and_main_lane():
    rows = [row("Zac", 45.0, 80), row("Leona", 47.0, 9000), row("Nami", 55.0, 3000), row("Sona", 52.0, 500)]
    lanes = []
    api = profile_api(rows, lanes=lanes)
    profile = api.get_champion_counter_profile("Blitzcrank", "all")
    assert profile["status"] == "ok" and profile["lane"] == "support" and lanes == ["support"]
    assert [r["name"] for r in profile["best"]] == ["Nami", "Sona", "Leona"]     # Zac: menos de 100 partidas
    assert [r["name"] for r in profile["worst"]] == ["Leona", "Sona", "Nami"]
    assert [r["name"] for r in profile["rows"]] == ["Leona", "Nami", "Sona", "Zac"]   # tabla: todos, por partidas
    nami = profile["best"][0]
    # Sin parches anteriores, el combinado es el del parche actual
    assert nami["combined"] == 55.0 and nami["winrate"] == 55.0 and nami["delta1"] == 5.0
    assert nami["avatar_url"].endswith("/nami.webp")
    api.get_champion_counter_profile("Blitzcrank", "mid")
    assert lanes[-1] == "middle"


def test_counter_profile_error():
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)

    def fail(champ, lane):
        raise ValueError("caído")
    api._lolalytics = SimpleNamespace(get_champion_matchups=fail, get_champion_counters=fail)
    assert api.get_champion_counter_profile("Blitzcrank", "support")["status"] == "error"


def test_counter_profile_skips_rare_picks_in_big_lanes():
    rows = [row("Ziggs", 67.0, 134), row("Leona", 48.0, 60000), row("Nami", 53.0, 40000)]
    profile = profile_api(rows).get_champion_counter_profile("Blitzcrank", "support")
    assert [r["name"] for r in profile["best"]] == ["Nami", "Leona"]     # Ziggs: menos del 0,3% de las partidas
    ziggs = next(r for r in profile["rows"] if r["name"] == "Ziggs")
    assert len(profile["rows"]) == 3 and ziggs["reliable"] is False      # solo sale (atenuado) en la tabla


def test_counter_profile_combines_patches_and_keeps_rivals_without_current_data():
    """Parche recién salido: Nami tiene pocas partidas y Sona aún ninguna; los anteriores completan."""
    rows = [row("Leona", 47.0, 4000), row("Nami", 40.0, 120)]
    old = {"patch": "16.23", "rows": [row("Leona", 47.0, 30000), row("Nami", 52.0, 20000), row("Sona", 54.0, 9000)]}
    profile = profile_api(rows, history=[old]).get_champion_counter_profile("Blitzcrank", "support")
    assert profile["patch"] == "16.24" and [p["patch"] for p in profile["patches"]] == ["16.24", "16.23"]
    by_name = {r["name"]: r for r in profile["rows"]}
    nami, sona = by_name["Nami"], by_name["Sona"]
    # 120 partidas al 40% no tumban un matchup que en el parche anterior era del 52%
    assert 49.0 < nami["combined"] < 52.0 and nami["winrate"] == 40.0
    assert [p["patch"] for p in nami["patches"]] == ["16.24", "16.23"]
    # Sona solo tiene datos del parche anterior: entra igual (con lo que cambió Blitzcrank), sin columnas del actual
    assert 53.5 < sona["combined"] <= 54.0 and sona["winrate"] is None and sona["games"] == 0
    assert sona["total_games"] == 9000 and sona["avatar_url"].endswith("/sona.webp")
    assert profile["best"][0]["name"] == "Sona"


def test_counter_profile_without_current_patch_data_uses_previous_patches():
    old = {"patch": "16.23", "rows": [row("Leona", 47.0, 30000), row("Nami", 52.0, 20000)]}
    profile = profile_api([], history=[old], current_ok=False).get_champion_counter_profile("Blitzcrank", "support")
    assert profile["status"] == "ok" and [r["name"] for r in profile["best"]] == ["Nami", "Leona"]
    assert profile["best"][0]["combined"] == 52.0 and profile["best"][0]["winrate"] is None


def test_counter_explorer_lists_five_each_combining_patches_on_the_default_lane():
    """Pestaña Matchups: el explorador usa el winrate combinado y la línea por defecto, como la comparación 1v1."""
    rows = [row("Zac", 45.0, 80), row("Leona", 47.0, 9000), row("Nami", 55.0, 3000), row("Sona", 52.0, 500),
            row("Rell", 49.0, 2000), row("Braum", 50.5, 2500), row("Taric", 51.0, 700)]
    old = {"patch": "16.23", "rows": [row("Nami", 51.0, 40000)]}
    lanes = []
    data = profile_api(rows, history=[old], lanes=lanes).get_champion_counters("Blitzcrank")
    assert lanes == [None] and [p["patch"] for p in data["patches"]] == ["16.24", "16.23"]
    assert [c["name"] for c in data["worst"]] == ["Leona", "Rell", "Braum", "Taric", "Sona"]   # 5 y sin Zac
    assert [c["name"] for c in data["best"]] == ["Nami", "Sona", "Taric", "Braum", "Rell"]
    nami = data["best"][0]
    assert 52.5 <= nami["winrate"] < 55.0 and nami["current_winrate"] == 55.0 and nami["games"] == 43000
    assert [p["patch"] for p in nami["patches"]] == ["16.24", "16.23"] and nami["avatar_url"].endswith("/nami.webp")


def test_counter_explorer_error_rejects_so_the_tab_shows_it():
    api = app_gui.AppAPI.__new__(app_gui.AppAPI)

    def fail(champ, lane):
        raise ValueError("caído")
    api._lolalytics = SimpleNamespace(get_champion_matchups=fail, get_champion_counters=fail)
    with pytest.raises(RuntimeError):
        api.get_champion_counters("Blitzcrank")
