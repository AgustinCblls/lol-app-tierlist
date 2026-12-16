import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import ddragon  # noqa: E402

FAKE_DDRAGON = {
    "version": "99.1.1",
    "champions": {
        "99": {"id": "Lux", "name": "Lux", "tags": ["Mage", "Support"], "info": {"attack": 2, "magic": 9}},
        "238": {"id": "Zed", "name": "Zed", "tags": ["Assassin"], "info": {"attack": 9, "magic": 1}},
        "54": {"id": "Malphite", "name": "Malphite", "tags": ["Tank", "Fighter"], "info": {"attack": 5, "magic": 7}},
        "62": {"id": "MonkeyKing", "name": "Wukong", "tags": ["Fighter", "Tank"], "info": {"attack": 8, "magic": 2}},
        "222": {"id": "Jinx", "name": "Jinx", "tags": ["Marksman"], "info": {"attack": 9, "magic": 4}},
    },
    "styles": {"8200": {"name": "Sorcery", "icon": "x.png"}, "8300": {"name": "Inspiration", "icon": "i.png"}},
    "runes": {
        # Sorcery: fila 0 (piedras angulares) y filas 1-3
        "8229": {"style": 8200, "name": "Arcane Comet", "icon": "c.png", "slot": 0},
        "8214": {"style": 8200, "name": "Summon Aery", "icon": "a.png", "slot": 0},
        "8226": {"style": 8200, "name": "Manaflow Band", "icon": "m.png", "slot": 1},
        "8275": {"style": 8200, "name": "Nimbus Cloak", "icon": "n.png", "slot": 1},
        "8210": {"style": 8200, "name": "Transcendence", "icon": "t.png", "slot": 2},
        "8237": {"style": 8200, "name": "Scorch", "icon": "s.png", "slot": 3},
        "8236": {"style": 8200, "name": "Gathering Storm", "icon": "g.png", "slot": 3},
        # Inspiration (secundaria)
        "8351": {"style": 8300, "name": "Glacial Augment", "icon": "gl.png", "slot": 0},
        "8304": {"style": 8300, "name": "Magical Footwear", "icon": "f.png", "slot": 1},
        "8345": {"style": 8300, "name": "Biscuit Delivery", "icon": "b.png", "slot": 2},
        "8347": {"style": 8300, "name": "Cosmic Insight", "icon": "ci.png", "slot": 3},
    },
    "spells": {"4": {"id": "SummonerFlash", "name": "Flash"}},
    "shards": {},
    "items": {
        "1055": {"name": "Doran's Blade", "purchasable": True, "sr": True, "gold": 450, "starter": True},
        "2003": {"name": "Health Potion", "purchasable": True, "sr": True, "gold": 50, "starter": True},
        "3340": {"name": "Stealth Ward", "purchasable": True, "sr": True, "gold": 0, "starter": False},
        "3047": {"name": "Plated Steelcaps", "purchasable": True, "sr": True, "complete": True, "boots": True, "gold": 1200},
        "3111": {"name": "Mercury's Treads", "purchasable": True, "sr": True, "complete": True, "boots": True, "gold": 1250},
        "3157": {"name": "Zhonya's Hourglass", "purchasable": True, "sr": True, "complete": True, "gold": 3250},
        "6653": {"name": "Liandry's Torment", "purchasable": True, "sr": True, "complete": True, "gold": 3000},
        "2055": {"name": "Control Ward", "purchasable": True, "sr": True, "gold": 75, "starter": True},
        "3075": {"name": "Thornmail", "purchasable": True, "sr": True, "complete": True, "gold": 2450},
        "9999": {"name": "Removed Item", "purchasable": False, "sr": True},
        "8888": {"name": "ARAM only", "purchasable": True, "sr": False},
    },
}


@pytest.fixture(autouse=True)
def fake_ddragon(tmp_path, monkeypatch):
    """Data Dragon con datos fijos y sin red (get_ddragon no lanza la descarga en segundo plano)."""
    monkeypatch.setattr(config.vault, "AVAILABLE", False)  # Nunca escribir en el almacén real en pruebas
    dd = ddragon.DataDragon(cache_dir=str(tmp_path / "ddragon"))
    dd._set_data(FAKE_DDRAGON)
    # Las habilidades de los campeones no se descargan: los tests que las usan ponen las suyas
    monkeypatch.setattr(dd, "_fetch_kit", lambda folder: None)
    monkeypatch.setattr(ddragon, "_instance", dd)
    # Las cachés y la configuración de la app van a una carpeta temporal, y nunca se migra
    # la config.json real del usuario (con sus API keys) a los tests
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(config, "legacy_config_paths", lambda: [])
    return dd
