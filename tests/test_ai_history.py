import ai_history
import ddragon
from ai_history import AIHistory

T0 = 1_800_000_000.0


def make(tmp_path):
    return AIHistory(str(tmp_path / "ai_history.json"))


def add(history, at, kind, **fields):
    history.record(kind, **fields)
    history._load()[-1]["at"] = at   # como si se hubiera pedido en ese momento


def game(game_id, created, champion="Zed", win=True, duration=1800):
    return {"game_id": game_id, "created": created, "duration": duration, "champion": champion, "win": win}


def test_advice_is_matched_to_its_game_and_summarized(tmp_path):
    h = make(tmp_path)
    add(h, T0, "picks", provider="gemini", model="gemini-3.5-flash-lite", suggestion="Zed")
    add(h, T0 + 60, "draft", provider="gemini", model="gemini-3.5-flash-lite", champion="Zed")
    add(h, T0 + 150, "plan", provider="claude", model="claude-opus-5-5", champion="Zed")
    h._save()
    assert h.pending() == 3
    games = [game(2, T0 + 120), game(1, T0 - 3000, champion="Lux", win=False)]
    assert h.resolve(games, now=T0 + 3600) == 3
    summary = make(tmp_path).summary()   # leído otra vez del disco
    assert summary["games"] == 1 and summary["wins"] == 1 and summary["pending"] == 0
    # El modelo de la partida es el de la estrategia
    assert summary["by_model"] == [{"model": "claude-opus-5-5", "provider": "claude", "games": 1, "wins": 1}]
    assert summary["picks"] == {"followed": {"games": 1, "wins": 1}, "other": {"games": 0, "wins": 0}}


def test_other_champion_or_far_games_do_not_match(tmp_path):
    h = make(tmp_path)
    add(h, T0, "plan", champion="Lux", model="m")
    # La más cercana es con otro campeón y la de Lux empezó dos horas después
    assert h.resolve([game(1, T0 - 60, champion="Zed"), game(2, T0 + 7200, champion="Lux")], now=T0 + 7300) == 0
    assert h.pending() == 1
    # Pasadas 6 horas sin su partida, la consulta queda sin partida y no cuenta
    assert h.resolve([game(3, T0 + 30000, champion="Lux")], now=T0 + 7 * 3600) == 1
    summary = h.summary()
    assert summary["games"] == 0 and summary["pending"] == 0
    # Sin historial (cliente cerrado) no se da nada por perdido
    add(h, T0, "plan", champion="Lux", model="m")
    assert h.resolve([], now=T0 + 10 * 3600) == 0 and h.pending() == 1


def test_remakes_do_not_count_and_picks_not_followed(tmp_path):
    h = make(tmp_path)
    add(h, T0, "picks", suggestion="Ahri", model="m")
    add(h, T0 + 4000, "picks", suggestion="Zed", model="m")
    h.resolve([game(1, T0 + 100, champion="Lux", duration=200), game(2, T0 + 4100, champion="Lux", win=False)],
              now=T0 + 5000)
    summary = h.summary()
    assert summary["games"] == 1 and summary["wins"] == 0          # la primera fue remake
    assert summary["picks"]["other"] == {"games": 1, "wins": 0}   # jugó Lux y la IA recomendaba Zed


def test_the_closest_game_is_chosen(tmp_path):
    h = make(tmp_path)
    add(h, T0, "draft", champion="Kai'Sa", model="m")
    h.resolve([game(1, T0 + 500, champion="Kaisa"), game(2, T0 + 30, champion="Kaisa")], now=T0 + 4000)
    assert h._load()[0]["result"]["game_id"] == 2


def test_history_keeps_the_latest_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_history, "MAX_ENTRIES", 3)
    h = make(tmp_path)
    for i in range(5):
        h.record("plan", headline=str(i))
    assert [e["headline"] for e in make(tmp_path)._load()] == ["2", "3", "4"]
    assert h.record("otra cosa") is None


def test_unreadable_file_starts_empty(tmp_path):
    (tmp_path / "ai_history.json").write_text("{no es json", encoding="utf-8")
    h = make(tmp_path)
    assert h.summary()["games"] == 0
    h.record("plan", model="m")
    assert make(tmp_path).pending() == 1


