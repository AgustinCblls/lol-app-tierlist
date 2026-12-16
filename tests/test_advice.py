"""Casos de partida sin cliente ni proveedores externos."""
from copy import deepcopy
from types import SimpleNamespace

from app_gui import AppAPI
import match_advice as advice


def sample():
    teams = zip(("top", "jungle", "middle", "bottom", "support"),
                ("Mordekaiser", "Sion", "Vel'Koz", "Samira", "Zilean"),
                ("Zaahen", "Shaco", "Orianna", "Xayah", "Zyra"))
    lanes = [dict(lane=r, ally=a, enemy=e, is_me=a == "Zilean") for r, a, e in teams]
    scout = dict(status="in_game", game_id=100, game_mode="CLASSIC", account_key="local",
                 allies=[dict(champion_name=l["ally"], assigned_position=l["lane"], is_me=l["is_me"]) for l in lanes],
                 enemies=[dict(champion_name=l["enemy"], assigned_position=l["lane"]) for l in lanes])
    return scout, dict(game_id=100, lanes=lanes)


def test_recover_missing_foe_only_if_roster_and_game_match(fake_ddragon):
    scout, draft = sample()
    scout["enemies"].pop(1)
    api = AppAPI.__new__(AppAPI)
    api._game_snapshot = SimpleNamespace(load=lambda: None)
    assert api._auto_plan_gate(scout)["status"] == "waiting"
    restored = advice.recover_roster(scout, draft, fake_ddragon)
    assert restored["recovered"] == ["Shaco"]
    shaco = restored["enemies"][-1]
    assert shaco["from_draft"] and shaco["assigned_position"] == "jungle" and "rank" not in shaco
    assert api._auto_plan_gate(restored) is None
    assert len(scout["enemies"]) == 4
    assert advice.recover_roster(scout, {**draft, "game_id": 101}, fake_ddragon) is scout
    scout["enemies"].append({"champion_id": 0, "champion_name": ""})
    assert advice.recover_roster(scout, draft, fake_ddragon)["recovered"] == ["Shaco"]
    scout["enemies"][0]["champion_name"] = "Samira"
    assert advice.recover_roster(scout, draft, fake_ddragon) is scout


def test_explicit_wrong_side_and_mirror_pick():
    _, draft = sample()
    raw = dict(headline="Samira rival inicia.", danger="Protegé a Xayah.", lanes={"top": "Atacá a Samira."},
               win_condition="Jugá con Samira contra Xayah.", runes={"reason": "Contra Samira."})
    clean = advice.safe_verdict(raw, draft["lanes"])
    assert clean["filtered"] and not clean["headline"] and not clean["danger"] and not clean["lanes"]
    assert not clean["runes"]["reason"] and clean["win_condition"] == raw["win_condition"]
    assert not advice.wrong_team("Samira rival", ["Samira"], ["Samira"])


def test_local_combo_and_priority_only_use_current_sides_and_kit():
    from game_plan import GamePlanService
    ctx = GamePlanService.build_context(sample()[0])
    ctx["kits"] = {"Zilean": {"spells": [{"key": k, "name": "Time Bomb" if k == "Q" else k} for k in "QWE"]},
                   "Zyra": {"spells": [{"key": "E", "name": "Grasping Roots"}]}}
    assert "Q → W → Q" in advice.combo(ctx)
    focus = advice.priorities(ctx, {"ally": "Shaco", "threat": "Samira"})
    assert [r["champion"] for r in focus] == ["Samira", "Zyra", "Shaco", "Xayah"]
    assert "plantas" in focus[1]["text"]
    ctx["kits"]["Zilean"]["spells"].pop()
    assert not advice.combo(ctx)
    assert not advice.clean_advice("Usá R sobre Zyra.", ctx)
    assert advice.clean_advice("Tomá visión, reservando tu R. Esperá a Samira.", ctx, True) == "Tomá visión. Esperá a Samira."


def test_janna_archive_is_reviewed_without_rewriting_original():
    ctx = dict(me=dict(champion="Janna", role="utility"), allies=[dict(champion="Varus", role="adc")],
               enemies=[dict(champion="Vel'Koz")])
    plan = {"summary": {"do": "Engancha a Sion con E y usa R en peleas agrupadas."},
            "plan": [{"title": "INICIO", "text": "Acompaña a Ahri en la línea media."}],
            "timeline": [{"phase": "25+", "text": "Usá R sobre Vel'Koz."}],
            "items": {"skills": {"reason": "La E aturde."}}}
    original = deepcopy(plan)
    reviewed = advice.review_plan(plan, ctx)
    assert plan == original and reviewed["filtered"]
    assert "Varus" in reviewed["summary"]["do"] and "en bot con Varus" in reviewed["plan"][0]["text"]
    assert "Vel'Koz" not in str(reviewed) and not reviewed["items"]["skills"]["reason"]
    assert advice.clean_advice("Usá tu R en peleas agrupadas.", ctx) == "Usá tu R en peleas agrupadas."


