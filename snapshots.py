"""
Última versión vista de una pantalla (perfil, autopsia, última partida del scouting), guardada en
%APPDATA%\\LoLCompanion\\cache. Sirve para seguir mostrándola cuando el cliente de LoL está cerrado
o la partida ya terminó, indicando cuándo se guardó.
"""
import os
import json
import time
import logging
import threading
from typing import Any, Dict, Optional

from config import user_data_dir

log = logging.getLogger(__name__)


class SnapshotStore:
    def __init__(self, name: str, directory: Optional[str] = None):
        self.path = os.path.join(directory or user_data_dir("cache"), f"{name}.json")
        self._lock = threading.Lock()
        self._memory: Optional[Dict[str, Any]] = None

    def _write_locked(self, entry: Dict[str, Any]) -> bool:
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(entry, f)
            os.replace(tmp, self.path)
            return True
        except (OSError, TypeError) as e:
            log.warning("No se pudo guardar %s: %s", self.path, e)
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return False

    def _load_locked(self) -> Optional[Dict[str, Any]]:
        if self._memory is not None:
            return self._memory
        if not os.path.exists(self.path):
            return None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                entry = json.load(f)
            if isinstance(entry, dict) and isinstance(entry.get("data"), dict):
                self._memory = entry
                return entry
        except (OSError, ValueError) as e:
            log.warning("Snapshot %s ilegible, se descarta: %s", self.path, e)
        return None

    def save(self, data: Dict[str, Any]) -> float:
        """Guarda los datos de forma atómica con la hora actual y devuelve esa hora (epoch)."""
        saved_at = time.time()
        entry = {"saved_at": saved_at, "data": dict(data)}
        with self._lock:
            if self._write_locked(entry):
                self._memory = entry
        return saved_at

    def load(self) -> Optional[Dict[str, Any]]:
        """{"saved_at": epoch, "data": {...}} o None si no hay nada guardado."""
        with self._lock:
            entry = self._load_locked()
            if entry is None:
                return None
            return {"saved_at": entry["saved_at"], "data": dict(entry["data"])}

    def update(self, **fields: Any) -> None:
        """Añade campos a los datos guardados de forma atómica (sin cambiar la hora de guardado)."""
        with self._lock:
            entry = self._load_locked()
            if entry is None:
                return
            updated = {"saved_at": entry["saved_at"], "data": {**entry["data"], **fields}}
            if self._write_locked(updated):
                self._memory = updated

    def clear(self) -> None:
        with self._lock:
            self._memory = None
            try:
                os.remove(self.path)
            except OSError:
                pass
