"""
Estrategia de partida generada por IA (Claude o Gemini) a partir del scouting
(campeones, roles, matchup y composición).

Tres consultas por partida: los picks recomendados (selección de campeones, en pocos segundos), el
veredicto del draft con las runas (al cerrarse la selección) y la estrategia (pantalla de carga, con las
10 posiciones). Cada llamada puede tener coste en la API del proveedor, así que se cachean por composición.

Proveedor y modelo: se eligen en la app (botón «🧠 IA»), que los guarda como "ai_provider" y
"claude_model" / "gemini_model" en config.json. Sin "ai_provider" se usa el proveedor que tenga API key
(Claude primero).
"""
import os
import json
import re
import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import anthropic
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from cache import TTLCache
import match_advice as tactics
from live_build import EVOLVED_EQUIV
from build_advice import starter_allowed, starting_for_role, enrich_build
from roles import LANES
from plan_prompts import (PLAN_KINDS, TIMELINE_PHASES, PLAN_SCHEMA, PLAN_NO_LANES_SCHEMA,
                          LANE_INSTRUCTIONS, SYSTEM_PROMPT, PICKS_SYSTEM_PROMPT,
                          PICKS_SCHEMA, PICKS_PROMPT_LIST_SIZE, DRAFT_SYSTEM_PROMPT, DRAFT_SCHEMA)
from progress import usage_event
from config import get_setting, set_setting
from ddragon import STARTING_GOLD, get_ddragon

log = logging.getLogger(__name__)

# Cambia cuando cambian los prompts: el historial de la IA guarda con qué versión se generó cada consejo
PROMPT_VERSION = "2.2.1"

DEFAULT_MODEL = "claude-haiku-5-5"
# Flash Lite: en el nivel gratuito tiene mucha más cuota diaria (500 peticiones/día frente a 20 de
# 3.8 Flash) y responde rápido, que es lo que importa en el draft y en la pantalla de carga
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
# Si el principal está saturado (5xx), no responde o se quedó sin cuota (429), se prueba con este
GEMINI_FALLBACK_MODEL = "gemini-3.8-flash"
# La estrategia razona más (nivel medio) y el modelo de respaldo tarda más que Flash-Lite
GEMINI_TIMEOUT_MS = 45_000
# El razonamiento de Gemini cuenta dentro de este máximo: con poco margen la respuesta llega cortada
GEMINI_MAX_OUTPUT_TOKENS = 16_384
GEMINI_RETRY_CODES = (500, 503, 504)
# Si todos los modelos de Gemini están saturados, se espera un poco y se prueba otra vuelta, siempre que
# quede tiempo: los picks y el veredicto tienen que llegar dentro de la selección de campeones
GEMINI_RETRY_WAIT_SECONDS = 3
TASK_RETRY_SECONDS = {"picks": 12, "draft": 12, "plan": 40}
# Tras un error, los refrescos automáticos no reintentan hasta pasado este tiempo
ERROR_RETRY_SECONDS = 60
# Espera máxima para descargar las habilidades que falten antes de consultar a la IA (el veredicto del draft
# llega al cerrar la selección y no puede esperar; la estrategia, en la pantalla de carga, sí)
KIT_WAIT_SECONDS = {"draft": 1.5, "plan": 8.0}
PROVIDER_NAMES = {"claude": "Claude", "gemini": "Gemini"}

# Claude usa esfuerzo bajo de serie. Gemini mantiene el nivel medio para la estrategia.
TASK_EFFORT = {"picks": "low", "draft": "low", "plan": "low"}
TASK_THINKING_OFF = {"picks", "draft", "plan"}
# Cómo se apaga en cada modelo (solo con esfuerzo «high» o menor). Opus 5.5 no permite apagarlo: razona siempre.
CLAUDE_THINKING_OFF = {"claude-haiku-5-5": {"type": "disabled"}, "claude-sonnet-5-5": {"type": "between_tools"}}
THINKING_OFF_EFFORTS = ("low", "medium", "high")

# Server-side fallback de Anthropic (si el modelo rechaza la petición, la reintenta otro modelo en la misma
# llamada). Solo lo admiten estos modelos: Haiku no tiene fallback y con una lista de modelos daría error.
CLAUDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"
CLAUDE_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1"}

# Modelos que se pueden elegir desde la app (botón «🧠 IA»)
AI_MODELS = [
    {"id": "claude-opus-5-5", "provider": "claude", "name": "Claude Opus 5.5", "note": "el que mejor razona; el más caro"},
    {"id": "claude-sonnet-5-5", "provider": "claude", "name": "Claude Sonnet 5.5", "note": "intermedio; la mitad de precio que Opus"},
    {"id": "claude-haiku-5-5", "provider": "claude", "name": "Claude Haiku 5.5", "note": "rápido y muy barato"},
    {"id": "gemini-3.5-flash-lite", "provider": "gemini", "name": "Gemini 3.5 Flash-Lite", "note": "gratis; unas 500 consultas por día"},
    {"id": "gemini-3.8-flash", "provider": "gemini", "name": "Gemini 3.8 Flash", "note": "gratis; unas 20 consultas por día"},
]

FULL_BUILD_SLOTS = 6
MAX_CORE_ITEMS = FULL_BUILD_SLOTS
MAX_SITUATIONAL_ITEMS = 6
MIN_SITUATIONAL_ITEMS = 2     # si la IA da menos (o se descartan), se completan con los habituales de Lolalytics
MAX_STARTING_ITEMS = 5
# Objetos que construye tu campeón según Lolalytics (% de partidas en que lo compra):
POOL_PROMPT_SIZE = 20         # cuántos se le pasan a la IA
POOL_MIN_PICK = 1.0           # desde qué % cuentan como opción habitual (prompt, relleno y otras opciones)
POOL_FIT_MIN_PICK = 0.3       # desde qué % un objeto «encaja» con el campeón aunque su tipo no lo parezca
MAX_OTHER_OPTIONS = 8         # otras opciones habituales que se muestran debajo de la build
SUPPORT_ROLES = ("utility", "support")
NON_SR_MODES = ("ARAM", "CHERRY")
ARAM_STARTING_GOLD = 1400

def _rank_text(player: Dict[str, Any]) -> str:
    rank = player.get("rank") or {}
    tier = str(rank.get("tier") or "").upper()
    if not tier or tier in ("UNRANKED", "ANONIMO"):
        return "rango desconocido"
    text = f"{tier.title()} {rank.get('division', '')}".strip()
    if player.get("recent_wr"):
        text += f", {player['recent_wr']}% WR reciente"
    return text


def _champion_ready(name: Optional[str]) -> bool:
    return bool(name) and name not in ("Eligiendo...", "Desconocido")


def _norm(name: Any) -> str:
    """Nombre comparable: 'Kai'Sa', 'Kaisa' y 'KAISA' son el mismo campeón."""
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


# Grupos de objetos mutuamente exclusivos en LoL (el juego impide comprar dos del mismo grupo)
EXCLUSIVE_ITEM_GROUPS = {
    "armor_pen": {"lorddominiksregards", "mortalreminder", "seryldasgrudge", "blackcleaver", "terminus"},
    "magic_pen": {"voidstaff", "cryptbloom", "bloodletterscurse"},
    "lifeline": {"steraksgage", "mawofmalmortius", "immortalshieldbow", "archangelsstaff", "seraphsembrace"},
    "hydra": {"ravenoushydra", "titanichydra", "profanehydra", "stridebreaker"},
    "tear": {"manamune", "muramana", "archangelsstaff", "seraphsembrace", "wintersapproach", "fimbulwinter"},
    "immolate": {"sunfireaegis", "hollowradiance"},
}


def _exclusive_groups(item_id: Any) -> set:
    name = _norm(get_ddragon().item_name(item_id))
    return {group for group, members in EXCLUSIVE_ITEM_GROUPS.items() if name in members}


