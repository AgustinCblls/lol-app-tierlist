from lcu_connector import LCUConnector, parse_champ_select_status, REGION_TO_PLATFORM

NAMES = {99: "Lux", 238: "Zed"}


def session(me_champ=0, intent=0, actions=None, position="UTILITY"):
    return {
        "localPlayerCellId": 2,
        "myTeam": [
            {"cellId": 1, "championId": 238},
            {"cellId": 2, "championId": me_champ, "championPickIntent": intent, "assignedPosition": position},
        ],
        "actions": actions or [],
    }


def test_hover_is_not_locked():
    s = parse_champ_select_status(session(intent=99), NAMES.get)
    assert s["is_locked_in"] is False
    assert s["champion_name"] == "Lux"
    assert s["role"] == "support"


def test_draft_lock_in_through_completed_action():
    actions = [[{"actorCellId": 2, "type": "pick", "completed": True, "championId": 99}]]
    s = parse_champ_select_status(session(actions=actions), NAMES.get)
    assert s["is_locked_in"] is True
    assert s["champion_id"] == 99


def test_aram_champion_counts_as_locked():
    s = parse_champ_select_status(session(me_champ=238, position=""), NAMES.get)
    assert s["is_locked_in"] is True and s["champion_name"] == "Zed" and s["role"] == "all"


def test_draft_hover_during_my_turn_is_not_locked():
    actions = [[{"actorCellId": 2, "type": "pick", "completed": False, "isInProgress": True, "championId": 99}]]
    s = parse_champ_select_status(session(me_champ=99, actions=actions), NAMES.get)
    assert s["is_locked_in"] is False
    assert s["champion_id"] == 99 and s["champion_name"] == "Lux"


def test_champion_trade_uses_received_champion_not_original_action():
    # Originalmente fijé a Lux (99), luego intercambié con un aliado y recibí a Zed (238)
    actions = [[{"actorCellId": 2, "type": "pick", "completed": True, "championId": 99}]]
    s = parse_champ_select_status(session(me_champ=238, actions=actions, position="MIDDLE"), NAMES.get)
    assert s["is_locked_in"] is True
    assert s["champion_id"] == 238 and s["champion_name"] == "Zed" and s["role"] == "middle"


def test_apply_rune_page_reuses_ia_page_without_touching_user_pages(monkeypatch):
    lcu = LCUConnector()
    calls = []

    def fake_request(method, endpoint, **kwargs):
        calls.append((method, endpoint, kwargs.get("json")))
        if method == "GET" and endpoint == "/lol-perks/v1/pages":
            return [
                {"id": 10, "name": "Mi página personal", "isEditable": True, "current": True},
                {"id": 20, "name": "IA: Lux", "isEditable": True, "current": False},
            ]
        return {"id": 20}

    monkeypatch.setattr(lcu, "request", fake_request)
    assert lcu.apply_rune_page("Lolalytics - Zed", 8100, 8200, [8112, 8143, 8138, 8135, 8226, 8237, 5008, 5008, 5001]) is True
    puts = [(m, ep, body) for m, ep, body in calls if m in ("PUT", "POST")]
    assert len(puts) == 1
    assert puts[0][0] == "PUT" and puts[0][1] == "/lol-perks/v1/pages/20"
    assert puts[0][2]["name"] == "Lolalytics - Zed"


def test_player_missing_returns_none():
    assert parse_champ_select_status({"localPlayerCellId": 9, "myTeam": []}, NAMES.get) is None


def test_region_mapping():
    assert REGION_TO_PLATFORM["LA2"] == "la2"
    assert REGION_TO_PLATFORM["EUW"] == "euw1"


def build(start=(), core=()):
    return {"most_popular": {"items": {"starting": [{"id": i} for i in start], "core": [{"id": i} for i in core]},
                             "skills": {"priority": "QEW"}}}


