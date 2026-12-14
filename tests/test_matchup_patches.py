"""Matchups combinando parches: la mezcla, el cliente de Lolalytics y lo que ve el asesor de picks."""
import time
from types import SimpleNamespace

import pytest

import lolalytics
from cache import TTLCache
from lolalytics import LolalyticsClient, LolalyticsUnavailable
from matchup_patches import HISTORY_PRIOR_GAMES, combine_patches, flip
from pick_advisor import patches_in, score_candidate


def r(name, wr, games, all_wr=50.0):
    return {"name": name, "slug": name.lower(), "winrate": wr, "all_winrate": all_wr, "games": games}


def page(patch, *rows):
    return {"patch": patch, "rows": list(rows)}


# ------------------------------------------------------------------------------ la mezcla

def test_without_history_the_current_patch_is_kept_as_is():
    mix = combine_patches(page("16.24", r("Leona", 47.3, 900), r("Nami", 52.1, 400)), [])
    assert mix["patch"] == "16.24" and mix["patches"] == [{"patch": "16.24", "games": 1300}]
    assert mix["matchups"]["Leona"] == {"slug": "leona", "winrate": 47.3, "games": 900, "total_games": 900,
                                        "patches": [{"patch": "16.24", "winrate": 47.3, "games": 900}],
                                        "change": None}


def test_new_patch_with_few_games_leans_on_previous_patches():
    """Seraphine vs Rell, como en el 16.24 recién salido: 243 partidas al 44% contra ~8.000 al 50,6%."""
    current = page("16.24", r("Rell", 44.0, 243), r("Nami", 50.0, 1200))
    history = [page("16.23", r("Rell", 50.75, 4589), r("Nami", 50.6, 18000)),
               page("16.22", r("Rell", 50.53, 3503), r("Nami", 50.2, 12000))]
    rell = combine_patches(current, history)["matchups"]["Rell"]
    assert 48.5 < rell["winrate"] < 50.6                         # ni el 44% del parche nuevo ni ignorarlo
    assert rell["games"] == 243 + HISTORY_PRIOR_GAMES          # los anteriores valen como mucho 1.000 partidas
    assert rell["total_games"] == 243 + 4589 + 3503
    assert [p["patch"] for p in rell["patches"]] == ["16.24", "16.23", "16.22"]
    assert rell["change"] is None                               # 243 partidas no bastan para decir que cambió


def test_current_patch_takes_over_as_it_gets_games():
    history = [page("16.23", r("Rell", 50.0, 6000), r("Nami", 50.0, 20000))]
    early = combine_patches(page("16.24", r("Rell", 46.0, 300), r("Nami", 50.0, 3000)), history)
    late = combine_patches(page("16.24", r("Rell", 46.0, 9000), r("Nami", 50.0, 30000)), history)
    assert 48.5 < early["matchups"]["Rell"]["winrate"] < 50.0      # al principio mandan los anteriores
    assert 46.0 < late["matchups"]["Rell"]["winrate"] < 46.5       # con muchas partidas, el actual


def test_opponent_buff_is_applied_to_previous_patches_from_day_one():
    """Si a Rell le subió lo que consigue contra todos (le bajó el «WR de todos»), el matchup viejo se corrige."""
    history = [page("16.23", r("Rell", 50.0, 6000, all_wr=50.0))]
    plain = combine_patches(page("16.24", r("Rell", 50.0, 100, all_wr=50.0)), history)["matchups"]["Rell"]
    buffed = combine_patches(page("16.24", r("Rell", 50.0, 100, all_wr=47.0)), history)["matchups"]["Rell"]
    assert round(plain["winrate"] - buffed["winrate"], 1) == pytest.approx(2.7, abs=0.2)   # ~3 puntos × 1000/1100


def test_owner_change_is_measured_rival_by_rival_not_by_page_composition():
    """Que al principio del parche falten rivales en la página no cuenta como que el campeón empeoró."""
    current = page("16.24", r("Leona", 47.0, 4000), r("Nami", 52.0, 3000))
    history = [page("16.23", r("Leona", 47.0, 30000), r("Nami", 52.0, 20000), r("Sona", 58.0, 9000))]
    mix = combine_patches(current, history)["matchups"]
    assert mix["Sona"]["winrate"] == 58.0 and mix["Sona"]["games"] == HISTORY_PRIOR_GAMES
    assert mix["Leona"]["winrate"] == 47.0 and mix["Nami"]["winrate"] == 52.0


