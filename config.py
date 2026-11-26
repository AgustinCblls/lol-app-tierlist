"""
Configuración local de la app (config.json) y rutas de datos de usuario.

config.json vive en %APPDATA%\\LoLCompanion, igual que la caché y los logs: así las API keys y el
atajo se mantienen aunque se recompile el .exe (PyInstaller vacía la carpeta dist) y son los mismos
tanto si la app se abre con run_app.bat como con el .exe. Nunca se versiona ni se copia al .exe.

Las versiones anteriores lo guardaban junto al .exe o junto al código: la primera vez se migra
automáticamente desde esas rutas.
"""
import os
import sys
import json
import logging
import threading
from typing import Any, Dict, List

log = logging.getLogger(__name__)

_lock = threading.Lock()


def user_data_dir(*parts: str) -> str:
    """Carpeta de datos de usuario (%APPDATA%\\LoLCompanion\\...), creada si no existe."""
    base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "LoLCompanion", *parts)
    os.makedirs(base, exist_ok=True)
    return base


def config_path() -> str:
    return os.path.join(user_data_dir(), "config.json")


def legacy_config_paths() -> List[str]:
    """Rutas donde guardaban config.json las versiones anteriores (junto al .exe o al código)."""
    source_dir = os.path.dirname(os.path.abspath(__file__))
    paths = []
    if getattr(sys, "frozen", False):
        paths.append(os.path.join(os.path.dirname(sys.executable), "config.json"))
    paths.append(os.path.join(source_dir, "dist", "LoLCompanion", "config.json"))
    paths.append(os.path.join(source_dir, "config.json"))
    return paths


def _read(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as e:
        log.warning("No se pudo leer %s: %s", path, e)
        return {}


def _write(data: Dict[str, Any]) -> None:
    path = config_path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def _migrate_locked() -> Dict[str, Any]:
    """Combina las configuraciones antiguas (los valores no vacíos ganan) y las guarda en %APPDATA%."""
    merged: Dict[str, Any] = {}
    for path in reversed(legacy_config_paths()):  # las más específicas (junto al .exe) ganan
        if os.path.exists(path):
            for key, value in _read(path).items():
                if value not in ("", None) or key not in merged:
                    merged[key] = value
    try:
        _write(merged)
        if merged:
            log.info("Configuración migrada a %s", config_path())
    except OSError as e:
        log.error("No se pudo crear %s: %s", config_path(), e)
    return merged


def load_config() -> Dict[str, Any]:
    with _lock:
        path = config_path()
        if not os.path.exists(path):
            return _migrate_locked()
        return _read(path)


def get_setting(key: str, default: Any = None) -> Any:
    return load_config().get(key, default)


def set_setting(key: str, value: Any) -> None:
    cfg = load_config()
    cfg[key] = value
    with _lock:
        try:
            _write(cfg)
        except OSError as e:
            log.error("No se pudo guardar config.json: %s", e)