def test_private_history_only_aggregates_matching_role_and_account():
    scout, _ = sample()
    game = dict(is_sr=True, champion_name="Zilean", lane="utility", deaths=4, win=True,
                kill_participation=56, vision_per_min=2, player="privado")
    profile = dict(account_key="local", matches=[game, game, dict(game, deaths=12, is_remake=True),
                                                dict(game, lane="top"), dict(game, game_id=100)])
    assert not advice.personal_context(profile, scout)
    profile["matches"].append(game)
    note = advice.personal_context(profile, scout)
    assert "4.0 muertes" in note and "2.0 visión/min" in note and "3/3" in note and "privado" not in note
    assert not advice.personal_context(profile, dict(scout, account_key="other"))
    assert not advice.personal_context(profile, dict(scout, game_mode="ARAM"))


def test_live_and_end_game_are_conditional():
    scout, _ = sample()
    plan = dict(summary={"goal": "Agruparse"}, priorities=[{"kind": "ally", "champion": "Samira"}])
    scout["game_plan"] = plan
    mates = [dict(champion="Samira", kills=1, deaths=4, assists=2), dict(champion="Sion", kills=5, deaths=1, assists=8)]
    game = dict(me=dict(level=5, ultimate_rank=0, deaths=0, kills=1), allies=mates)
    hints = advice.live_coaching(game, "utility", plan, "CLASSIC")
    assert len(hints) == 2 and "Nivel 5" in hints[0] and "Sion" in hints[1]
    game["me"].update(level=7, ultimate_rank=1, ultimate_cd=9.2)
    assert "10 s" in advice.live_coaching(game, "support", plan, "CLASSIC")[0]
    result = dict(game_id=100, account_key="local", champion_name="Zilean", teammates=mates,
                  kills=0, deaths=2, assists=6, win=True)
    assert "Sion" in advice.compare_plan(scout, result)["question"]
    for changes in (dict(game_id=99), dict(account_key="other"), dict(is_remake=True), dict(champion_name="Janna")):
        assert advice.compare_plan(scout, dict(result, **changes)) is None


def test_partial_load_to_real_roster_preserves_single_plan_and_archive(tmp_path):
    from snapshots import SnapshotStore
    scout, draft = sample()
    partial = deepcopy(scout)
    partial["enemies"].pop(1)
    current = [partial]
    calls = []
    api = AppAPI.__new__(AppAPI)
    api._game_snapshot = SnapshotStore("game", directory=str(tmp_path))
    api._scout = SimpleNamespace(scout_active_match=lambda force: current[0])
    api._remember_draft("verdict", dict(draft, status="ok"), 100)
    api._game_plan = SimpleNamespace(get_plan=lambda data, force: calls.append(data) or
                                    dict(status="ok", headline="Jugá con Samira.", plan=[]))
    assert api.get_lobby_scout()["recovered"] == ["Shaco"]
    assert api.get_game_plan()["status"] == "ok"
    assert len(calls[0]["enemies"]) == 5
    current[0] = scout
    assert not api.get_lobby_scout().get("recovered")
    assert api.get_game_plan()["cached"]
    current[0] = dict(status="idle")
    assert api.get_lobby_scout()["status"] == "last_game"
    assert api.get_game_plan(force=True)["cached"] and len(calls) == 1


def test_confirmed_swap_drops_stale_predictions_and_notes_only_for_changed_pairs():
    from game_plan import GamePlanService
    scout, verdict = sample()
    for row in verdict["lanes"]:
        row["lane_name"] = row["lane"]
    verdict["ai"] = {"lanes": {lane["lane"]: "Consejo previo" for lane in verdict["lanes"]}}
    pairs = advice.lane_pairs(GamePlanService.build_context(scout), verdict)
    plan = {"matchups": pairs, "timeline": [{"phase": "0-3", "text": "Inicio",
             "lanes": {role: {"edge": "enemy", "text": "Nota del rol"} for role in pairs}}]}
    scout["enemies"][2]["assigned_position"] = "bottom"
    scout["enemies"][3]["assigned_position"] = "middle"
    current = advice.with_matchups(plan, GamePlanService.build_context(scout), verdict)
    assert current["roles_changed"]
    assert current["matchups"]["middle"]["enemy"] == "Xayah"
    assert "note" not in current["matchups"]["middle"] and current["matchups"]["top"]["note"]
    assert set(current["timeline"][0]["lanes"]) == {"top", "jungle", "support"}
    assert len(plan["timeline"][0]["lanes"]) == 5


def test_unknown_positions_only_filled_from_verified_draft():
    from game_plan import GamePlanService
    scout, verdict = sample()
    scout["enemies"][1]["assigned_position"] = ""
    ctx = GamePlanService.build_context(scout)
    assert advice.lane_pairs(ctx, verdict)["jungle"]["inferred"]
    assert "jungle" not in advice.lane_pairs(ctx, {**verdict, "game_id": 444})
    assert "jungle" not in advice.lane_pairs(ctx)
    assert not advice.lane_pairs(dict(ctx, game_mode="ARAM"), verdict)