def test_owner_nerf_moves_every_matchup_from_previous_patches():
    current = page("16.24", r("Leona", 45.0, 6000), r("Nami", 50.0, 6000))     # 2 puntos peor contra todos
    history = [page("16.23", r("Leona", 47.0, 30000), r("Nami", 52.0, 20000), r("Sona", 58.0, 9000))]
    sona = combine_patches(current, history)["matchups"]["Sona"]
    assert 56.0 < sona["winrate"] < 57.0                       # el nerf también le toca a Sona (sin datos aún)


def test_a_clear_change_in_the_current_patch_is_flagged():
    history = [page("16.23", r("Rell", 50.0, 6000), r("Nami", 50.0, 20000))]
    current = page("16.24", r("Rell", 44.0, 3000), r("Nami", 50.0, 8000))
    change = combine_patches(current, history)["matchups"]["Rell"]["change"]
    assert change["patch"] == "16.24" and change["points"] < -4


def test_flip_gives_the_matchup_from_the_other_side():
    entry = {"winrate": 47.0, "games": 1300, "patches": [{"patch": "16.24", "winrate": 44.0, "games": 300}],
             "change": {"patch": "16.24", "points": -3.0}}
    other = flip(entry)
    assert other["winrate"] == 53.0 and other["patches"][0]["winrate"] == 56.0 and other["change"]["points"] == 3.0
    assert other["games"] == 1300 and entry["winrate"] == 47.0          # no toca el original


def test_flip_removes_emerald_plus_inflation_and_combines_delta2():
    # En Esmeralda+ (media 51.6%), un matchup 50/50 aparece como 51.6% en la página del rival y delta2=0
    cur = page("16.24", {**r("Lux", 51.6, 1000, all_wr=51.6), "delta2": 0.0})
    hist = [page("16.23", {**r("Lux", 51.6, 5000, all_wr=51.6), "delta2": -0.4})]
    lux = combine_patches(cur, hist)["matchups"]["Lux"]
    assert lux["delta2"] == pytest.approx(-0.2, abs=0.05)
    flipped = flip(lux, avg_winrate=51.6)
    # Al descontar la inflación (+1.6%), el matchup parejo vuelve a 50.0% (no 48.4% "flojo")
    assert flipped["winrate"] == 50.0
    assert flipped["patches"][0]["winrate"] == 50.0
    assert flipped["delta2"] == pytest.approx(0.2, abs=0.05)


# ---------------------------------------------------------------------------- el cliente

class Pages:
    """Lolalytics falso: páginas de counters por parche (None = el actual)."""
    def __init__(self, pages, shown=None):
        self.pages, self.shown, self.calls = pages, shown or {}, []

    def __call__(self, champion, lane, patch=None):
        self.calls.append(patch)
        if isinstance(self.pages.get(patch), Exception):
            raise self.pages[patch]
        rows = self.pages.get(patch, [])
        return {"patch": self.shown.get(patch, patch or "16.24"), "rows": rows}


def client_with(monkeypatch, pages, shown=None, order=("16.24", "16.23", "16.22", "16.21")):
    client = LolalyticsClient()
    fake = Pages(pages, shown)
    monkeypatch.setattr(client, "_fetch_counters_page", fake)
    client._patch_order_cache = list(order)
    return client, fake


def full(name, wr, games, all_wr=50.0):
    return {**r(name, wr, games, all_wr), "delta1": wr - all_wr, "delta2": 0.0, "avatar_url": ""}


def test_client_combines_current_and_two_previous_patches(monkeypatch):
    client, fake = client_with(monkeypatch, {
        None: [full("Rell", 44.0, 243), full("Nami", 50.0, 1200)],
        "16.23": [full("Rell", 50.75, 4589), full("Nami", 50.6, 18000)],
        "16.22": [full("Rell", 50.53, 3503)],
    })
    mix = client.get_champion_matchups("Seraphine", "support")
    assert [p["patch"] for p in mix["patches"]] == ["16.24", "16.23", "16.22"]
    assert 49.0 < mix["matchups"]["Rell"]["winrate"] < 50.6
    assert client.cached_champion_matchups("Seraphine", "support") is mix
    client.get_champion_matchups("Seraphine", "support")
    assert fake.calls == [None, "16.23", "16.22"]                  # todo queda guardado: nada se descarga dos veces


def test_previous_patch_pages_are_kept_for_weeks(monkeypatch):
    client, fake = client_with(monkeypatch, {None: [full("Rell", 44.0, 243)], "16.23": [full("Rell", 50.0, 4000)]})
    client.get_champion_matchups("Seraphine", "support")
    client._cache.clear()                                         # al rato caducan el parche actual y la mezcla
    client._combined.clear()
    client.get_champion_matchups("Seraphine", "support")
    assert fake.calls.count("16.23") == 1 and fake.calls.count(None) == 2
    client._history.flush()
    again = LolalyticsClient()                                     # al volver a abrir la app siguen en disco
    assert again._history.get("patch-counters:seraphine:support:16.23")["rows"][0]["name"] == "Rell"


