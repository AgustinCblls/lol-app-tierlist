"""
Caché clave/valor con caducidad (TTL), límite de tamaño y persistencia opcional en disco.

Se usa para las respuestas de Lolalytics: así la app arranca con los datos ya cargados
y no vuelve a descargar la misma página en cada consulta.
"""
import os
import json
import time
import logging
import threading
from collections import OrderedDict
from typing import Any, Optional

log = logging.getLogger(__name__)


class TTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int = 500, path: Optional[str] = None):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self.path = path
        self._lock = threading.Lock()
        self._data: "OrderedDict[str, tuple]" = OrderedDict()  # clave -> (expira_en, valor)
        self._load()

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if expires_at < time.time():
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return value

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = (time.time() + self.ttl, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
            self._save_locked()

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._save_locked()

    def __len__(self) -> int:
        return len(self._data)

    # -------------------------------------------------------------- disco

    def _load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            now = time.time()
            for key, (expires_at, value) in raw.items():
                if expires_at > now:
                    self._data[key] = (expires_at, value)
        except (OSError, ValueError, TypeError) as e:
            log.warning("Caché %s ilegible, se descarta: %s", self.path, e)

    def _save_locked(self):
        if not self.path:
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({k: list(v) for k, v in self._data.items()}, f)
            os.replace(tmp, self.path)
        except (OSError, TypeError) as e:
            log.warning("No se pudo guardar la caché %s: %s", self.path, e)