def damage_split(players: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Campeones de un equipo por tipo de daño ("ad", "ap", "tank") según Data Dragon; los desconocidos no cuentan."""
    split: Dict[str, List[str]] = {"ad": [], "ap": [], "tank": []}
    for p in players:
        # Los enchanters marcados en build_context no cuentan como amenaza AP principal para descartar armadura
        if p.get("enchanter"):
            continue
        if p.get("damage") in split and _champion_ready(p.get("champion")):
            split[p["damage"]].append(p["champion"])
    return split


def item_marks(item_id: Any) -> str:
    """Marcas para el catálogo del prompt: " [armadura]", " [RM]", " [armadura, RM, anticuración]"... o ""."""
    dd = get_ddragon()
    resists = dd.item_resists(item_id)
    marks = [label for key, label in (("armor", "armadura"), ("mr", "RM")) if key in resists]
    if dd.item_antiheal(item_id):
        marks.append("anticuración")
    return f" [{', '.join(marks)}]" if marks else ""


def _strip_marks(name: Any) -> Any:
    """Nombre sin las marcas del catálogo que a veces copia la IA ("Thornmail [armadura]")."""
    return re.sub(r"\s*\[[^\]]*\]\s*$", "", name) if isinstance(name, str) else name


# Formato de player_profile.summarize_recent_games: "Kaisa (4P, 25.0% WR)"
_RECENT_RE = re.compile(r"^(?P<name>.+?) \((?P<games>\d+)P, (?P<wr>[\d.]+)% WR\)$")


def _recent_champions(player: Dict[str, Any], dd: Any = None) -> List[Dict[str, Any]]:
    """
    Campeones más jugados en las últimas partidas del jugador (hasta 3), si el scouting los tiene, con el
    nombre visible ('MonkeyKing' -> 'Wukong', 'Kaisa' -> "Kai'Sa") cuando Data Dragon lo conoce.
    """
    out = []
    for raw in (player.get("top_champions") or [])[:3]:
        match = _RECENT_RE.match(str(raw))
        if match:
            wr = float(match["wr"])
            name = (dd.champion_name(match["name"]) if dd else None) or match["name"]
            out.append({"champion": name, "games": int(match["games"]), "winrate": int(wr) if wr.is_integer() else wr})
    return out


def _recent_text(recent: List[Dict[str, Any]]) -> str:
    return ", ".join(f"{r['champion']} {r['games']} {'partida' if r['games'] == 1 else 'partidas'} ({r['winrate']}% WR)"
                     for r in recent)


def _off_champion(player: Dict[str, Any], recent: List[Dict[str, Any]], dd: Any) -> bool:
    """True si hay historial reciente y el campeón de esta partida no está entre los que más jugó."""
    if not recent:
        return False

    def names(champion: Any) -> set:
        # El historial puede traer el identificador interno ("MonkeyKing") o el nombre ("Wukong")
        return {n for n in (_norm(champion), _norm(dd.champion_folder(champion))) if n}

    wanted = names(player.get("champion_name"))
    return bool(wanted) and not any(names(r["champion"]) & wanted for r in recent)


def _streak_text(player: Dict[str, Any]) -> str:
    """Solo las rachas de victorias: la app no etiqueta a otros jugadores en negativo (normas de Riot)."""
    count = int(player.get("streak_count") or 0)
    return f"racha de {count} victorias" if player.get("streak_type") == "W" and count >= 3 else ""


class PlanError(Exception):
    """Error conocido del proveedor de IA, con un mensaje listo para mostrar al usuario."""


class GamePlanService:
    def __init__(self, build_provider: Optional[Callable[[str, Optional[str]], Optional[Dict[str, Any]]]] = None,
                 history: Any = None,
                 aram_build_provider: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None):
        # build_provider(campeón, rol) -> build de Lolalytics, para que la IA parta de la build del meta
        self._build_provider = build_provider
        # aram_build_provider(campeón) -> build de ARAM de Lolalytics (en ARAM se usa esta)
        self._aram_build_provider = aram_build_provider
        # Historial de la IA (ai_history.AIHistory): cada consejo con su modelo, para cruzarlo con el resultado
        self._history = history
        self._cache = TTLCache(ttl_seconds=3600, max_entries=50)
        # Último error por composición: los refrescos automáticos lo devuelven en vez de volver a llamar
        # a la API en bucle. El botón «Reintentar» (force=True) siempre hace una petición nueva.
        self._errors = TTLCache(ttl_seconds=ERROR_RETRY_SECONDS, max_entries=50)
        self._lock = threading.Lock()
        self._clients: Dict[str, Any] = {}

    def _record(self, task: str, provider: str, model: str, **fields: Any) -> None:
        """Guarda la consulta en el historial de la IA; un fallo aquí nunca afecta a la respuesta."""
        if self._history is None:
            return
        try:
            effort = self.effort_for(task, provider)
            thinking_off = provider == "claude" and self.claude_thinking(task, model, effort) is not None
            self._history.record(task, provider=provider, model=model, effort=effort,
                                 thinking="off" if thinking_off else None, prompt_version=PROMPT_VERSION, **fields)
        except Exception:
            log.exception("No se pudo guardar la consulta en el historial de la IA")

    # --------------------------------------------------------- proveedor

    @staticmethod
    def _anthropic_key() -> str:
        return get_setting("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY", "")

    @staticmethod
    def _gemini_key() -> str:
        return (get_setting("gemini_api_key") or os.environ.get("GOOGLE_API_KEY", "")
                or os.environ.get("GEMINI_API_KEY", ""))

    def provider(self) -> Optional[str]:
        """'claude', 'gemini' o None si no hay ninguna API key configurada."""
        keys = {"claude": self._anthropic_key(), "gemini": self._gemini_key()}
        chosen = (get_setting("ai_provider") or "").lower()
        if chosen in keys and keys[chosen]:
            return chosen
        return next((name for name, key in keys.items() if key), None)

    def is_configured(self) -> bool:
        return self.provider() is not None

    # ----------------------------------------------------------- guardar una key

    @staticmethod
    def clean_key(raw: Any) -> str:
        """
        La key tal como se pegó, sin lo que se cuela al copiar: espacios, caracteres invisibles, comillas o
        un «ANTHROPIC_API_KEY=» delante.
        """
        key = re.sub(r"[​-‏⁠﻿]", "", str(raw or "")).strip().strip("'\"`").strip()
        key = re.sub(r"^(export\s+)?(ANTHROPIC_API_KEY|GEMINI_API_KEY|GOOGLE_API_KEY)\s*[=:]\s*", "", key, flags=re.I)
        return key.strip().strip("'\"`").strip()

    @staticmethod
    def guess_provider(key: str) -> Optional[str]:
        """Por el formato: las de Anthropic empiezan por «sk-ant-», las de Google AI Studio por «AIza» o «AQ.»."""
        if key.lower().startswith("sk-ant"):
            return "claude"
        if key.startswith(("AIza", "AQ.")):
            return "gemini"
        return None

    @staticmethod
    def check_key(provider: str, key: str) -> Optional[bool]:
        """¿La acepta el proveedor? Consulta un modelo (sin generar texto, sin coste). None: no se pudo comprobar."""
        try:
            if provider == "claude":
                anthropic.Anthropic(api_key=key, timeout=15.0, max_retries=0).models.retrieve(DEFAULT_MODEL)
            else:
                client = genai.Client(api_key=key, http_options=genai_types.HttpOptions(
                    timeout=15_000, retry_options=genai_types.HttpRetryOptions(attempts=1)))
                client.models.get(model=DEFAULT_GEMINI_MODEL)
            return True
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            return False
        except anthropic.NotFoundError:
            return True   # la key vale; ese modelo concreto no
        except genai_errors.APIError as e:
            return True if e.code == 404 else (False if e.code in (400, 401, 403) else None)
        except Exception as e:
            log.warning("No se pudo comprobar una key de %s: %s", provider, e)
            return None

    def save_key(self, raw: Any) -> Dict[str, Any]:
        """
        Guarda una key pegada en la app. Se comprueba antes de guardarla: una key rechazada nunca reemplaza a la
        que ya había. Si el formato no dice de quién es, se prueba con Anthropic y con Google.
        """
        key = self.clean_key(raw)
        if len(key) < 20 or any(c.isspace() for c in key):
            return {"ok": False, "message": "Eso no parece una API key completa. Cópiala entera, sin espacios."}
        guess = self.guess_provider(key)
        for provider in ([guess] if guess else ["claude", "gemini"]):
            valid = self.check_key(provider, key)
            if valid is False:
                continue
            if valid is None and not guess:
                break   # sin conexión y formato desconocido: no se sabe dónde guardarla
            if set_setting("anthropic_api_key" if provider == "claude" else "gemini_api_key", key) is False:
                return {"ok": False, "message": "Windows no pudo guardar la clave de forma segura."}
            set_setting("ai_provider", provider)
            log.info("Clave de %s guardada%s", provider, "" if valid else " (sin comprobar)")
            return {"ok": True, "provider": provider, "checked": bool(valid)}
        if guess:
            return {"ok": False, "message": f"{PROVIDER_NAMES[guess]} rechazó la key. No se guardó (la anterior sigue)."}
        return {"ok": False, "message": "Ni Anthropic ni Google aceptaron esa key, así que no se guardó. Las de Claude "
                                        "empiezan por «sk-ant-» y la consola solo la muestra completa al crearla: si no "
                                        "la copiaste entonces, crea una nueva."}

    @staticmethod
    def model_for(provider: str) -> str:
        if provider == "gemini":
            return get_setting("gemini_model") or DEFAULT_GEMINI_MODEL
        return get_setting("claude_model") or DEFAULT_MODEL

    @staticmethod
    def model_name(model_id: Optional[str]) -> Optional[str]:
        """Nombre legible ('claude-haiku-5-5' -> 'Claude Haiku 5.5'); el ID tal cual si no es de la lista."""
        return next((m["name"] for m in AI_MODELS if m["id"] == model_id), model_id)

    def keys(self) -> Dict[str, bool]:
        """Qué proveedores tienen API key guardada (sin exponer las keys)."""
        return {"claude": bool(self._anthropic_key()), "gemini": bool(self._gemini_key())}

    def model_choices(self) -> List[Dict[str, Any]]:
        """Modelos para elegir en la app, con si su proveedor tiene key y cuál está en uso."""
        provider, keys = self.provider(), self.keys()
        choices = [dict(m) for m in AI_MODELS]
        # Un modelo puesto a mano en config.json («claude_model» / «gemini_model») también aparece
        for p in ("claude", "gemini"):
            custom = self.model_for(p)
            if not any(m["id"] == custom for m in choices):
                choices.append({"id": custom, "provider": p, "name": custom, "note": "puesto en config.json"})
        for m in choices:
            m["available"] = keys[m["provider"]]
            m["selected"] = m["provider"] == provider and m["id"] == self.model_for(provider)
        return choices

    def select_model(self, model_id: str) -> Dict[str, Any]:
        """Elige el modelo desde la app (y con él el proveedor). Devuelve el estado nuevo, ya comprobado."""
        choice = next((m for m in self.model_choices() if m["id"] == model_id), None)
        if not choice:
            return {**self.status(), "ok": False, "message": "Ese modelo no está en la lista."}
        if not choice["available"]:
            return {**self.status(), "ok": False,
                    "message": f"Primero guarda una API key de {PROVIDER_NAMES[choice['provider']]}."}
        set_setting("claude_model" if choice["provider"] == "claude" else "gemini_model", model_id)
        set_setting("ai_provider", choice["provider"])
        log.info("Modelo de IA elegido: %s", model_id)
        return {**self.status(validate=True), "ok": True}

    def status(self, validate: bool = False) -> Dict[str, Any]:
        """
        Estado de la IA para la interfaz. Con validate=True consulta el modelo en la API del proveedor
        (no genera texto, así que no tiene coste) para comprobar que la key funciona.
        valid: True / False / None (no se pudo comprobar, por ejemplo sin conexión).
        keys: qué proveedores tienen key; models: los modelos que se pueden elegir.
        """
        provider = self.provider()
        extra = {"keys": self.keys(), "models": self.model_choices()}
        if not provider:
            return {"configured": False, "provider": None, "provider_id": None, "model": None, "model_name": None,
                    "valid": False, **extra}
        model = self.model_for(provider)
        result = {"configured": True, "provider": PROVIDER_NAMES[provider], "provider_id": provider, "model": model,
                  "model_name": self.model_name(model), "valid": None, **extra}
        if not validate:
            return result
        try:
            if provider == "gemini":
                self._get_client("gemini").models.get(model=model)
            else:
                self._get_client("claude").models.retrieve(model)
            result["valid"] = True
        except genai_errors.APIError as e:
            if e.code == 404:
                result.update(valid=True, message=f"La key funciona, pero el modelo {model} no está disponible "
                                                  "(gemini_model). Elige otro en la lista.")
            else:
                result.update(valid=False, message="La API key de Gemini fue rechazada.")
        except anthropic.NotFoundError:
            result.update(valid=True, message=f"La key funciona, pero el modelo {model} no está disponible. "
                                              "Elige otro en la lista.")
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            result.update(valid=False, message="La API key de Anthropic fue rechazada.")
        except Exception as e:
            log.warning("No se pudo comprobar la key de %s: %s", provider, e)
            result["message"] = "No se pudo comprobar la key (¿sin conexión?)."
        return result

    def _get_client(self, provider: str) -> Any:
        key = self._anthropic_key() if provider == "claude" else self._gemini_key()
        cached = self._clients.get(provider)
        if cached is None or cached[0] != key:
            if provider == "claude":
                client = anthropic.Anthropic(api_key=key, timeout=90.0, max_retries=2)
            else:
                # Sin reintentos automáticos del SDK (llegaba a tardar más de un minuto en fallar):
                # el cambio de modelo ante saturación lo hace _call_gemini
                client = genai.Client(api_key=key, http_options=genai_types.HttpOptions(
                    timeout=GEMINI_TIMEOUT_MS, retry_options=genai_types.HttpRetryOptions(attempts=1)))
            self._clients[provider] = (key, client)
        return self._clients[provider][1]

    # ----------------------------------------------------------- contexto

    @staticmethod
    def build_context(scout: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Datos de la partida que necesita el plan, o None si todavía no hay suficientes."""
        if not scout or scout.get("status") not in ("champ_select", "in_game"):
            return None
        allies = scout.get("allies") or []
        me = next((p for p in allies if p.get("is_me")), None)
        if not me or not _champion_ready(me.get("champion_name")):
            return None
        enemies = [e for e in scout.get("enemies") or [] if _champion_ready(e.get("champion_name"))]
        if not enemies:
            return None

        dd = get_ddragon()
        in_game = scout["status"] == "in_game"
        game_mode = str(scout.get("game_mode") or "").upper()
        no_lanes = game_mode in NON_SR_MODES

        def describe(p: Dict[str, Any]) -> Dict[str, Any]:
            recent = _recent_champions(p, dd)
            return {
                "champion": p.get("champion_name"),
                # En ARAM/Arena no existen carriles ni rol de support
                "role": "" if no_lanes else (p.get("assigned_position") or "").lower(),
                # Posición deducida (Smite + meta) porque el juego aún no la confirmó
                "role_inferred": False if no_lanes else bool(p.get("position_inferred")),
                "damage": dd.damage_type(p.get("champion_id") or p.get("champion_name")) or "",
                "enchanter": dd.is_enchanter(p.get("champion_id") or p.get("champion_name")),
                "rank": _rank_text(p),
                # Hechizos de invocador (Flash, Teleport, Ignite...): cambian cómo se juega la línea
                "spells": [s for s in p.get("spells") or [] if s],
                # Campeones más jugados en sus últimas partidas y si este no está entre ellos
                "recent": _recent_text(recent),
                "off_champion": _off_champion(p, recent, dd),
                "streak": _streak_text(p),
            }

        my_role = "" if no_lanes else (me.get("assigned_position") or "").lower()
        lane_opponent = None
        if in_game and my_role and not no_lanes:
            rival = next((e for e in enemies if (e.get("assigned_position") or "").lower() == my_role), None)
            lane_opponent = rival.get("champion_name") if rival else None
            if rival and rival.get("position_inferred"):
                lane_opponent = f"{lane_opponent} (posición deducida, sin confirmar)"

        matchup = None if no_lanes else (scout.get("direct_matchup") or None)
        if matchup:
            matchup = {k: matchup.get(k) for k in ("enemy_champion", "winrate", "games", "difficulty", "counter_notes",
                                                   "rival_inferred")}

        balance = scout.get("team_balance") or None
        if balance:
            balance = {
                "ally_win_prob": balance.get("ally_win_prob"),
                "ally_damage": (balance.get("allies_stats") or {}).get("damage_profile", {}).get("summary"),
                "enemy_damage": (balance.get("enemies_stats") or {}).get("damage_profile", {}).get("summary"),
            }

        return {
            "phase": scout["status"],
            "game_id": str(scout.get("game_id") or ""),
            "patch": dd.version,
            "memory": scout.get("personal_context", ""),
            "no_frontline": bool(len(allies) == 5 and not any(dd.is_frontline(p.get("champion_name")) for p in allies)),
            "game_mode": game_mode,
            # 'MAYHEM' en ARAM: Mayhem (aumentos durante la partida)
            "game_variant": str(scout.get("game_variant") or "").upper() if game_mode == "ARAM" else "",
            "me": {**describe(me), "role": my_role},
            "allies": [describe(p) for p in allies if not p.get("is_me") and _champion_ready(p.get("champion_name"))],
            "enemies": [describe(e) for e in enemies],
            "enemy_positions_known": in_game,
            "lane_opponent": lane_opponent,
            "matchup": matchup,
            "balance": balance,
            "my_champion_locked": in_game or bool(me.get("champion_locked", True)),
            "draft_verdict": scout.get("draft_verdict") or None,
            "draft_data": scout.get("draft_data"),
        }

    @staticmethod
    def cache_key(ctx: Dict[str, Any]) -> str:
        def team(players: List[Dict[str, Any]]) -> str:
            return ",".join(sorted(f"{p['champion']}:{p['role']}" for p in players))
        mode = ctx.get("game_mode") or ""
        parts = [ctx["phase"], ctx["me"]["champion"], ctx["me"]["role"], team(ctx["allies"]), team(ctx["enemies"])]
        if mode and mode != "CLASSIC":
            parts.insert(0, mode)
        return "|".join([ctx.get("game_id", ""), ctx.get("game_variant", ""), *parts])

    @staticmethod
    def player_details(p: Dict[str, Any]) -> str:
        """Hechizos, últimas partidas y racha del jugador, para su línea del prompt ('' si no hay datos)."""
        out = []
        if p.get("spells"):
            out.append("hechizos " + " + ".join(p["spells"]))
        if p.get("recent"):
            out.append("últimas partidas: " + p["recent"])
        if p.get("off_champion"):
            out.append(f"{p['champion']} no está entre los que más jugó últimamente")
        if p.get("streak"):
            out.append(p["streak"])
        return "; ".join(out)

    @staticmethod
    def kit_line(champion: str, kit: Dict[str, Any], ult_only: bool = False) -> str:
        """Una línea con las habilidades del campeón (o solo su definitiva) para el prompt."""
        def spell(s: Dict[str, Any]) -> str:
            cooldown = f" (CD {s['cooldown']} s)" if s.get("cooldown") and s["cooldown"] != "0" else ""
            return f"{s['key']} {s['name']}{cooldown}" + (f": {s['text']}" if s.get("text") else "")

        spells = [s for s in kit.get("spells") or [] if s.get("name")]
        if ult_only:
            ult = next((s for s in spells if s.get("key") == "R"), None)
            return f"- {champion}: {spell(ult)}" if ult else ""
        passive = kit.get("passive") or {}
        parts = ([f"pasiva {passive['name']}" + (f": {passive['text']}" if passive.get("text") else "")]
                 if passive.get("name") else [])
        parts += [spell(s) for s in spells]
        # «·» separa habilidades: algunos nombres ya traen «|» (las de dos formas, como las de Yunara)
        return f"- {champion}: " + " · ".join(parts) if parts else ""

    @staticmethod
    def format_prompt(ctx: Dict[str, Any]) -> str:
        details = GamePlanService.player_details

        game_mode = ctx.get("game_mode") or ""

        def line(p: Dict[str, Any]) -> str:
            if game_mode in NON_SR_MODES:
                dmg = f"daño {p['damage'].upper()}" if p["damage"] else ""
                extra = details(p)
                head = "; ".join(part for part in (dmg, p["rank"], extra) if part)
                return f"- {p['champion']} ({head})" if head else f"- {p['champion']}"
            role = (f"{p['role']}, posición deducida" if p.get("role_inferred") else p["role"]) or "rol desconocido"
            dmg = f", daño {p['damage'].upper()}" if p["damage"] else ""
            extra = details(p)
            return f"- {p['champion']} ({role}{dmg}; {p['rank']}{'; ' + extra if extra else ''})"

        me = ctx["me"]
        my_extra = details(me)
        mode_note = []
        if game_mode == "ARAM":
            mode_note = [
                "Modo de juego: ARAM (Abismo de los Lamentos — un solo carril 5v5, SIN rol de support ni jungla, "
                "NO compres World Atlas ni mejoras de support ni objetos de jungla, sin dragones ni Barón, "
                "empiezas con 1400 de oro y no puedes volver a base a comprar hasta morir). Adapta toda la estrategia y la build a ARAM."
            ]
            if ctx.get("game_variant") == "MAYHEM":
                mode_note.append(
                    "Variante: ARAM: Mayhem — durante la partida cada jugador elige aumentos en varias rondas y eso "
                    "cambia cómo pega cada campeón. No sabes cuáles saldrán: deja la build y el plan abiertos a "
                    "adaptarse a los aumentos y avisa qué tipo de aumento potencia más a tu campeón."
                )
        elif game_mode == "CHERRY":
            mode_note = [
                "Modo de juego: Arena (rondas 2v2 sin carriles, sin rol de support ni jungla ni objetivos épicos). Adapta la estrategia y objetos a Arena."
            ]
        role_label = game_mode if game_mode in NON_SR_MODES else (me["role"] or "rol desconocido")
        parts = [
            f"Parche {ctx['patch']}. Fase: {'Pantalla de carga' if ctx['phase'] == 'in_game' else 'Selección de campeones'}.",
            *mode_note,
            f"TÚ: {me['champion']} en {role_label}"
            f"{', daño ' + me['damage'].upper() if me['damage'] else ''} ({me['rank']}{'; ' + my_extra if my_extra else ''}).",
            "",
            "Tus aliados:",
            *([line(p) for p in ctx["allies"]] or ["- (todavía sin elegir)"]),
            "",
            "Rivales" + ("" if (ctx["enemy_positions_known"] or game_mode in NON_SR_MODES) else " (posiciones aún no confirmadas)") + ":",
            *[line(p) for p in ctx["enemies"]],
        ]
        if game_mode in ("", "CLASSIC"):
            pairs = ctx.get("matchups") or tactics.lane_pairs(ctx, ctx.get("draft_data"))
            parts.append("Duelos actuales (aliado vs rival, ? = probable). Prioridad sobre el draft:")
            for lane in LANES:
                pair = pairs.get(lane)
                duel = (f"{pair['ally']} vs {pair['enemy']}" + (" ?" if pair["inferred"] else "")
                        if pair else "sin confirmar")
                parts.append(f"{lane}: {duel}")
        if ctx.get("lane_opponent"):
            parts += ["", f"Rival directo de línea: {ctx['lane_opponent']}."]
        m = ctx.get("matchup")
        if m:
            # En la selección es la única mención del rival: se avisa que su línea se dedujo por su campeón
            deduced = " (rival de línea deducido por su campeón, sin confirmar)" \
                if m.get("rival_inferred") and not ctx.get("lane_opponent") else ""
            parts += ["", f"Matchup según Lolalytics contra {m['enemy_champion']}{deduced}: {m['winrate']}% de victorias "
                          f"en {m['games']} partidas ({m['difficulty']})."]
            if m.get("counter_notes"):
                parts += [f"Notas: {' '.join(m['counter_notes'])}"]
        b = ctx.get("balance")
        if b:
            parts += ["", f"Índice orientativo de tu equipo (no es probabilidad de victoria): {b['ally_win_prob']}/100. "
                          f"Daño aliado: {b['ally_damage']}. Daño rival: {b['enemy_damage']}."]
        split = damage_split(ctx["enemies"])
        if any(split.values()):
            names = lambda key: f" ({', '.join(split[key])})" if split[key] else ""
            parts += ["", f"Tipo de daño de los rivales: {len(split['ad'])} AD{names('ad')}, {len(split['ap'])} AP{names('ap')}, "
                          f"{len(split['tank'])} tanques{names('tank')}."]
        if tactics.bot_partner(ctx):
            parts.append("Dúo inicial en bot: " + me["champion"] + " + " + tactics.bot_partner(ctx)
                         + ". Empiecen juntos. No asignes otra línea en 0-3.")
        if ctx.get("memory"):
            parts.append("Adaptá una acción a tu historial en este rol, sin repetir cifras: " + ctx["memory"])
        if ctx.get("no_frontline"):
            parts.append("Sin primera línea clara. No presupongas un tanque aliado.")
        if tactics.combo(ctx):
            parts.append("Referencia de tu campeón: " + tactics.combo(ctx))
        if ctx.get("draft_verdict"):
            parts += ["", ctx["draft_verdict"]]
        kits = ctx.get("kits") or {}
        # Conservar el kit propio, el enfrentamiento directo y las parejas de bot.
        focus = {me["champion"], (ctx.get("matchup") or {}).get("enemy_champion")}
        roles = {me.get("role")} - {"", None}
        bot = {"bottom", "adc", *SUPPORT_ROLES}
        if roles & bot:
            roles |= bot
        focus.update(p["champion"] for p in ctx["allies"] + ctx["enemies"] if p.get("role") in roles)
        kit_lines = [GamePlanService.kit_line(name, kit, ult_only=name not in focus) for name, kit in kits.items()]
        if any(kit_lines):
            parts += ["", f"Habilidades de cada campeón en el parche {ctx['patch']} (resumen de Data Dragon, en inglés; "
                          "CD = enfriamiento por nivel de la habilidad):", *[l for l in kit_lines if l]]
        base = ctx.get("base_build") or {}
        if base.get("core"):
            source = "Build base de Lolalytics" + (" en ARAM" if base.get("aram") else "")
            parts += ["", f"{source} para {me['champion']}: inicio {', '.join(base.get('starting') or []) or '-'}; "
                          f"core en orden de compra {', '.join(base['core'])}"
                          + (f"; situacionales habituales {', '.join(base['situational'])}" if base.get("situational") else "")
                          + (f"; habilidades {' > '.join(base['skills'])}" if base.get("skills") else "") + "."]
        stat = lambda i: f"{i['name']} ({i['pick']:g}%, {i['wr']:g}% WR)"
        pool = [i for i in base.get("pool") or [] if i["pick"] >= POOL_MIN_PICK][:POOL_PROMPT_SIZE]
        if pool:
            parts += ["", f"Objetos que construye {me['champion']} {'en ARAM' if base.get('aram') else 'en tu rol'} "
                          "según Lolalytics (% de partidas en que lo "
                          "compra y % de victorias con él): " + "; ".join(map(stat, pool)) + "."]
        boots = [i for i in base.get("boots_pool") or [] if i["pick"] >= POOL_MIN_PICK]
        if boots:
            parts += [f"Botas que usa: {'; '.join(map(stat, boots))}."]
        catalog = ctx.get("item_catalog") or []
        if catalog:
            parts += ["", f"Catálogo de objetos del parche que encajan con {me['champion']} (usa estos nombres exactos, "
                          "sin las marcas entre corchetes: [armadura] y [RM] dicen qué resistencia da cada objeto y "
                          "[anticuración] si aplica heridas graves):", "; ".join(catalog)]
        starters = ctx.get("starter_catalog") or []
        if starters:
            start_head = (
                f"Catálogo de inicio (en {game_mode} empiezas con {ARAM_STARTING_GOLD} de oro; sin objetos de support ni jungla):"
                if game_mode == "ARAM"
                else "Catálogo de inicio (precio en oro; empiezas con 500):"
            )
            parts += ["", start_head,
                      "; ".join(f"{i['name']} ({i['gold']})" if i.get("gold") else i["name"] for i in starters)]
        parts += ["", "Dame mi plan de partida."]
        return "\n".join(parts)

    # ------------------------------------------------------------ plan

    @staticmethod
    def _complete_draft_key(ctx: Dict[str, Any]) -> Optional[str]:
        """Solo heredar un plan manual si coinciden la partida, ambos equipos y el duelo de línea."""
        if not ctx["game_id"] or not ctx["my_champion_locked"] or len(ctx["allies"]) != 4 or len(ctx["enemies"]) != 5:
            return None
        opponent = (ctx.get("matchup") or {}).get("enemy_champion") or ""
        if ctx["game_mode"] not in NON_SR_MODES:
            if not opponent or not ctx["me"]["role"]:
                return None
            if ctx["phase"] == "in_game" and (ctx.get("lane_opponent") or "").split(" (")[0] != opponent:
                return None
        # En selección Riot no revela roles rivales. Se coteja el rival directo por separado.
        teams = [sorted(p["champion"] for p in ctx[side]) for side in ("allies", "enemies")]
        return "draft|" + json.dumps([ctx["game_id"], ctx["game_mode"] or "CLASSIC", ctx["game_variant"],
                                     ctx["me"]["champion"], ctx["me"]["role"], opponent, teams])

    def get_plan(self, scout: Optional[Dict[str, Any]], force: bool = False) -> Dict[str, Any]:
        """
        Devuelve {"status": ...}:
        - "ok" con "plan", "headline" y "cached"
        - "not_configured" si falta la API key de Anthropic
        - "waiting" si todavía no hay datos suficientes (force=True genera igual si hay algún rival)
        - "error" con "message"
        """
        provider = self.provider()
        if not provider:
            return {"status": "not_configured",
                    "message": "Configura una API key de Gemini o de Anthropic con el botón «🧠 IA» de arriba para generar la estrategia."}

        ctx = self.build_context(scout)
        if not ctx:
            return {"status": "waiting", "message": "Elige campeón y espera a ver picks rivales para generar la estrategia."}
        if force and ctx["phase"] == "champ_select" and not ctx["enemies"]:
            return {"status": "waiting", "message": "Espera a ver algún pick rival para generar la estrategia."}

        model = self.model_for(provider)
        prefix = f"{provider}|{model}|{scout.get('account_key') or ''}|"
        key = prefix + self.cache_key(ctx)
        draft_key = self._complete_draft_key(ctx)
        # Un solo pedido a la vez: los refrescos de la interfaz esperan y luego leen la caché
        with self._lock:
            if not force:
                cached = self._cache.get(key)
                if cached is not None:
                    return {**cached, "cached": True}
                if ctx["phase"] == "champ_select":
                    return {"status": "waiting", "message": "El plan se genera al cargar la partida. "
                            "Generarlo ahora consume una consulta y el draft todavía puede cambiar."}
                if draft_key:
                    draft = self._cache.get(prefix + draft_key)
                    if draft:
                        self._cache.set(key, draft)
                        return {**draft, "cached": True}
                last_error = self._errors.get(key)
                if last_error is not None:
                    return {**last_error, "cached": True}
            try:
                result = self._request_plan(provider, ctx)
            except PlanError as e:
                result = {"status": "error", "message": str(e)}
            except (ValueError, KeyError) as e:
                log.error("Respuesta de estrategia inválida: %s", e)
                result = {"status": "error", "message": "La IA devolvió una respuesta que no se pudo leer."}
            if result.get("status") == "ok":
                self._cache.set(key, result)
                if draft_key and ctx["phase"] == "champ_select":
                    self._cache.set(prefix + draft_key, result)
            else:
                self._errors.set(key, result)
            return {**result, "cached": False}

    @staticmethod
    def _is_sr_role_locked_item(item_id: Any, dd: Any = None) -> bool:
        """Objetos exclusivos de misión de support o de jungla de la Grieta (no existen en ARAM/Arena)."""
        dd = dd or get_ddragon()
        if dd.item_from_quest(item_id):
            return True
        tags = set(dd.item_tags(item_id))
        if ("GoldPer" in tags and "Lane" in tags) or ("Jungle" in tags and "Consumable" not in tags and "Lane" not in tags):
            return True
        return _norm(dd.item_name(item_id)) == "worldatlas"

    def _base_build(self, ctx: Dict[str, Any]) -> Optional[Dict[str, List[str]]]:
        champion = ctx["me"]["champion"]
        build = None
        aram = (ctx.get("game_mode") or "").upper() == "ARAM"
        # En ARAM, la build de ARAM de Lolalytics: sin rol, la de la Grieta sería la de su línea principal
        # (la de support para Lux, con World Atlas), que no sirve en el Abismo
        aram_provider = getattr(self, "_aram_build_provider", None)
        if aram and aram_provider:
            try:
                build = aram_provider(champion) or None
            except Exception as e:
                log.warning("Sin build de ARAM de %s en Lolalytics (se usa la de la Grieta): %s", champion, e)
        if build is None:
            if not self._build_provider:
                return None
            try:
                build = self._build_provider(champion, ctx["me"]["role"] or None) or {}
            except Exception as e:
                log.warning("No se pudo obtener la build base de %s: %s", champion, e)
                return None
        popular = build.get("most_popular") or {}
        items = popular.get("items") or {}
        dd = get_ddragon()
        non_sr = (ctx.get("game_mode") or "").upper() in NON_SR_MODES

        def allowed_base(item_dict: Dict[str, Any]) -> bool:
            iid = item_dict.get("id") or dd.item_id_by_name(item_dict.get("name"), ctx.get("game_mode"))
            if iid and not dd.item_available(iid, ctx.get("game_mode")):
                return False
            if iid and not starter_allowed(dd, iid, ctx["me"]["role"], ctx.get("game_mode")):
                return False
            if non_sr and iid and self._is_sr_role_locked_item(iid, dd):
                return False
            return True

        names = lambda key: [i.get("name") for i in items.get(key) or [] if i.get("name") and allowed_base(i)]
        # Todos los objetos finales que construye en este rol (sin botas) y las botas que usa, por popularidad
        table = lambda key, boots: [i for i in build.get(key) or []
                                    if dd.item_is_complete(i.get("id")) and dd.item_is_boots(i.get("id")) == boots
                                    and allowed_base(i)]
        return {"starting": names("starting"), "core": names("core"), "situational": names("situational")[:6],
                "skills": self.skill_letters((popular.get("skills") or {}).get("priority")),
                "pool": table("item_pool", False), "boots_pool": table("boots_pool", True),
                "aram": bool(build.get("aram"))}

    @staticmethod
    def pool_ids(base: Optional[Dict[str, Any]], min_pick: float = POOL_FIT_MIN_PICK) -> set:
        """IDs de los objetos que construye tu campeón en tu rol según Lolalytics (vacío si no se conoce)."""
        if not base:
            return set()
        dd = get_ddragon()
        ids = {i["id"] for key in ("pool", "boots_pool") for i in base.get(key) or [] if i.get("pick", 0) >= min_pick}
        named = [*(base.get("core") or []), *(base.get("situational") or [])]
        return ids | {i for i in (dd.item_id_by_name(n, "ARAM" if base.get("aram") else "") for n in named) if i}

    @staticmethod
    def item_fits(item_id: Any, me: Optional[Dict[str, Any]], pool: Optional[set] = None,
                  game_mode: str = "") -> bool:
        """
        Si el objeto encaja con tu campeón. Los que construye en tu rol según Lolalytics, siempre (salvo
        reglas duras de mapa/campeón como botas en Cassiopeia u objetos de misión de support en ARAM).
        """
        dd = get_ddragon()
        me = me or {}
        mode = str(game_mode or me.get("game_mode") or "").upper()
        if not dd.item_available(item_id, mode):
            return False
        # Cassiopeia no puede comprar botas en LoL
        if dd.item_is_boots(item_id) and _norm(me.get("champion")) == "cassiopeia":
            return False
        # En ARAM/Arena no existen los objetos de misión de support ni de jungla
        if mode in NON_SR_MODES and GamePlanService._is_sr_role_locked_item(item_id, dd):
            return False
        role = str(me.get("role") or "").lower()
        if dd.item_from_quest(item_id):   # objeto de support (las mejoras de World Atlas)
            return not role or role in SUPPORT_ROLES
        if pool and item_id in pool:
            return True
        tags = set(dd.item_tags(item_id))
        kind = me.get("damage")
        if not tags or kind not in ("ad", "ap", "tank"):
            return True
        if dd.item_is_boots(item_id):
            if kind == "ad":
                return "MagicPenetration" not in tags
            return "AttackSpeed" not in tags
        physical = tags & {"Damage", "ArmorPenetration", "LifeSteal"}
        ad_stats = physical | (tags & {"CriticalStrike", "AttackSpeed", "OnHit"})
        defense = tags & {"Health", "Armor", "SpellBlock"}
        if kind == "ad":
            return "SpellDamage" not in tags or bool(ad_stats)
        if "CriticalStrike" in tags:
            return False
        if kind == "ap":
            return not physical or "SpellDamage" in tags
        # Tanque: objetos con vida o resistencias, o de utilidad; nada de daño puro
        if physical and not defense:
            return False
        return "SpellDamage" not in tags or bool(defense) or "ManaRegen" in tags

    @classmethod
    def adapt_inventory(cls, order, candidates, items, me, user, mode):
        """Reconoce desvíos ya comprados sin tocar el plan, el inventario ni el set guardado."""
        dd = get_ddragon()
        owned = set(me["items"])
        completed = [{"id": i} for i in owned if dd.item_is_complete(i)]
        context = {"champion": me["champion"], "role": user.get("assigned_position") or "",
                   "damage": dd.damage_type(me.get("champion_id"))}
        swaps = {i.get("replaces"): i for i in items.get("situational") or []
                 if i.get("id") in owned and i.get("replaces")}
        changes, updated = [], []
        for iid in order:
            replacement = swaps.get(dd.item_name(iid))
            if replacement and iid not in owned and replacement["id"] not in order:
                changes.append({"old": iid, "new": replacement["id"], "name": replacement["name"]})
                updated.append(replacement["id"])
            elif iid not in owned and cls._conflicts({"id": iid}, completed, None):
                # Una evolución adquirida cuenta como completada en next_purchase.
                if any(iid in dd.item_recipe(i["id"]) or i["id"] in EVOLVED_EQUIV.get(iid, ()) for i in completed):
                    updated.append(iid)
                else:
                    changes.append({"old": iid, "name": dd.item_name(iid), "skip": True})
            else:
                updated.append(iid)
        pool = set(candidates) | set(updated)
        compatible = [i for i in dict.fromkeys([*candidates, *updated])
                      if i not in owned and dd.item_is_complete(i) and cls.item_fits(i, context, pool, mode)
                      and not cls._conflicts({"id": i}, completed, None)]
        return updated, compatible, changes

    @staticmethod
    def skill_letters(raw: Any) -> Optional[List[str]]:
        """Prioridad de habilidades como lista ("Q > E > W", "EWQ" -> [...]); None si no son Q, W y E una vez cada una."""
        letters = list(dict.fromkeys(c for c in str(raw or "").upper() if c in "QWE"))
        return letters if len(letters) == 3 else None

    @staticmethod
    def _resolve_item(name: Any, reason: str = "", game_mode: str = "") -> Optional[Dict[str, Any]]:
        """Objeto real del parche (ID, icono y precio de Data Dragon) a partir del nombre; None si no existe."""
        dd = get_ddragon()
        name = _strip_marks(name)
        item_id = dd.item_id_by_name(name, game_mode)
        if not item_id:
            if name:
                log.info("Objeto devuelto por la IA que no existe en el parche: %s", name)
            return None
        entry = {"id": item_id, "name": dd.item_name(item_id), "icon": dd.item_icon_url(item_id)}
        gold = dd.item_gold(item_id)
        if gold:
            entry["gold"] = gold
        if reason:
            entry["reason"] = reason
        return entry

    @staticmethod
    def _resolve_starting(names: Any, game_mode: str = "") -> Optional[List[Dict[str, Any]]]:
        """
        Objetos de inicio con su cantidad. None si no hay ninguno válido o no caben en el oro inicial
        (entonces se usa el inicio de Lolalytics). En ARAM se admite hasta 1400 de oro y se descartan
        objetos de support/jungla de la Grieta.
        """
        dd = get_ddragon()
        mode = str(game_mode or "").upper()
        non_sr = mode in NON_SR_MODES
        max_gold = ARAM_STARTING_GOLD if mode == "ARAM" else STARTING_GOLD
        counts: Dict[int, int] = {}
        for raw in names or []:
            text, count = str(raw or "").strip(), 1
            match = re.match(r"^(\d+)\s*[x×]\s*(.+)$", text) or re.match(r"^(.+?)\s*[x×]\s*(\d+)$", text)
            if match:   # "2x Health Potion" / "Health Potion x2"
                first, second = match.groups()
                text, count = (second, int(first)) if first.isdigit() else (first, int(second))
            item_id = dd.item_id_by_name(text, mode)
            if not item_id:
                continue
            if non_sr and GamePlanService._is_sr_role_locked_item(item_id, dd):
                continue
            if non_sr or dd.item_is_starter(item_id) is not False:   # en ARAM también valen componentes como Lost Chapter
                counts[item_id] = counts.get(item_id, 0) + max(1, min(count, 5))
        if not counts or sum(counts.values()) > MAX_STARTING_ITEMS:
            return None
        if sum((dd.item_gold(i) or 0) * n for i, n in counts.items()) > max_gold:
            return None
        return [{"id": i, "name": dd.item_name(i), "icon": dd.item_icon_url(i), "count": n,
                 **({"gold": dd.item_gold(i)} if dd.item_gold(i) else {})} for i, n in counts.items()]

    @classmethod
    def resolve_items(cls, raw: Optional[Dict[str, Any]], base: Optional[Dict[str, Any]] = None,
                      enemies: Optional[List[Dict[str, Any]]] = None,
                      me: Optional[Dict[str, Any]] = None, game_mode: str = "") -> Optional[Dict[str, Any]]:
        """
        Convierte la build que devolvió la IA en objetos reales del parche (ID, icono y precio de Data Dragon).
        Se descartan los nombres que no existen (nunca se muestra un objeto inventado), los objetos que no encajan
        con tu campeón (crítico en un tanque...), una segunda anticuración y un segundo objeto de support. Si el
        inicio o las habilidades no son válidos se usan los de Lolalytics (base), marcados con "from_base", y lo
        que falte de la build completa y de los situacionales se completa con los objetos habituales de Lolalytics.
        Devuelve inicio, core (en orden de compra), botas y "boots_after" (cuántos del core van antes),
        situacionales (con el objeto de la build al que reemplazan), otras opciones habituales y habilidades.
        """
        if not isinstance(raw, dict):
            return None
        dd = get_ddragon()
        pool = cls.pool_ids(base)
        fits = lambda item_id: dd.item_is_complete(item_id) and cls.item_fits(item_id, me, pool, game_mode=game_mode)
        rejected: List[str] = []
        new_format = "build_order" in raw

        if new_format:
            order = [e if isinstance(e, dict) else {"name": e} for e in raw.get("build_order") or []]
            legacy_boots = None
        else:   # respuestas de versiones anteriores: core sin orden ni motivos y las botas aparte
            order = [{"name": n} for n in raw.get("core") or []]
            legacy_boots = raw.get("boots") or {}

        boots, boots_after, core, seen = None, None, [], set()
        for entry in order:
            item = cls._resolve_item(entry.get("name"), entry.get("reason", ""), game_mode)
            if not item or item["id"] in seen:
                continue
            if not fits(item["id"]):
                rejected.append(item["name"])
            elif dd.item_is_boots(item["id"]):
                if boots is None:
                    boots, boots_after = item, len(core)
                    seen.add(item["id"])
            elif len(core) < MAX_CORE_ITEMS and not cls._conflicts(item, core, None):
                core.append(item)
                seen.add(item["id"])
        if legacy_boots and boots is None:
            boots = cls._resolve_item(legacy_boots.get("name"), legacy_boots.get("reason", ""), game_mode)
            if boots and (not fits(boots["id"]) or not dd.item_is_boots(boots["id"])):
                boots = None
            if boots:
                seen.add(boots["id"])
        if boots is None and new_format:
            # Sin botas válidas en la respuesta: las de Lolalytics, en el lugar en que se suelen comprar
            bought = 0
            for name in (base or {}).get("core") or []:
                item = cls._resolve_item(name, game_mode=game_mode)
                if item and dd.item_is_boots(item["id"]) and fits(item["id"]):
                    boots, boots_after = {**item, "from_base": True}, min(bought, len(core))
                    seen.add(item["id"])
                    break
                bought += 1 if item else 0

        rule = cls._resist_rule(enemies)
        if rule and boots:
            fixed = cls._fix_boots(boots, rule, game_mode)
            if fixed is not boots:
                seen.discard(boots["id"])
                seen.add(fixed["id"])
                boots = fixed
        if new_format:
            # Build completa: 6 huecos, uno de ellos las botas
            slots = FULL_BUILD_SLOTS - (1 if boots else 0)
            if (me or {}).get("role") in SUPPORT_ROLES and game_mode not in NON_SR_MODES:
                if not any(dd.item_from_quest(i["id"]) for i in core):
                    for name in (base or {}).get("core") or []:
                        upgrade = cls._resolve_item(name, game_mode=game_mode)
                        if upgrade and dd.item_from_quest(upgrade["id"]) and fits(upgrade["id"]):
                            core.insert(0, {**upgrade, "from_base": True})
                            seen.add(upgrade["id"])
                            if boots_after is not None:
                                boots_after += 1
                            break
            # Si la IA mandó seis objetos más botas, conservar la mejora aun si venía última.
            quest = next((i for i in core[slots:] if dd.item_from_quest(i["id"])), None)
            if quest:
                core.remove(quest)
                core.insert(slots - 1, quest)
            for item in core[slots:]:
                seen.discard(item["id"])
            del core[slots:]
            if boots_after is not None:
                boots_after = min(boots_after, len(core))
            # Lo que falte, con los más comprados de Lolalytics, sin quitarle a la IA sus situacionales
            wanted = {i for i in (dd.item_id_by_name(_strip_marks(e.get("name") if isinstance(e, dict) else e), game_mode)
                                  for e in raw.get("situational") or []) if i}
            cls._fill_from_pool(core, slots, seen | wanted, base, me, fits, rule, core, "build")
            seen.update(i["id"] for i in core)

        situational = cls._resolve_situational(raw.get("situational"), core, boots, seen, fits, rejected, game_mode)
        if new_format:
            cls._fill_from_pool(situational, MIN_SITUATIONAL_ITEMS, seen, base, me, fits, rule,
                                [*core, *situational], "alternative")
        if not (boots or core or situational):
            return None

        def start(names):
            return starting_for_role(cls._resolve_starting(names, game_mode), dd, me, game_mode)

        starting = start(raw.get("starting"))
        starting_from_base = False
        if starting is None and "build_order" in raw:
            starting = start((base or {}).get("starting"))
            starting_from_base = starting is not None
            if not starting and (me or {}).get("role") in SUPPORT_ROLES and game_mode not in NON_SR_MODES:
                starting = start(["World Atlas", "Health Potion", "Health Potion"]) or start(["World Atlas"])
                for item in starting or []:
                    item["corrected"] = True

        skills = None
        raw_skills = raw.get("skills") if isinstance(raw.get("skills"), dict) else {}
        letters = cls.skill_letters(raw_skills.get("order"))
        if letters:
            skills = {"order": " > ".join(letters), "reason": str(raw_skills.get("reason") or "").strip()}
        elif "build_order" in raw and (base or {}).get("skills"):
            skills = {"order": " > ".join(base["skills"]), "reason": "", "from_base": True}

        items = {"starting_gold": ARAM_STARTING_GOLD if game_mode == "ARAM" else STARTING_GOLD,
                 "starting": starting, "starting_from_base": starting_from_base, "core": core, "boots": boots,
                 "boots_after": boots_after, "situational": situational, "skills": skills,
                 "options": cls._other_options(base, seen, fits, rule, [*core, *situational]) if new_format else []}
        if new_format:
            cls._mark_changes(items, base)
        if rule:
            cls._check_resists(items, rule)
        cls._check_antiheal(items)
        if rejected:
            log.info("Objetos de la IA descartados por no encajar con %s: %s",
                     (me or {}).get("champion") or "el campeón", ", ".join(rejected))
        return enrich_build(cls.display_items(items, game_mode), dd, enemies or [])

    @staticmethod
    def display_items(items, game_mode=""):
        """Completa las etiquetas en memoria, incluso para builds guardadas antes de 2.1."""
        dd = get_ddragon()

        def annotate(item):
            item = dict(item)
            if dd.item_from_quest(item.get("id")):
                item["quest"] = True
            if (item.get("change") or {}).get("of") and not item.get("usual_id"):
                item["usual_id"] = dd.item_id_by_name(item["change"]["of"], game_mode)
            return item

        return {**items, "core": [annotate(i) for i in items.get("core") or []],
                "situational": [annotate(i) for i in items.get("situational") or []],
                "boots": annotate(items["boots"]) if items.get("boots") else None}

    @staticmethod
    def _item_entry(item_id: int, reason: str = "") -> Dict[str, Any]:
        """Objeto para la tarjeta: ID, nombre, icono, precio y motivo."""
        dd = get_ddragon()
        entry = {"id": item_id, "name": dd.item_name(item_id), "icon": dd.item_icon_url(item_id)}
        gold = dd.item_gold(item_id)
        if gold:
            entry["gold"] = gold
        if reason:
            entry["reason"] = reason
        return entry

    @staticmethod
    def _conflicts(item: Dict[str, Any], taken: List[Dict[str, Any]], replaced: Optional[Dict[str, Any]],
                   checks: Optional[tuple] = None, check_exclusives: bool = True) -> bool:
        """
        Si el objeto choca con los que ya están: la anticuración no se acumula, solo se lleva un objeto de
        support y los grupos exclusivos del juego (dos Penetraciones, dos Lifeline, dos Hydras, dos Lágrimas,
        dos Immolate) no se pueden comprar juntos. Solo vale si reemplaza justo al objeto con el que chocaría.
        """
        dd = get_ddragon()
        for check in checks or (dd.item_antiheal, dd.item_from_quest):
            if check(item["id"]):
                clash = [i for i in taken if check(i["id"])]
                if clash and not (replaced and len(clash) == 1 and clash[0]["id"] == replaced["id"]):
                    return True
        if check_exclusives:
            groups = _exclusive_groups(item["id"])
            for group in groups:
                clash = [i for i in taken if group in _exclusive_groups(i["id"])]
                if clash and not (replaced and len(clash) == 1 and clash[0]["id"] == replaced["id"]):
                    return True
        return False

    @classmethod
    def _resolve_situational(cls, raw: Any, core: List[Dict[str, Any]], boots: Optional[Dict[str, Any]],
                             seen: set, fits: Callable[[int], bool], rejected: List[str], game_mode: str = "") -> List[Dict[str, Any]]:
        """Situacionales de la IA, con "replaces" (el objeto de la build al que reemplazan) si es válido."""
        dd = get_ddragon()
        build = [*core, *([boots] if boots else [])]
        by_name = {_norm(i["name"]): i for i in build}
        out: List[Dict[str, Any]] = []
        for entry in raw if isinstance(raw, list) else []:
            entry = entry if isinstance(entry, dict) else {"name": entry}
            item = cls._resolve_item(entry.get("name"), entry.get("reason", ""), game_mode)
            if not item or item["id"] in seen or len(out) >= MAX_SITUATIONAL_ITEMS:
                continue
            if not fits(item["id"]):
                rejected.append(item["name"])
                continue
            # Unas botas solo pueden cambiar a las botas de la build
            replaced = boots if dd.item_is_boots(item["id"]) else by_name.get(_norm(_strip_marks(entry.get("replaces"))))
            if replaced and dd.item_is_boots(replaced["id"]) != dd.item_is_boots(item["id"]):
                replaced = None
            if replaced and dd.item_from_quest(replaced["id"]) != dd.item_from_quest(item["id"]):
                replaced = None  # La misión ocupa su hueco aunque el rival cambie de build.
            # Comprobar conflictos contra la build (dos situacionales son alternativas excluyentes entre sí)
            if cls._conflicts(item, build, replaced):
                log.info("Situacional de la IA descartado (conflicto de pasiva exclusiva/support/anticuración): %s", item["name"])
                continue
            if replaced:
                item["replaces"] = replaced["name"]
            seen.add(item["id"])
            out.append(item)
        return out

    @classmethod
    def _pool_option_ok(cls, entry: Dict[str, Any], seen: set, fits: Callable[[int], bool],
                        rule: Optional[Dict[str, Any]], taken: List[Dict[str, Any]]) -> bool:
        """Si un objeto habitual de Lolalytics se puede sumar: popular, sin repetir, sin chocar y que sirva."""
        dd = get_ddragon()
        item_id = entry.get("id")
        if entry.get("pick", 0) < POOL_MIN_PICK or item_id in seen or not fits(item_id):
            return False
        if cls._conflicts({"id": item_id}, taken, None):
            return False
        return not (rule and dd.item_resists(item_id) == {rule["useless"]})

    @classmethod
    def _fill_from_pool(cls, target: List[Dict[str, Any]], size: int, seen: set, base: Optional[Dict[str, Any]],
                        me: Optional[Dict[str, Any]], fits: Callable[[int], bool], rule: Optional[Dict[str, Any]],
                        taken: List[Dict[str, Any]], kind: str) -> None:
        """Completa la build o los situacionales hasta «size» con los objetos más comprados de Lolalytics."""
        champion = (me or {}).get("champion") or "tu campeón"
        pct = lambda value: f"{value:g}".replace(".", ",")
        for entry in (base or {}).get("pool") or []:
            if len(target) >= size:
                return
            if not cls._pool_option_ok(entry, seen, fits, rule, taken):
                continue
            usage = f"lo compra el {pct(entry['pick'])}% de los {champion} de tu rol ({pct(entry['wr'])}% de victorias)"
            reason = (f"Habitual en Lolalytics: {usage}." if kind == "build"
                      else f"Alternativa habitual en Lolalytics: {usage}.")
            item = {**cls._item_entry(entry["id"], reason), "from_base": True}
            target.append(item)
            if taken is not target:
                taken.append(item)
            seen.add(entry["id"])

    @classmethod
    def _other_options(cls, base: Optional[Dict[str, Any]], seen: set, fits: Callable[[int], bool],
                       rule: Optional[Dict[str, Any]], taken: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Otros objetos que construye tu campeón según Lolalytics y que no están en la build ni en los situacionales."""
        options = []
        for entry in (base or {}).get("pool") or []:
            if len(options) >= MAX_OTHER_OPTIONS:
                break
            if cls._pool_option_ok(entry, seen, fits, rule, taken):
                options.append({**cls._item_entry(entry["id"]), "pick": entry["pick"], "wr": entry["wr"]})
        return options

    @staticmethod
    def _check_antiheal(items: Dict[str, Any]) -> None:
        """La anticuración no se acumula: avisa en el segundo objeto de la build que la da."""
        dd = get_ddragon()
        first = None
        for item in items.get("core") or []:
            if dd.item_antiheal(item["id"]):
                if first is None:
                    first = item
                elif "warning" not in item:
                    item["warning"] = f"La anticuración no se acumula: ya la da {first['name']}"

    # Botas con una sola resistencia: las que sirven contra cada tipo de daño
    RESIST_BOOTS = {"ad": "Plated Steelcaps", "ap": "Mercury's Treads"}

    @staticmethod
    def _resist_rule(enemies: Optional[List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
        """
        Con un rival casi todo de un tipo de daño (3 o más de un tipo y como mucho 1 del otro), qué resistencia casi
        no sirve ("useless") y cuál sí ("useful"); None si el daño rival es mixto o no se conoce.
        """
        if not enemies:
            return None
        split = damage_split(enemies)
        ad, ap = split["ad"], split["ap"]
        if len(ad) >= 3 and len(ap) <= 1:
            return {"useless": "mr", "useful": "ad", "threat": "resistencia mágica", "few": ap, "many": ad}
        if len(ap) >= 3 and len(ad) <= 1:
            return {"useless": "armor", "useful": "ap", "threat": "armadura", "few": ad, "many": ap}
        return None

    @classmethod
    def _fix_boots(cls, boots: Dict[str, Any], rule: Dict[str, Any], game_mode: str = "") -> Dict[str, Any]:
        """
        Control que no depende de la IA: contra un rival casi todo de un tipo de daño, unas botas que solo dan la
        resistencia equivocada se cambian por las que protegen de ese daño (marcadas como corregidas).
        """
        dd = get_ddragon()
        if dd.item_resists(boots["id"]) != {rule["useless"]}:
            return boots
        many = rule["many"]
        better = cls._resolve_item(cls.RESIST_BOOTS[rule["useful"]],
                                   f"El rival tiene {len(many)} {rule['useful'].upper()} ({', '.join(many)}): "
                                   "estas botas protegen contra la mayoría de su daño.", game_mode)
        if not better or better["id"] == boots["id"]:
            return boots
        return {**better, "change": {"kind": "fixed", "of": boots["name"]}}

    @staticmethod
    def _check_resists(items: Dict[str, Any], rule: Dict[str, Any]) -> None:
        """
        Avisa en los objetos que solo dan la resistencia que casi no sirve contra este rival. No se cambian: a
        veces el campeón escala con ella (como Galio con la resistencia mágica).
        """
        dd = get_ddragon()
        few = rule["few"]
        few_text = f"solo {len(few)} ({', '.join(few)})" if few else "ninguno"
        kind = "AP" if rule["useless"] == "mr" else "AD"
        for item in [*(items.get("core") or []), *(items.get("situational") or [])]:
            if dd.item_resists(item["id"]) == {rule["useless"]}:
                item["warning"] = f"Da {rule['threat']} y de los rivales {kind} hay {few_text}"

    @classmethod
    def _mark_changes(cls, items: Dict[str, Any], base: Optional[Dict[str, Any]]) -> None:
        """
        Qué cambió la IA frente a la build habitual de Lolalytics, para mostrarlo en la tarjeta:
        "change" en cada objeto ({"kind": "instead", "of": ...}, "earlier", "later" o "new") y el inicio y las
        habilidades habituales ("starting_usual", skills["usual"]) cuando son distintos.
        """
        if not base:
            return
        dd = get_ddragon()
        base_order = [i for i in (dd.item_id_by_name(n, "ARAM" if base.get("aram") else "") for n in base.get("core") or []) if i]
        base_main = [i for i in base_order if not dd.item_is_boots(i)]
        base_boots = next((i for i in base_order if dd.item_is_boots(i)), None)
        # Los que también construye a menudo (situacionales de Lolalytics y su lista de objetos) no son «nuevos»
        base_later = cls.pool_ids(base, POOL_MIN_PICK)
        ai_main = [item["id"] for item in items["core"]]
        dropped = [i for i in base_main if i not in ai_main]

        for position, item in enumerate(items["core"]):
            if item.get("from_base"):
                continue   # puesto por la app para completar la build: ya lleva su etiqueta de Lolalytics
            if item["id"] in base_main:
                usual = base_main.index(item["id"])
                if usual != position:
                    item["change"] = {"kind": "earlier" if position < usual else "later"}
            elif any(dd.item_from_quest(i) == dd.item_from_quest(item["id"]) for i in dropped):
                replacement = next(i for i in dropped if dd.item_from_quest(i) == dd.item_from_quest(item["id"]))
                dropped.remove(replacement)
                item["change"] = {"kind": "instead", "of": dd.item_name(replacement)}
            elif item["id"] not in base_later:
                item["change"] = {"kind": "new"}   # ni en el core ni entre los siguientes objetos habituales

        boots = items.get("boots")
        if boots and base_boots and not boots.get("from_base") and "change" not in boots:
            if boots["id"] != base_boots:
                boots["change"] = {"kind": "instead", "of": dd.item_name(base_boots)}
            elif items.get("boots_after") is not None:
                usual_after = sum(1 for i in base_order[:base_order.index(base_boots)] if not dd.item_is_boots(i))
                if items["boots_after"] != usual_after:
                    boots["change"] = {"kind": "earlier" if items["boots_after"] < usual_after else "later"}

        usual_start = cls._resolve_starting(base.get("starting"), "ARAM" if base.get("aram") else "")
        if items.get("starting") and usual_start and not items.get("starting_from_base"):
            key = lambda entries: sorted((e["id"], e["count"]) for e in entries)
            if key(items["starting"]) != key(usual_start):
                items["starting_usual"] = " + ".join(f"{e['count']}× {e['name']}" if e["count"] > 1 else e["name"]
                                                     for e in usual_start)

        skills = items.get("skills")
        if skills and not skills.get("from_base") and base.get("skills"):
            usual = " > ".join(base["skills"])
            if usual != skills["order"]:
                skills["usual"] = usual

    @staticmethod
    def _kits(champions: List[Any], wait: float) -> Dict[str, Dict[str, Any]]:
        """
        Habilidades de los campeones para el prompt. Las que no estaban guardadas se descargan esperando como
        mucho «wait» segundos: lo que no llegue se sigue descargando en segundo plano y queda para la consulta
        siguiente. Sin habilidades la consulta sigue igual.
        """
        champions = [c for c in champions if _champion_ready(c)]
        try:
            dd = get_ddragon()
            worker = threading.Thread(target=dd.champion_kits, args=(champions,), daemon=True, name="kits")
            worker.start()
            worker.join(wait)
            return dd.champion_kits(champions, fetch=False)
        except Exception as e:
            log.warning("No se pudieron cargar las habilidades de los campeones: %s", e)
            return {}

    def _request_plan(self, provider: str, ctx: Dict[str, Any]) -> Dict[str, Any]:
        dd = get_ddragon()
        players = [ctx["me"], *ctx["allies"], *ctx["enemies"]]
        game_mode = ctx.get("game_mode") or ""
        non_sr = game_mode in NON_SR_MODES
        base = self._base_build(ctx)
        pool = self.pool_ids(base)
        ctx = {**ctx, "base_build": base,
               # Solo los objetos que encajan con tu campeón (y el mapa: nada de support/jungla en ARAM), con sus marcas
               "item_catalog": [i["name"] + item_marks(i["id"]) for i in dd.completed_items(game_mode)
                                if self.item_fits(i["id"], ctx["me"], pool, game_mode=game_mode)],
               "starter_catalog": [i for i in dd.starter_items(game_mode)
                                   if starter_allowed(dd, i["id"], ctx["me"]["role"], game_mode)],
               "kits": self._kits([p["champion"] for p in players], KIT_WAIT_SECONDS["plan"])}
        label = f"estrategia ({ctx['me']['champion']}, {ctx['phase']})"
        started = time.time()
        system = SYSTEM_PROMPT.replace("500 de oro", "1400 de oro") if game_mode == "ARAM" else SYSTEM_PROMPT
        rift = game_mode in ("CLASSIC", "")
        ctx["matchups"] = tactics.lane_pairs(ctx, ctx.get("draft_data"))
        if rift:
            system += LANE_INSTRUCTIONS
        schema = PLAN_SCHEMA if rift else PLAN_NO_LANES_SCHEMA
        text, model = self._call_ai(provider, "plan", system, self.format_prompt(ctx), schema, label)
        data = json.loads(text)
        summary = self.clean_summary(data.get("summary"))
        timeline = self.clean_timeline(data.get("timeline"))
        focus = tactics.priorities(ctx, data.get("priority") if isinstance(data.get("priority"), dict) else {})
        combo = tactics.combo(ctx)
        power = self.clean_power(data.get("power"))
        plan = [item for item in data.get("plan", []) if item.get("kind") in PLAN_KINDS and item.get("text")]
        if not plan and timeline and summary:
            jungle = ctx["me"]["role"] == "jungle"
            titles = {"0-3": ("route", "RUTA") if jungle else ("lane", "INICIO"),
                      "3-14": ("rival", "DUELO"), "14-25": ("objectives", "OBJETIVOS"),
                      "25+": ("teamfight", "PELEAS")}
            for step in timeline:
                kind, title = titles[step["phase"]]
                plan.append({"kind": kind, "title": title, "text": step["text"]})
            if summary["avoid"]:
                plan.append({"kind": "alert", "title": "PELIGRO", "text": summary["avoid"]})
        if not plan:
            raise ValueError("plan vacío")
        elapsed = round(time.time() - started, 1)
        log.info("Estrategia de la IA en %ss con %s", elapsed, model)
        result = tactics.review_plan({
            "headline": data.get("headline") or (summary or {}).get("goal", ""),
            "plan": plan, "summary": summary, "timeline": timeline, "matchups": ctx["matchups"], "power": power,
            "items": self.resolve_items(data.get("items"), base, ctx["enemies"], ctx["me"], game_mode=game_mode)
        }, ctx)
        self._record("plan", provider, model, champion=ctx["me"]["champion"], role=ctx["me"]["role"],
                     phase=ctx["phase"], headline=result["headline"], elapsed=elapsed)
        return {**result, "status": "ok", "model": model,
                "priorities": focus, "combo": combo, "memory": ctx.get("memory"),
                "provider": PROVIDER_NAMES[provider], "phase": ctx["phase"], "elapsed": elapsed,
                "generated_at": time.time()}

    # Las partes de la vista nueva son opcionales: si faltan o vienen mal, la interfaz usa la vista clásica

    @staticmethod
    def clean_summary(raw: Any) -> Optional[Dict[str, str]]:
        if not isinstance(raw, dict):
            return None
        out = {k: str(raw.get(k) or "").strip() for k in ("do", "avoid", "goal")}
        return out if any(out.values()) else None

    @staticmethod
    def clean_timeline(raw: Any) -> Optional[List[Dict[str, Any]]]:
        by_phase = {}
        for entry in raw if isinstance(raw, list) else []:
            if not isinstance(entry, dict):
                continue
            phase, text = entry.get("phase"), str(entry.get("text") or "").strip()
            team = str(entry.get("team") or "").strip()
            if phase in TIMELINE_PHASES and (text or team) and phase not in by_phase:
                edges = ("ally", "enemy", "even")
                edge = entry.get("edge") if entry.get("edge") in edges else "even"
                step = {"phase": phase, "edge": edge, "text": text or team}
                if team and text and team != text:
                    step["team"] = team
                if isinstance(entry.get("lanes"), dict):
                    clean = {}
                    for role in LANES:
                        row = entry["lanes"].get(role)
                        if not isinstance(row, dict) or row.get("edge") not in edges:
                            continue
                        note = row.get("text")
                        if isinstance(note, str) and note.strip():
                            clean[role] = {"edge": row["edge"], "text": note.strip()}
                    step["lanes"] = clean
                by_phase[phase] = step
        return [by_phase[p] for p in TIMELINE_PHASES if p in by_phase] or None

    @staticmethod
    def clean_power(raw: Any) -> Optional[Dict[str, Dict[str, int]]]:
        if not isinstance(raw, dict):
            return None
        out = {}
        for team in ("ally", "enemy"):
            values = raw.get(team) if isinstance(raw.get(team), dict) else {}
            try:
                out[team] = {k: max(1, min(5, int(values[k]))) for k in ("early", "mid", "late")}
            except (KeyError, TypeError, ValueError):
                return None
        return out

    @staticmethod
    def effort_for(task: str, provider: str) -> str:
        """
        Cuánto razona la IA en esta consulta: el nivel de la tarea (TASK_EFFORT), salvo que config.json fije
        uno para todas («claude_effort» con Claude, «gemini_thinking» con Gemini).
        """
        fixed = get_setting("claude_effort" if provider == "claude" else "gemini_thinking")
        if fixed:
            return str(fixed).strip().lower()
        if provider == "gemini" and task == "plan":
            return "medium"
        return TASK_EFFORT.get(task, "low")

    @staticmethod
    def _track_usage(provider, model, usage, task):
        try:
            usage_event(provider, model, usage, task)
        except Exception:
            log.warning("No se pudo registrar el consumo de IA", exc_info=True)

    def coach(self, report):
        provider = self.provider()
        if not provider:
            return {"error": "Configurá un proveedor de IA en Ajustes."}
        fields = ["pattern", "practice", "goal"]
        schema = {"type": "object", "properties": {k: {"type": "string"} for k in fields},
                  "additionalProperties": False, "required": fields}
        stats = {k: report[k] for k in ("days", "current", "previous", "roles", "hours", "champions")}
        if not stats["days"]:
            stats["period"] = "Últimas partidas disponibles, sin período anterior"
            del stats["days"]
        prompt = ("Analizá mi progreso en League of Legends en español. Cada campo debe ser una frase breve. "
                  "En pattern identificá una tendencia con su muestra, en practice un ejercicio por rol y en goal "
                  "una meta medible para las próximas cinco partidas. No inventes datos, no atribuyas causalidad. "
                  "wr es porcentaje de victorias, cs son súbditos por minuto y kp es participación porcentual.")
        raw, model = self._call_ai(provider, "coach", prompt, json.dumps(stats), schema, "entrenamiento")
        result = json.loads(raw)
        return {"model": model, **{field: str(result[field])[:550] for field in fields}}

    def _call_ai(self, provider: str, task: str, system: str, prompt: str, schema: Dict[str, Any], label: str):
        """Consulta al proveedor elegido. Devuelve (texto JSON, modelo que respondió)."""
        if provider == "gemini":
            return self._call_gemini(system, prompt, schema, label, task)
        return self._call_claude(system, prompt, schema, label, task)

    @staticmethod
    def claude_thinking(task: str, model: str, effort: str) -> Optional[Dict[str, str]]:
        """
        El «thinking» que apaga el razonamiento en esta consulta (TASK_THINKING_OFF), o None para dejar el
        adaptativo, que los modelos actuales traen activado y regula «effort».
        """
        if task not in TASK_THINKING_OFF or effort not in THINKING_OFF_EFFORTS:
            return None
        if task != "picks" and effort != "low":
            return None
        return CLAUDE_THINKING_OFF.get(model)

    def _call_claude(self, system: str, prompt: str, schema: Dict[str, Any], label: str, task: str = "plan"):
        model = self.model_for("claude")
        effort = self.effort_for(task, "claude")
        thinking = self.claude_thinking(task, model, effort)
        log.info("Pidiendo %s a %s (esfuerzo %s%s)", label, model, effort, ", sin razonamiento" if thinking else "")
        request: Dict[str, Any] = {
            "model": model,
            # Margen para el JSON. El razonamiento adaptativo comparte el presupuesto de salida.
            "max_tokens": ({"picks": 1536, "draft": 2048, "plan": 4096}.get(task, 16000)
                           if thinking == {"type": "disabled"} else 16000),
            # Los planes suelen estar separados por una partida entera. Evitar escrituras de 5 min.
            "system": [{"type": "text", "text": system,
                        **({"cache_control": {"type": "ephemeral"}} if task == "picks" else {})}],
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        }
        if thinking:
            request["thinking"] = thinking
        if model in CLAUDE_FALLBACK_MODELS:
            # Si el modelo rechaza la petición, la API la reintenta con otro modelo dentro de la misma llamada.
            # Haiku no tiene modelo de respaldo: a él no se le pide.
            request.update(betas=[CLAUDE_FALLBACK_BETA], fallbacks="default")
        client = self._get_client("claude")

        def send() -> Any:
            try:
                reply = client.beta.messages.create(**request)
            except anthropic.BadRequestError as e:
                # Si el modelo deja de admitir que se apague el razonamiento, se pide con el suyo por defecto
                if "thinking" not in request or "thinking" not in str(e.message).lower():
                    raise
                log.warning("%s no admite %s (%s): se pide con su razonamiento", model, request["thinking"], e.message)
                retry = {k: v for k, v in request.items() if k != "thinking"}
                reply = client.beta.messages.create(**{**retry, "max_tokens": 16000})
            self._track_usage("claude", getattr(reply, "model", model), getattr(reply, "usage", None), task)
            return reply

        try:
            response = send()  # Una respuesta lenta no justifica otra consulta facturable.
        except anthropic.AuthenticationError:
            raise PlanError("La API key de Anthropic no es válida.")
        except anthropic.PermissionDeniedError:
            raise PlanError("La API key de Anthropic no tiene permiso para usar este modelo.")
        except anthropic.RateLimitError:
            raise PlanError("Límite de uso de la API de Anthropic alcanzado. Prueba en un momento.")
        except anthropic.APIStatusError as e:
            log.error("Error de la API de Anthropic (%s): %s", e.status_code, e.message)
            raise PlanError(f"La API de Anthropic devolvió un error ({e.status_code}).")
        except anthropic.APIConnectionError:
            raise PlanError("No se pudo conectar con la API de Anthropic.")

        usage = getattr(response, "usage", None)
        if usage is not None:
            cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
            cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
            cache_info = f" (cache: {cache_read} leídos, {cache_write} escritos)" if (cache_read or cache_write) else ""
            # Los tokens de salida incluyen el razonamiento: dicen si una respuesta lenta fue por pensar de más
            log.info("Respuesta de %s: %s tokens de entrada%s y %s de salida", label,
                     getattr(usage, "input_tokens", "?"), cache_info, getattr(usage, "output_tokens", "?"))
        if response.stop_reason == "refusal":
            raise PlanError("Claude no pudo generar la estrategia para esta partida.")
        if response.stop_reason == "max_tokens":
            raise PlanError("La estrategia quedó incompleta. Vuelve a intentarlo.")
        return next(b.text for b in response.content if b.type == "text"), response.model

    def gemini_models(self) -> List[str]:
        """El modelo elegido y uno de respaldo (el otro de los dos gratuitos) por si está saturado o sin cuota."""
        primary = self.model_for("gemini")
        backup = next(m for m in (GEMINI_FALLBACK_MODEL, DEFAULT_GEMINI_MODEL) if m != primary)
        return [primary, backup]

    @staticmethod
    def gemini_thinking(model: str, level: str) -> str:
        """
        Nivel de razonamiento que admite el modelo: Flash-Lite acepta de «minimal» a «high»; 3.8 Flash empieza
        en «low». Los niveles de Claude por encima de «high» se quedan en «high».
        """
        level = (level or "low").lower()
        if level in ("xhigh", "max"):
            level = "high"
        if level == "minimal" and "flash-lite" not in model:
            level = "low"
        return level if level in ("minimal", "low", "medium", "high") else "low"

    def _gemini_generate(self, model: str, system: str, prompt: str, schema: Dict[str, Any], thinking: str):
        def config(level: Optional[str]) -> Any:
            return genai_types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                response_json_schema=schema,
                max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
                **({"thinking_config": genai_types.ThinkingConfig(thinking_level=level)} if level else {}),
            )

        client = self._get_client("gemini")
        try:
            return client.models.generate_content(model=model, contents=prompt, config=config(thinking))
        except genai_errors.APIError as e:
            # Un modelo puesto a mano puede no admitir ese nivel: se pide con el razonamiento por defecto
            if not (e.code == 400 and "think" in str(e).lower()):
                raise
            log.warning("%s no admite el nivel de razonamiento %s (%s): se pide sin él", model, thinking, e)
            return client.models.generate_content(model=model, contents=prompt, config=config(None))

    def _call_gemini(self, system: str, prompt: str, schema: Dict[str, Any], label: str, task: str = "plan"):
        level = self.effort_for(task, "gemini")
        models = self.gemini_models()
        started = time.time()
        no_quota: set = set()
        for attempt in (1, 2):
            overloaded = False
            for model in [m for m in models if m not in no_quota]:
                thinking = self.gemini_thinking(model, level)
                log.info("Pidiendo %s a %s (razonamiento %s)", label, model, thinking)
                try:
                    response = self._gemini_generate(model, system, prompt, schema, thinking)
                except genai_errors.APIError as e:
                    log.error("Error de la API de Gemini con %s (%s): %s", model, e.code, e)
                    if e.code in GEMINI_RETRY_CODES:
                        overloaded = True
                        continue  # saturado: probar el modelo siguiente
                    if e.code in (400, 401, 403) and "key" in str(e).lower():
                        raise PlanError("La API key de Gemini no es válida o no tiene permiso para usar la API.")
                    if e.code == 404:
                        raise PlanError(f"El modelo {model} no existe o no está disponible para tu API key.")
                    if e.code == 429:
                        no_quota.add(model)
                        continue  # sin cuota en este modelo: cada modelo tiene su propio límite
                    raise PlanError(f"La API de Gemini devolvió un error ({e.code}).")
                except Exception as e:  # timeout o error de red del cliente HTTP de google-genai
                    log.error("No se pudo contactar con la API de Gemini (%s): %s", model, e)
                    overloaded = True
                    continue

                self._track_usage("gemini", model, getattr(response, "usage_metadata", None), task)
                text = response.text
                if not text:
                    raise PlanError("Gemini no devolvió ninguna respuesta para esta partida.")
                return text, model

            if not overloaded:
                break
            # Las saturaciones suelen durar segundos: otra vuelta si todavía llega a tiempo
            elapsed = time.time() - started
            if attempt == 1 and elapsed + GEMINI_RETRY_WAIT_SECONDS <= TASK_RETRY_SECONDS.get(task, 0):
                log.info("Gemini saturado; nueva vuelta en %s s", GEMINI_RETRY_WAIT_SECONDS)
                time.sleep(GEMINI_RETRY_WAIT_SECONDS)
                continue
            raise PlanError("Gemini está saturado o no responde ahora mismo. Pulsa «Reintentar» en un momento.")

        if no_quota:
            raise PlanError("Límite de uso gratuito de Gemini alcanzado (por minuto o por día). Prueba más tarde.")
        raise PlanError("No se pudo contactar con la API de Gemini.")

    # ------------------------------------------------------------- picks

    def suggest_picks(self, advice: Dict[str, Any]) -> Dict[str, Any]:
        """
        La IA elige y explica los mejores picks a partir de las dos listas locales del asesor
        (pick_advisor). Prompt corto y el modelo más rápido primero: tiene que llegar antes de tu turno.
        """
        provider = self.provider()
        if not provider:
            return {"status": "not_configured", "message": "Configura la IA con el botón «🧠 IA»."}
        candidates = {c["champion"] for key in ("meta", "lane", "pool")
                      for c in (advice.get(key) or [])[:PICKS_PROMPT_LIST_SIZE]}
        candidates |= {a["champion"] for a in (advice.get("angles") or []) if a.get("champion")}
        if not candidates:
            return {"status": "error", "message": "No hay candidatos para analizar."}

        prompt = self.format_picks_prompt(advice)
        started = time.time()
        try:
            text, model = self._call_ai(provider, "picks", PICKS_SYSTEM_PROMPT, prompt, PICKS_SCHEMA, "picks")
            data = json.loads(text)
        except PlanError as e:
            return {"status": "error", "message": str(e)}
        except (ValueError, KeyError) as e:
            log.error("Respuesta de picks inválida: %s", e)
            return {"status": "error", "message": "La IA devolvió una respuesta que no se pudo leer."}

        def checked(text):
            return "" if tactics.wrong_team(text or "", advice.get("allies_picked") or [],
                                            advice.get("enemies") or []) else text

        data["summary"] = checked(data.get("summary", ""))

        def valid(entries: Any) -> List[Dict[str, str]]:
            # Solo campeones de las listas: la IA no puede recomendar algo baneado o que no tienes
            seen, out = set(), []
            for e in entries or []:
                name = (e or {}).get("champion")
                if name in candidates and name not in seen and len(out) < 3:
                    seen.add(name)
                    out.append({"champion": name, "reason": checked(e.get("reason", ""))})
            return out

        best = (data.get("best") or {})
        best = ({"champion": best["champion"], "reason": checked(best.get("reason", ""))}
                if best.get("champion") in candidates else None)   # nada fuera de las listas
        elapsed = round(time.time() - started, 1)
        log.info("Picks de la IA en %ss con %s", elapsed, model)
        self._record("picks", provider, model, role=advice.get("my_role"),
                     suggestion=best["champion"] if best else None,
                     lane_opponent=(advice.get("lane_opponent") or {}).get("champion"),
                     headline=data.get("summary", ""), elapsed=elapsed)
        return {"status": "ok", "best": best, "summary": data.get("summary", ""), "meta": valid(data.get("meta")),
                "pool": valid(data.get("pool")), "model": model, "provider": PROVIDER_NAMES[provider],
                "draft_key": advice.get("draft_key"), "elapsed": elapsed, "generated_at": time.time()}

    @staticmethod
    def format_picks_prompt(advice: Dict[str, Any]) -> str:
        def entries(items: List[Dict[str, Any]]) -> List[str]:
            out = []
            for c in (items or [])[:PICKS_PROMPT_LIST_SIZE]:
                wr = f"{c['winrate']}% WR en el rol" if c.get("winrate") is not None else "sin datos en el rol"
                line = f"- {c['champion']} ({wr}; {', '.join(c.get('reasons') or []) or 'sin notas'})"
                matchup = c.get("matchup") or {}
                if len(matchup.get("patches") or []) > 1:
                    per = ", ".join(f"{p['patch']}: {round(p['winrate'], 1)}% en {p['games']} partidas"
                                    for p in matchup["patches"])
                    line += f" [vs {matchup.get('opponent')} por parche: {per}]"
                out.append(line)
            return out or ["- (ninguno)"]

        needs = [label for key, label in (("ap", "daño AP"), ("ad", "daño AD"), ("tank", "frontline")) if (advice.get("needs") or {}).get(key)]
        opponent = (advice.get("lane_opponent") or {}).get("champion")
        if opponent:
            lane_line = f"Mi rival de línea (deducido por su campeón): {opponent}. Elijo sabiendo contra quién juego."
            lane_title = f"Counters de {opponent} en mi línea (los que mejor le ganan):"
        else:
            lane_line = "Mi rival de línea aún no eligió: elijo a ciegas y me pueden counterear."
            lane_title = "Picks más seguros a ciegas (los que menos se pueden counterear):"
        patches = advice.get("data_patches") or []
        data_lines = [f"Matchups combinando los parches {', '.join(patches)} (el actual es {patches[0]}; "
                      "con pocas partidas del actual pesan más los anteriores)."] if len(patches) > 1 else []
        angles = advice.get("angles") or []
        angle_lines = []
        if angles:
            angle_lines = ["", "Enfoques tácticos detectados (cada uno prioriza un criterio distinto sin mezclar probabilidades):"]
            for ang in angles:
                wr_txt = f" ({ang['winrate']}% WR)" if ang.get("winrate") is not None else ""
                angle_lines.append(f"- {ang.get('badge') or ang.get('kind')}: {ang.get('champion')}{wr_txt} — {ang.get('reason') or ''}")
        return "\n".join([
            f"Mi rol: {advice.get('role_name') or advice.get('my_role')}.",
            lane_line,
            *data_lines,
            f"Mi equipo ya eligió: {', '.join(advice.get('allies_picked') or []) or 'nadie'}.",
            f"El rival ya eligió: {', '.join(advice.get('enemies') or []) or 'nadie'}.",
            f"Baneados: {', '.join(advice.get('bans') or []) or 'ninguno'}.",
            f"A mi equipo le falta: {', '.join(needs) or 'nada en particular'}.",
            *angle_lines,
            "",
            "Mejores picks del meta para mi rol (candidatos, con datos de Lolalytics):",
            *entries(advice.get("meta")),
            "",
            lane_title,
            *entries(advice.get("lane")),
            "",
            "Mi pool (por maestría):",
            *entries(advice.get("pool")),
        ])

    # ------------------------------------------------------------- draft

    def analyze_draft(self, verdict: Dict[str, Any], base_runes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Explica el veredicto local del draft (draft_verdict.analyze_draft) y propone runas contra este rival:
        una consulta por draft cerrado. Es el último momento en que se pueden cambiar las runas.
        base_runes: página base de Lolalytics (base_rune_page).
        """
        provider = self.provider()
        if not provider:
            return {"status": "not_configured", "message": "Configura la IA con el botón «🧠 IA»."}
        started = time.time()
        # Las habilidades que se descarguen aquí quedan guardadas para la estrategia de la pantalla de carga
        kits = self._kits(self.draft_champions(verdict), KIT_WAIT_SECONDS["draft"])
        prompt = self.format_draft_prompt(verdict, base_runes, kits)
        try:
            text, model = self._call_ai(provider, "draft", DRAFT_SYSTEM_PROMPT, prompt, DRAFT_SCHEMA,
                                        "veredicto del draft")
            data = json.loads(text)
        except PlanError as e:
            return {"status": "error", "message": str(e)}
        except (ValueError, KeyError) as e:
            log.error("Respuesta del veredicto del draft inválida: %s", e)
            return {"status": "error", "message": "La IA devolvió una respuesta que no se pudo leer."}

        known = {l["lane_name"].lower(): l["lane_name"] for l in verdict.get("lanes") or []}
        lanes = {}
        for entry in data.get("lanes") or []:
            name = known.get(str((entry or {}).get("lane", "")).strip().lower())
            if name and entry.get("note") and name not in lanes:
                lanes[name] = entry["note"]
        elapsed = round(time.time() - started, 1)
        log.info("Veredicto del draft de la IA en %ss con %s", elapsed, model)
        mine = next((l for l in verdict.get("lanes") or [] if l.get("is_me")), {})
        data = tactics.safe_verdict({**data, "lanes": lanes}, verdict.get("lanes") or [])
        self._record("draft", provider, model, champion=mine.get("ally"), role=verdict.get("my_lane"),
                     verdict=verdict.get("label"), headline=str(data.get("headline") or ""), elapsed=elapsed)
        return {"status": "ok", **{k: str(data.get(k) or "") for k in
                                   ("headline", "win_condition", "power_curve", "synergies", "danger")},
                "lanes": data["lanes"], "filtered": data.get("filtered", False), "runes": self.resolve_runes(data.get("runes"), base_runes),
                "model": model, "provider": PROVIDER_NAMES[provider],
                "draft_key": verdict.get("draft_key"), "elapsed": elapsed, "generated_at": time.time()}

    @staticmethod
    def base_rune_page(runes: Optional[Dict[str, Any]], champion: str = "", role: str = "") -> Optional[Dict[str, Any]]:
        """Página de runas de Lolalytics (build["most_popular"]["runes"]) en nombres de Data Dragon."""
        payload = (runes or {}).get("lcu_payload") or {}
        perks = [int(x) for x in payload.get("selectedPerkIds") or [] if str(x).isdigit()]
        dd = get_ddragon()
        named = [dd.rune(p) for p in perks]
        primary = [r for r in named if r and r["style"] == payload.get("primaryStyleId")]
        secondary = [r for r in named if r and r["style"] == payload.get("subStyleId")]
        if len(primary) != 4 or len(secondary) != 2:
            return None
        return {"champion": champion, "role": role,
                "primary_style": dd.style_name(payload["primaryStyleId"]), "keystone": primary[0]["name"],
                "primary": [r["name"] for r in primary[1:]], "secondary_style": dd.style_name(payload["subStyleId"]),
                "secondary": [r["name"] for r in secondary], "shard_ids": perks[6:9]}

    @staticmethod
    def resolve_runes(raw: Any, base: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Valida la página que propone la IA contra Data Dragon (árboles, filas, piedra angular) y la convierte
        en una página inyectable. Los fragmentos se toman de la base de Lolalytics. Si algo no cuadra, None.
        """
        if not isinstance(raw, dict) or not base or len(base.get("shard_ids") or []) != 3:
            return None
        dd = get_ddragon()
        primary_style = dd.style_id_by_name(raw.get("primary_style"))
        secondary_style = dd.style_id_by_name(raw.get("secondary_style"))
        if not primary_style or not secondary_style or primary_style == secondary_style:
            return None

        def runes_of(names, style):
            out = []
            for name in names if isinstance(names, list) else []:
                rid = dd.rune_id_by_name(name)
                rune = dd.rune(rid) if rid else None
                if not rune or rune["style"] != style:
                    return None
                out.append((rid, rune))
            return out

        keystone = runes_of([raw.get("keystone")], primary_style)
        primary = runes_of(raw.get("primary"), primary_style)
        secondary = runes_of(raw.get("secondary"), secondary_style)
        if not keystone or keystone[0][1].get("slot") != 0 or not primary or not secondary:
            return None
        primary.sort(key=lambda r: r[1].get("slot", 9))
        if [r[1].get("slot") for r in primary] != [1, 2, 3]:
            return None
        secondary.sort(key=lambda r: r[1].get("slot", 9))
        slots = [r[1].get("slot") for r in secondary]
        if len(secondary) != 2 or len(set(slots)) != 2 or not all(slot in (1, 2, 3) for slot in slots):
            return None

        def entry(rid, rune):
            return {"id": rid, "name": rune["name"], "icon": dd.perk_icon_url(rid)}
        perks = [keystone[0][0]] + [rid for rid, _ in primary] + [rid for rid, _ in secondary] + list(base["shard_ids"])
        changed = ([keystone[0][1]["name"]] + [r["name"] for _, r in primary] + [r["name"] for _, r in secondary]
                   != [base["keystone"]] + list(base["primary"]) + list(base["secondary"]))
        name = f"IA: {base.get('champion') or 'vs rival'}"[:25]
        return {
            "primary_style": dd.style_name(primary_style), "secondary_style": dd.style_name(secondary_style),
            "keystone": entry(*keystone[0]),
            "primary": [entry(rid, r) for rid, r in primary],
            "secondary": [entry(rid, r) for rid, r in secondary],
            "shards": [{"id": sid, "name": dd.shard_name(sid) or str(sid), "icon": dd.perk_icon_url(sid)}
                       for sid in base["shard_ids"]],
            "reason": str(raw.get("reason") or ""),
            "changed": changed,
            "lcu_payload": {"name": name, "primaryStyleId": primary_style, "subStyleId": secondary_style,
                            "selectedPerkIds": perks},
        }

    @staticmethod
    def draft_champions(verdict: Dict[str, Any]) -> List[str]:
        """Campeones del draft, primero los de mi equipo (los de las líneas emparejadas del veredicto)."""
        lanes = verdict.get("lanes") or []
        return [l["ally"] for l in lanes if l.get("ally")] + [l["enemy"] for l in lanes if l.get("enemy")]

    @staticmethod
    def format_draft_prompt(verdict: Dict[str, Any], base_runes: Optional[Dict[str, Any]] = None,
                            kits: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
        def lane(l: Dict[str, Any]) -> str:
            wr = f"{l['winrate']}% para mi equipo en {l['games']} partidas" if l.get("winrate") is not None else "sin datos suficientes"
            note = " (posición rival deducida)" if l.get("enemy_inferred") else ""
            me = " <- MI LÍNEA" if l.get("is_me") else ""
            return f"- {l['lane_name']}: {l['ally']} vs {l['enemy']}{note}: {wr}, {l['label'].lower()}{me}"

        ults = [GamePlanService.kit_line(name, kit, ult_only=True) for name, kit in (kits or {}).items()]
        ults = [u for u in ults if u]
        return "\n".join([
            f"Veredicto estadístico: {verdict.get('label')} ({verdict.get('score'):+} puntos para mi equipo).",
            "",
            "ALIADOS: " + ", ".join(l["ally"] for l in verdict.get("lanes") or []),
            "ENEMIGOS: " + ", ".join(l["enemy"] for l in verdict.get("lanes") or []),
            "Matchups por línea (mi campeón vs el rival):",
            *[lane(l) for l in verdict.get("lanes") or []],
            "",
            f"Composición de mi equipo: {(verdict.get('allies_comp') or {}).get('summary', '-')}.",
            f"Composición rival: {(verdict.get('enemies_comp') or {}).get('summary', '-')}.",
            *[f"- {a['text']}" for a in verdict.get("alerts") or []],
            *(["", "Definitivas de cada campeón en el parche actual (Data Dragon, en inglés):", *ults] if ults else []),
            *GamePlanService._runes_prompt(base_runes),
        ])

    @staticmethod
    def _runes_prompt(base: Optional[Dict[str, Any]]) -> List[str]:
        if not base:
            return ["", "No hay página base de runas: devuelve igualmente una página válida para mi campeón."]
        catalog = get_ddragon().rune_catalog()
        lines = ["", f"Mi campeón: {base.get('champion')} ({base.get('role') or 'rol desconocido'}).",
                 f"Página base de Lolalytics: {base['primary_style']} — {base['keystone']}, {', '.join(base['primary'])}; "
                 f"secundaria {base['secondary_style']} — {', '.join(base['secondary'])}.",
                 "", "Catálogo de runas (árbol: fila 0 = piedras angulares | fila 1 | fila 2 | fila 3):"]
        for style, rows in catalog.items():
            lines.append(f"- {style}: " + " | ".join(", ".join(row) for row in rows))
        return lines
