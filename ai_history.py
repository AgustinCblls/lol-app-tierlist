"""
Historial de la IA: cada consejo que dio (picks, veredicto del draft y estrategia) con el modelo y el
nivel de razonamiento que lo generaron y, cuando la partida aparece en el historial del cliente, si se ganó.

Sirve para comparar modelos y versiones de los prompts con partidas reales. Con pocas partidas los
porcentajes dicen poco (el resultado depende de muchas más cosas que la IA): la interfaz los muestra
siempre junto al número de partidas.

Se guarda en %APPDATA%\\LoLCompanion\\ai_history.json (las últimas MAX_ENTRIES consultas).
"""
import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from config import user_data_dir

log = logging.getLogger(__name__)

HISTORY_FILE = "ai_history.json"
MAX_ENTRIES = 600
KINDS = ("picks", "draft", "plan")
# Segundos entre la consulta y el inicio de la partida (inicio - consulta) para que la consulta cuente como
# de esa partida. Los picks y el veredicto se piden en la selección, antes de que empiece; la estrategia en
# la pantalla de carga (justo después) o, con «Generar ahora», en la selección o ya en partida.
MATCH_WINDOWS = {"picks": (-60, 600), "draft": (-120, 600), "plan": (-1800, 600)}
# Si pasado este tiempo la partida no aparece en el historial (selección abandonada, partida personalizada,
# otra cuenta), la consulta queda sin partida
GIVE_UP_SECONDS = 6 * 3600
# Partidas más cortas: remake, no cuentan
REMAKE_SECONDS = 300


def _norm(name: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


class AIHistory:
    def __init__(self, path: Optional[str] = None):
        self._path = path or os.path.join(user_data_dir(), HISTORY_FILE)
        self._lock = threading.Lock()
        self._entries: Optional[List[Dict[str, Any]]] = None

    # ------------------------------------------------------------ disco

    def _load(self) -> List[Dict[str, Any]]:
        if self._entries is None:
            entries: Any = []
            try:
                with open(self._path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                entries = data.get("entries") if isinstance(data, dict) else []
            except FileNotFoundError:
                pass
            except (OSError, ValueError) as e:
                log.warning("No se pudo leer el historial de la IA: %s", e)
            self._entries = [e for e in entries or [] if isinstance(e, dict) and e.get("kind") in KINDS]
        return self._entries

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            with open(self._path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"version": 1, "entries": self._entries}, f, ensure_ascii=False)
            os.replace(self._path + ".tmp", self._path)
        except (OSError, TypeError) as e:
            log.warning("No se pudo guardar el historial de la IA: %s", e)

    # ---------------------------------------------------------- registro

    def record(self, kind: str, **fields: Any) -> Optional[str]:
        """
        Guarda una consulta que salió bien. fields: champion (tu campeón, si ya se conoce), role, provider,
        model, effort, prompt_version, suggestion (el campeón recomendado en los picks), headline, elapsed...
        """
        if kind not in KINDS:
            return None
        entry = {"id": uuid.uuid4().hex[:12], "kind": kind, "at": round(time.time(), 1), "result": None,
                 **{k: v for k, v in fields.items() if v not in (None, "", [], {})}}
        with self._lock:
            entries = self._load()
            entries.append(entry)
            del entries[:-MAX_ENTRIES]
            self._save()
        return entry["id"]

    def pending(self) -> int:
        """Consultas que todavía no se asociaron a ninguna partida."""
        with self._lock:
            return sum(1 for e in self._load() if e.get("result") is None)

    # -------------------------------------------------------- resultados

    def resolve(self, games: List[Dict[str, Any]], now: Optional[float] = None) -> int:
        """
        Asocia las consultas pendientes con las partidas del historial del cliente.
        games: [{"game_id", "created" (epoch en segundos), "duration" (s), "champion", "win"}].
        Devuelve cuántas consultas quedaron resueltas.
        """
        if not games:
            return 0
        now = now or time.time()
        changed = 0
        with self._lock:
            for entry in self._load():
                if entry.get("result") is not None:
                    continue
                game = self._match(entry, games)
                if game:
                    entry["result"] = {"game_id": game.get("game_id"), "win": bool(game.get("win")),
                                       "remake": (game.get("duration") or 0) < REMAKE_SECONDS,
                                       "champion": game.get("champion")}
                    changed += 1
                elif now - entry.get("at", 0) > GIVE_UP_SECONDS:
                    entry["result"] = {"game_id": None}
                    changed += 1
            if changed:
                self._save()
        return changed

    @staticmethod
    def _match(entry: Dict[str, Any], games: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """La partida que empezó más cerca de la consulta, dentro de su ventana y con tu mismo campeón."""
        low, high = MATCH_WINDOWS[entry["kind"]]
        champion = _norm(entry.get("champion"))
        best = None
        for game in games:
            if not game.get("created") or game.get("game_id") is None:
                continue
            delta = game["created"] - entry.get("at", 0)
            if not low <= delta <= high:
                continue
            if champion and _norm(game.get("champion")) and _norm(game.get("champion")) != champion:
                continue
            if best is None or abs(delta) < abs(best[0]):
                best = (delta, game)
        return best[1] if best else None

    # ----------------------------------------------------------- resumen

    def summary(self) -> Dict[str, Any]:
        """
        Partidas con consejos de la IA (sin remakes) y cuántas se ganaron, en total y por modelo (el de la
        estrategia de cada partida o, si no hubo, el del draft o los picks), y si jugaste el campeón que
        recomendaron los picks.
        """
        with self._lock:
            entries = [dict(e) for e in self._load()]

        games: Dict[Any, Dict[str, Any]] = {}
        pending = 0
        for e in entries:
            result = e.get("result")
            if result is None:
                pending += 1
                continue
            if not result.get("game_id") or result.get("remake"):
                continue
            game = games.setdefault(result["game_id"], {"win": bool(result.get("win")),
                                                        "champion": result.get("champion"), "kinds": {}})
            game["kinds"].setdefault(e["kind"], []).append(e)

        by_model: Dict[str, Dict[str, Any]] = {}
        picks = {"followed": {"games": 0, "wins": 0}, "other": {"games": 0, "wins": 0}}
        for game in games.values():
            source = next(game["kinds"][k] for k in ("plan", "draft", "picks") if game["kinds"].get(k))
            last = max(source, key=lambda e: e.get("at", 0))
            model = last.get("model") or "?"
            stats = by_model.setdefault(model, {"model": model, "provider": last.get("provider"), "games": 0, "wins": 0})
            stats["games"] += 1
            stats["wins"] += int(game["win"])

            suggested = {_norm(e.get("suggestion")) for e in game["kinds"].get("picks") or [] if e.get("suggestion")}
            if suggested:
                bucket = picks["followed" if _norm(game["champion"]) in suggested else "other"]
                bucket["games"] += 1
                bucket["wins"] += int(game["win"])

        return {
            "games": len(games),
            "wins": sum(int(g["win"]) for g in games.values()),
            "pending": pending,
            "consultations": len(entries),
            "by_model": sorted(by_model.values(), key=lambda m: (-m["games"], m["model"])),
            "picks": picks,
        }