def test_new_patch_without_data_yet_uses_previous_patches(monkeypatch):
    client, fake = client_with(monkeypatch, {None: [], "16.23": [full("Rell", 50.0, 4000)]})
    mix = client.get_champion_matchups("Seraphine", "support")
    assert mix["matchups"]["Rell"]["winrate"] == 50.0 and mix["matchups"]["Rell"]["patches"][0]["patch"] == "16.23"


def test_no_data_in_any_patch_raises(monkeypatch):
    client, _ = client_with(monkeypatch, {None: []})
    with pytest.raises(LolalyticsUnavailable):
        client.get_champion_matchups("Seraphine", "support")


def test_failed_previous_patch_is_retried_later_not_on_every_refresh(monkeypatch):
    client, fake = client_with(monkeypatch, {None: [full("Rell", 44.0, 243)], "16.23": ValueError("caído"),
                                             "16.22": [full("Rell", 50.0, 3000)]})
    mix = client.get_champion_matchups("Seraphine", "support")
    assert [p["patch"] for p in mix["patches"]] == ["16.24", "16.22"]
    client._combined.clear()
    client.get_champion_matchups("Seraphine", "support")
    assert fake.calls.count("16.23") == 1                         # no se reintenta enseguida
    expires = client._combined._data["matchups:seraphine:support"][0]
    assert expires - time.time() <= lolalytics.HISTORY_RETRY_SECONDS   # la mezcla incompleta dura poco


def test_page_of_another_patch_is_not_counted_twice(monkeypatch):
    """Si Lolalytics no tiene el parche pedido y devuelve el actual, ese parche cuenta como vacío."""
    client, _ = client_with(monkeypatch, {None: [full("Rell", 44.0, 243)], "16.23": [full("Rell", 44.0, 243)]},
                            shown={"16.23": "16.24"})
    mix = client.get_champion_matchups("Seraphine", "support")
    assert [p["patch"] for p in mix["patches"]] == ["16.24"]
    assert client._history.get("patch-counters:seraphine:support:16.23")["rows"] == []


def test_previous_patches_follow_data_dragon_and_cross_the_year(monkeypatch):
    client = LolalyticsClient()
    client._patch_order_cache = ["17.1", "16.24", "16.23"]
    assert client.previous_patches("17.1") == ["16.24", "16.23"]
    assert client.previous_patches("16.24", 1) == ["16.23"]
    client._patch_order_cache = []                                 # sin Data Dragon: el número anterior
    assert client.previous_patches("17.1") == ["16.24", "16.23"]
    assert client.previous_patches("16.5") == ["16.4", "16.3"]
    assert client.previous_patches(None) == []


def test_patch_order_reads_data_dragon_versions(monkeypatch):
    client = LolalyticsClient()
    versions = ["16.24.1", "16.23.1", "16.22.2", "16.22.1", "15.24.1", "0.151.2", "lolpatch_7.20"]
    monkeypatch.setattr(lolalytics.requests, "get", lambda url, timeout=None: SimpleNamespace(json=lambda: versions))
    assert client._patch_order() == ["16.24", "16.23", "16.22", "15.24"]
    assert client.latest_patch() == "16.24"


def test_counters_page_reads_the_patch_it_shows():
    html = ('<html><body><div>EMERALD+ Patch 16.24 vs</div>'
            '<div class="h-[254px]"><a href="/lol/nami/vs/leona/build/"><div class="border-b-[1px]">Leona</div></a>'
            '<div>49.26 % VS Δ 1 -1.2 • Δ 2 -3.1 50.46 % VS 1,080 Games</div></div></body></html>')
    client = LolalyticsClient.__new__(LolalyticsClient)
    client._slugify_champion = lambda name: name.lower()
    seen = []
    client.session = SimpleNamespace(get=lambda url, params=None, timeout=None: seen.append(params) or SimpleNamespace(
        status_code=200, text=html))
    data = client._fetch_counters_page("Nami", "support", "16.23")
    assert seen == [{"lane": "support", "patch": "16.23"}]
    assert data["patch"] == "16.24" and data["rows"][0]["games"] == 1080 and data["rows"][0]["all_winrate"] == 50.46


