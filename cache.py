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
    def __init__(self, ttl_seconds: float, max_entries: int = 500, path: Optional[str] = None,
                 save_delay: float = 0.0):
        """
        save_delay: segundos que se espera antes de guardar en disco, para juntar en una sola escritura
        las ráfagas de set() (0 = guardar en cada set).
        """
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self.path = path
        self.save_delay = save_delay
        self._lock = threading.Lock()
        self._data: "OrderedDict[str, tuple]" = OrderedDict()  # clave -> (expira_en, valor)
        self._save_timer: Optional[threading.Timer] = None
        self._dirty = False   # hay cambios sin guardar (solo con save_delay)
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

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        """Guarda value; ttl (segundos) cambia la caducidad de esta entrada (por defecto, la de la caché)."""
        with self._lock:
            self._data[key] = (time.time() + (self.ttl if ttl is None else ttl), value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
            if not self.save_delay:
                self._save_locked()
                return
            self._dirty = True
            if self._save_timer is None and self.path:
                self._save_timer = threading.Timer(self.save_delay, self.flush)
                self._save_timer.daemon = True
                self._save_timer.start()

    def flush(self) -> None:
        """Guarda ya en disco lo pendiente (con save_delay); sin cambios pendientes no escribe nada."""
        with self._lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            if self._dirty:
                self._save_locked()
                self._dirty = False

    def clear(self) -> None:
        with self._lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
            self._dirty = False
            self._data.clear()
            self._save_locked()

    def __len__(self) -> int:
        with self._lock:
            now = time.time()
            return sum(1 for expires_at, _ in self._data.values() if expires_at >= now)

    # -------------------------------------------------------------- disco

    def _load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("formato de caché no es un diccionario")
            now = time.time()
            for key, item in raw.items():
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    expires_at, value = item
                    if isinstance(expires_at, (int, float)) and expires_at > now:
                        self._data[key] = (expires_at, value)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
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
