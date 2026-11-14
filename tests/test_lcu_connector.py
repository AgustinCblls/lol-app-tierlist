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