def test_direct_matchup_uses_the_combined_winrate_and_shows_each_patch(monkeypatch):
    client = LolalyticsClient()
    base = {"my_champion": "Leona", "enemy_champion": "Nunu", "winrate": 46.0, "normalized_delta": -2.0,
            "games": 300, "difficulty": "x", "diff_level": "hard", "tip": "t", "counter_items": [], "counter_notes": []}
    monkeypatch.setattr(client, "_fetch_matchup_analysis", lambda me, enemy, lane: dict(base))
    patches = [{"patch": "16.24", "winrate": 46.0, "games": 300}, {"patch": "16.23", "winrate": 51.0, "games": 9000}]
    combined = {"matchups": {"Nunu & Willump": {"slug": "nunu", "winrate": 50.2, "games": 1300, "total_games": 9300,
                                                "patches": patches, "change": None}}}
    monkeypatch.setattr(client, "get_champion_matchups", lambda champ, lane=None: combined)
    m = client.get_matchup_analysis("Leona", "Nunu", "support")     # nombres distintos: se encuentra por el slug
    assert m["winrate"] == 50.2 and m["current_winrate"] == 46.0 and m["games"] == 9300
    assert m["diff_level"] == "skill" and m["patches"] == patches     # ya no «desfavorable» por 300 partidas
    combined["matchups"]["Nunu & Willump"]["patches"] = patches[:1]   # un solo parche: lo de Lolalytics tal cual
    assert client.get_matchup_analysis("Leona", "Nunu", "support")["winrate"] == 46.0


def test_champ_select_counter_banner_shows_my_winrate_combining_patches():
    from scout import ScoutService
    scout = ScoutService.__new__(ScoutService)
    enemy_page = {"matchups": {
        "Rell": {"slug": "rell", "winrate": 44.0, "games": 1300, "patches": [{"patch": "16.24", "winrate": 40.0, "games": 300}]},
        "Braum": {"slug": "braum", "winrate": 47.0, "games": 2000, "patches": []},
        "Zilean": {"slug": "zilean", "winrate": 30.0, "games": 60, "patches": []},       # muy pocas partidas
        "Lulu": {"slug": "lulu", "winrate": 55.0, "games": 5000, "patches": []}}}
    scout.lolalytics = SimpleNamespace(get_champion_matchups=lambda champ, lane: enemy_page)
    out = scout._counter_suggestions("Nami", "support")
    assert [c["name"] for c in out] == ["Rell", "Braum", "Lulu"]
    assert out[0]["winrate"] == 56.0 and out[0]["patches"][0]["winrate"] == 60.0     # el de Rell contra Nami
    assert out[0]["avatar_url"].endswith("/rell.webp")


# ------------------------------------------------------------------------------ la caché

def test_cache_entry_ttl_and_grouped_saves(tmp_path):
    path = str(tmp_path / "c.json")
    cache = TTLCache(ttl_seconds=3600, path=path, save_delay=30)
    cache.set("corta", 1, ttl=-1)
    cache.set("larga", 2)
    assert cache.get("corta") is None and cache.get("larga") == 2
    assert TTLCache(ttl_seconds=3600, path=path).get("larga") is None   # aún sin escribir (se agrupan)
    cache.flush()
    assert TTLCache(ttl_seconds=3600, path=path).get("larga") == 2


# ----------------------------------------------------------------------- el asesor de picks

def test_pick_reason_says_even_instead_of_weak_for_a_coin_flip_matchup():
    def reasons(wr):
        return score_candidate("Leona", {"winrate": 50.5, "pickrate": 8.0},
                               {"opponent": "Nami", "winrate": wr, "games": 2000}, {})["reasons"]
    assert "parejo vs Nami (49.7%)" in reasons(49.7)            # antes decía «flojo vs Nami (49.7%)»
    assert "flojo vs Nami (47.0%)" in reasons(47.0)
    assert "53.0% vs Nami" in reasons(53.0)


def test_pick_entry_carries_the_matchup_per_patch_and_the_change():
    matchup = {"opponent": "Nami", "winrate": 50.05, "games": 2080, "change": {"patch": "16.24", "points": -3.2},
               "patches": [{"patch": "16.24", "winrate": 46.9, "games": 1080},
                           {"patch": "16.23", "winrate": 50.49, "games": 16205}]}
    entry = score_candidate("Leona", {"winrate": 50.5, "pickrate": 8.0}, matchup, {})
    assert entry["matchup"]["patches"] == matchup["patches"] and entry["matchup"]["winrate"] == 50.0
    assert "↓ peor en 16.24 (-3.2)" in entry["reasons"]


def test_data_patches_newest_first():
    pages = [{"Leona": {"patches": [{"patch": "16.24"}, {"patch": "16.23"}]}},
             {"Nami": {"patches": [{"patch": "16.22"}, {"patch": "16.9"}]}}, {}]
    assert patches_in(pages) == ["16.24", "16.23", "16.22", "16.9"]
