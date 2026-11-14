"""
Configuración local de la app (config.json) y rutas de datos de usuario.

config.json vive junto al .exe en el build (no en _internal) o junto al código en desarrollo,
y no se versiona porque puede contener la riot_api_key.
"""
import os
import sys
import json
import logging
import threading
from typing import Any, Dict

log = logging.getLogger(__name__)


def get_config_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_PATH = os.path.join(get_config_dir(), "config.json")

_lock = threading.Lock()


def user_data_dir(*parts: str) -> str:
    """Carpeta de datos de usuario (%APPDATA%\\LoLCompanion\\...), creada si no existe."""
    base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "LoLCompanion", *parts)
    os.makedirs(base, exist_ok=True)
    return base


def load_config() -> Dict[str, Any]:
    with _lock:
        if not os.path.exists(CONFIG_PATH):
            return {}
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError) as e:
            log.warning("No se pudo leer config.json: %s", e)
            return {}


def get_setting(key: str, default: Any = None) -> Any:
    return load_config().get(key, default)


def set_setting(key: str, value: Any) -> None:
    cfg = load_config()
    cfg[key] = value
    with _lock:
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except OSError as e:
            log.error("No se pudo guardar config.json: %s", e)