def test_item_set_blocks_drop_unavailable_items():
    lcu = LCUConnector()
    blocks = lcu.create_item_set_blocks(build(start=[1055, 9999], core=[3157, 8888, 6653]), role_name="Mid")
    ids = {item["id"] for b in blocks for item in b["items"]}
    assert "9999" not in ids  # ya no se puede comprar
    assert "8888" not in ids  # no está en la Grieta
    assert {"1055", "3340", "3157", "6653"} <= ids
    assert all(b["items"] for b in blocks)  # no quedan bloques vacíos


def test_item_set_blocks_default_start_items():
    blocks = LCUConnector().create_item_set_blocks(build())
    first = blocks[0]["items"]
    assert [i["id"] for i in first] == ["1055", "2003", "3340"]


def test_item_set_injection_aborts_if_get_fails(monkeypatch):
    lcu = LCUConnector()
    calls = []

    def fake_request(method, endpoint, **kwargs):
        calls.append((method, endpoint))
        if endpoint == "/lol-summoner/v1/current-summoner":
            return {"summonerId": 42}
        if method == "GET" and "/lol-item-sets/" in endpoint:
            return None  # fallo transitorio del cliente
        return True

    monkeypatch.setattr(lcu, "request", fake_request)
    blocks = [{"type": "Core", "items": [{"id": "3157", "count": 1}]}]
    assert lcu.inject_custom_item_set("Lux", 99, "IA - Lux", "IA - Lux vs Zed", blocks) is False
    assert lcu.inject_multi_build_item_sets("Lux", 99, {"middle": build(core=[3157])}) is False
    assert not any(m == "PUT" for m, _ in calls)


def test_custom_item_set_preserves_other_champions_with_same_prefix(monkeypatch):
    lcu = LCUConnector()
    stored = {
        "accountId": 1,
        "itemSets": [
            {"title": "Mi set personalizado"},
            {"title": "IA - Vi vs Lee Sin"},
            {"title": "IA - Viego vs Ahri"},
            {"title": "IA - Viktor vs Lux"},
        ],
    }
    saved = []

    def fake_request(method, endpoint, **kwargs):
        if endpoint == "/lol-summoner/v1/current-summoner":
            return {"summonerId": 42}
        if method == "GET":
            return stored
        if method == "PUT":
            saved.append(kwargs["json"])
            return True
        return None

    monkeypatch.setattr(lcu, "request", fake_request)
    blocks = [{"type": "Core", "items": [{"id": "3157", "count": 1}]}]
    assert lcu.inject_custom_item_set("Vi", 254, "IA - Vi", "IA - Vi vs Zed", blocks) is True
    titles = [s["title"] for s in saved[0]["itemSets"]]
    assert titles == ["Mi set personalizado", "IA - Viego vs Ahri", "IA - Viktor vs Lux", "IA - Vi vs Zed"]


def test_get_match_details_caches_response(monkeypatch):
    lcu = LCUConnector()
    hits = []

    def fake_request(method, endpoint, **kwargs):
        hits.append((method, endpoint))
        return {"gameId": 777, "participants": [{"participantId": 1}, {"participantId": 2}]}

    monkeypatch.setattr(lcu, "request", fake_request)
    first = lcu.get_match_details(777)
    second = lcu.get_match_details(777)
    assert first == second and len(hits) == 1


def test_find_lockfile_prefers_default_paths_and_throttles_process_scan(tmp_path, monkeypatch):
    default_dir = tmp_path / "riot_lol"
    default_dir.mkdir()
    lcu = LCUConnector()
    monkeypatch.setattr(lcu, "DEFAULT_PATHS", [str(default_dir)])

    scans = []
    monkeypatch.setattr(lcu, "find_install_dir_from_process", lambda: (scans.append(1), None)[1])

    # Sin lockfile: escanea procesos una vez y las llamadas siguientes dentro del cooldown no re-escanean
    assert lcu.find_lockfile() is None
    assert lcu.find_lockfile() is None
    assert lcu.find_lockfile() is None
    assert len(scans) == 1

    # Si aparece lockfile en ruta por defecto, lo encuentra sin volver a escanear procesos
    lock = default_dir / "lockfile"
    lock.write_text("LeagueClient:1:2999:pw:https")
    assert lcu.find_lockfile() == str(lock)
    assert len(scans) == 1