# ------------------------------------------------ datos de Data Dragon y del scouting

def test_champion_kits_are_parsed_and_cached(fake_ddragon, monkeypatch):
    raw = {"passive": {"name": "Contempt", "description": "Attacks <b>deal</b>  bonus damage to low health enemies."},
           "spells": [{"name": n, "description": "The first sentence is long enough to be kept whole. " + "x" * 300,
                       "cooldownBurn": "6"} for n in ("Q1", "W1", "E1", "R1")]}
    fetched = []

    def fetch(folder):
        fetched.append(folder)
        return ddragon.DataDragon.kit_entry(raw)

    monkeypatch.setattr(fake_ddragon, "_fetch_kit", fetch)
    kits = fake_ddragon.champion_kits(["Wukong", "Zed", "Nadie"])
    assert list(kits) == ["Wukong", "Zed"] and sorted(fetched) == ["MonkeyKing", "Zed"]
    kit = kits["Zed"]
    assert kit["passive"]["text"] == "Attacks deal bonus damage to low health enemies."
    assert [s["key"] for s in kit["spells"]] == ["Q", "W", "E", "R"] and kit["spells"][3]["cooldown"] == "6"
    assert kit["spells"][0]["text"] == "The first sentence is long enough to be kept whole."

    # Quedan en disco para este parche: no se vuelven a descargar
    fetched.clear()
    fake_ddragon._kits = None
    assert list(fake_ddragon.champion_kits(["Zed", "Lux"], fetch=False)) == ["Zed"]
    assert list(fake_ddragon.champion_kits(["Zed"])) == ["Zed"] and fetched == []
    assert ddragon.DataDragon.kit_entry({"spells": []}) is None


def test_spell_names_from_client_and_live_game(fake_ddragon):
    from scout import live_spell_names, spell_names
    assert spell_names({"spell1Id": 4, "spell2Id": 999}, fake_ddragon) == ["Flash"]
    live = {"summonerSpells": {
        "summonerSpellOne": {"displayName": "Destello",
                             "rawDisplayName": "GeneratedTip_SummonerSpell_SummonerFlash_DisplayName"},
        "summonerSpellTwo": {"displayName": "Castigo",
                             "rawDisplayName": "GeneratedTip_SummonerSpell_S5_SummonerSmiteAvatarOffensive_DisplayName"}}}
    assert live_spell_names(live, fake_ddragon) == ["Flash", "Smite"]
    # Un hechizo que Data Dragon no conoce se queda con el nombre que da el juego
    unknown = {"summonerSpells": {"a": {"displayName": "Prender",
                                        "rawDisplayName": "GeneratedTip_SummonerSpell_SummonerDot_DisplayName"}}}
    assert live_spell_names(unknown, fake_ddragon) == ["Prender"]


def test_kit_text_drops_data_dragon_placeholders():
    raw = "Twitch's basic attacks infect the target %i:OnHit% On-Hit , dealing {{ e1 }} true damage each second."
    assert ddragon._short_text(raw) == "Twitch's basic attacks infect the target On-Hit, dealing true damage each second."


def test_old_kits_file_is_regenerated(fake_ddragon, tmp_path):
    import json
    import os
    os.makedirs(fake_ddragon.cache_dir, exist_ok=True)
    with open(os.path.join(fake_ddragon.cache_dir, ddragon.KITS_FILE), "w", encoding="utf-8") as f:
        json.dump({"version": fake_ddragon.version, "champions": {"Zed": {"passive": {}, "spells": []}}}, f)
    assert fake_ddragon.champion_kits(["Zed"], fetch=False) == {}   # formato anterior: no se usa


def test_recent_champions_use_display_names(fake_ddragon):
    from game_plan import _recent_champions, _recent_text
    player = {"top_champions": ["MonkeyKing (5P, 60.0% WR)", "Nadie (1P, 0.0% WR)", "basura"]}
    assert _recent_text(_recent_champions(player, fake_ddragon)) == "Wukong 5 partidas (60% WR), Nadie 1 partida (0% WR)"
