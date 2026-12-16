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
import base64
import windows_vault as vault
import ctypes
import logging
import threading
from typing import Any, Dict, List

log = logging.getLogger(__name__)

_lock = threading.Lock()

# Claves sensibles que se cifran con Windows DPAPI (vinculadas al usuario actual) al guardarse en disco
SECRET_KEYS = frozenset({"anthropic_api_key", "gemini_api_key", "riot_api_key"})
_DPAPI_PREFIX = "dpapi:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01

if os.name == "nt":
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    try:
        _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        _crypt32.CryptProtectData.restype = wintypes.BOOL
        _crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_DATA_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        _crypt32.CryptUnprotectData.restype = wintypes.BOOL
        _kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        _kernel32.LocalFree.restype = wintypes.HLOCAL
    except OSError:
        _crypt32 = None
        _kernel32 = None
else:
    _crypt32 = None
    _kernel32 = None


def _protect_secret(plaintext: str) -> str:
    """Cifra un secreto con Windows DPAPI (usuario actual); mantiene el valor si DPAPI no está disponible."""
    if not isinstance(plaintext, str) or not plaintext or plaintext.startswith(_DPAPI_PREFIX):
        return plaintext
    if os.name != "nt" or _crypt32 is None or _kernel32 is None:
        return plaintext
    raw = plaintext.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), buf)
    out_blob = _DATA_BLOB()
    if not _crypt32.CryptProtectData(
        ctypes.byref(in_blob), "LoLCompanion", None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob)
    ):
        log.warning("DPAPI CryptProtectData falló (err=%s); no se guardó la clave.", ctypes.get_last_error())
        raise OSError("No se pudo cifrar la clave")
    try:
        cipher = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)
    return _DPAPI_PREFIX + base64.b64encode(cipher).decode("ascii")


def _unprotect_secret(value: Any, key_name: str = "") -> Any:
    """Descifra un valor 'dpapi:...' con Windows DPAPI; los valores en texto plano antiguos pasan tal cual."""
    if not isinstance(value, str) or not value.startswith(_DPAPI_PREFIX):
        return value
    if os.name != "nt" or _crypt32 is None or _kernel32 is None:
        log.warning("No se puede descifrar %s fuera de Windows.", key_name or "clave")
        return ""
    try:
        cipher = base64.b64decode(value[len(_DPAPI_PREFIX):], validate=True)
    except (ValueError, TypeError):
        log.warning("Valor DPAPI corrupto en %s.", key_name or "config.json")
        return ""
    if not cipher:
        return ""
    buf = ctypes.create_string_buffer(cipher, len(cipher))
    in_blob = _DATA_BLOB(len(cipher), buf)
    out_blob = _DATA_BLOB()
    if not _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob)
    ):
        log.warning("No se pudo descifrar %s (err=%s; ¿config.json copiado desde otro usuario o equipo?).",
                    key_name or "clave", ctypes.get_last_error())
        return ""
    try:
        plain = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _encrypt_for_disk(data: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(data)
    for k in SECRET_KEYS:
        if k in out and isinstance(out[k], str) and out[k]:
            if out[k].startswith((vault.PREFIX, _DPAPI_PREFIX)):
                continue
            if vault.AVAILABLE:
                try:
                    out[k] = vault.put(k, out[k])
                    continue
                except OSError:
                    log.warning("Administrador de credenciales no disponible, se usará DPAPI.")
            if os.name == "nt" and _crypt32 is None:
                raise OSError("Almacenamiento protegido no disponible")
            out[k] = _protect_secret(out[k])
    return out


def _decrypt_from_disk(data: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(data)
    for k in SECRET_KEYS:
        if k in out and isinstance(out[k], str) and out[k].startswith(_DPAPI_PREFIX):
            out[k] = _unprotect_secret(out[k], k)
        elif isinstance(out.get(k), str) and out[k].startswith(vault.PREFIX):
            try:
                out[k] = vault.get(k, out[k])
            except (OSError, ValueError):
                out[k] = ""
    return out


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


def _read_strict(path: str) -> Dict[str, Any]:
    """Lee un JSON de configuración; lanza OSError o ValueError si falla o no es un objeto."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Se esperaba un objeto JSON en {path}")
    return data


def _read(path: str) -> Dict[str, Any]:
    try:
        return _read_strict(path)
    except (OSError, ValueError) as e:
        log.warning("No se pudo leer %s: %s", path, e)
        return {}


def _write(data: Dict[str, Any]) -> None:
    path = config_path()
    tmp = path + ".tmp"
    payload = _encrypt_for_disk(data)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, path)
    except Exception:
        for key in SECRET_KEYS:
            if payload.get(key) != data.get(key):
                vault.discard(key, payload.get(key))
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _backup_corrupt(path: str) -> None:
    """Guarda una copia del archivo corrupto antes de recrearlo para no perder las claves que contuviera."""
    backup = path + ".corrupt"
    try:
        os.replace(path, backup)
        log.warning("config.json corrupto respaldado en %s", backup)
    except OSError as e:
        log.error("No se pudo respaldar %s: %s", path, e)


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
    return _decrypt_from_disk(merged)


def load_config() -> Dict[str, Any]:
    with _lock:
        path = config_path()
        if not os.path.exists(path):
            return _migrate_locked()
        return _decrypt_from_disk(_read(path))


def get_setting(key: str, default: Any = None) -> Any:
    # Evita acceder a todas las credenciales al leer una preferencia no sensible.
    with _lock:
        path = config_path()
        if not os.path.exists(path):
            return _migrate_locked().get(key, default)
        value = _read(path).get(key, default)
        return _decrypt_from_disk({key: value})[key] if key in SECRET_KEYS else value


def update_settings(updates: Dict[str, Any]) -> bool:
    """
    Actualiza varias claves de forma atómica bajo lock. Si config.json existe pero no se puede
    leer por un error de E/S transitorio (p. ej. bloqueo de antivirus), aborta en lugar de
    sobrescribirlo con un diccionario vacío y borrar las API keys guardadas.
    """
    with _lock:
        path = config_path()
        if not os.path.exists(path):
            _migrate_locked()
            cfg = _read(path) if os.path.exists(path) else {}
        else:
            try:
                cfg = _read_strict(path)
            except OSError as e:
                log.error("No se pudo leer %s; se cancela el guardado para no perder la configuración: %s", path, e)
                return False
            except ValueError as e:
                log.warning("config.json ilegible (%s); se respalda antes de guardar el nuevo valor.", e)
                _backup_corrupt(path)
                cfg = {}
        old = {k: cfg.get(k) for k in SECRET_KEYS.intersection(updates)}
        cfg.update(updates)
        try:
            _write(cfg)
            for key, ref in old.items():
                if ref != cfg.get(key):
                    vault.discard(key, ref)
            return True
        except OSError as e:
            log.error("No se pudo guardar config.json: %s", e)
            return False


def set_setting(key: str, value: Any) -> bool:
    return update_settings({key: value})


def migrate_secrets():
    """Solo al iniciar la aplicación, sin tocar variables de entorno ni otros programas."""
    if not vault.AVAILABLE:
        return
    with _lock:
        if not os.path.exists(config_path()):
            return
        raw = _read(config_path())
        keys = {k: _unprotect_secret(v, k) for k, v in raw.items() if k in SECRET_KEYS
                and isinstance(v, str) and v and not v.startswith(vault.PREFIX)}
        if any(keys.values()):
            try:
                _write({**raw, **{k: v for k, v in keys.items() if v}})
            except OSError:
                log.warning("Se conserva la configuración anterior.")
