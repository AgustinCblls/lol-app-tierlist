"""
Estrategia de partida generada por IA (Claude o Gemini) a partir del scouting
(campeones, roles, matchup y composición).

Se pide una sola vez por composición: en Selección de Campeones cuando ya fijaste campeón y hay
suficientes picks rivales, y otra vez en la Pantalla de Carga, cuando se conocen las 10 posiciones.
Cada llamada puede tener coste en la API del proveedor, así que los resultados se cachean por composición.

Proveedor: "ai_provider" en config.json ("claude" o "gemini"); si no se indica, se usa el que tenga
API key configurada (Claude primero).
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
from config import get_setting
from ddragon import STARTING_GOLD, get_ddragon

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
# Bajo esfuerzo: en champ select la respuesta tiene que llegar en pocos segundos
DEFAULT_EFFORT = "low"
# Flash Lite: en el nivel gratuito tiene mucha más cuota diaria (500 peticiones/día frente a 20 de
# 3.8 Flash) y responde rápido, que es lo que importa en el draft y en la pantalla de carga
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
# Si el principal está saturado (5xx), no responde o se quedó sin cuota (429), se prueba con este
GEMINI_FALLBACK_MODEL = "gemini-3.8-flash"
GEMINI_TIMEOUT_MS = 30_000
GEMINI_RETRY_CODES = (500, 503, 504)
# Tras un error, los refrescos automáticos no reintentan hasta pasado este tiempo
ERROR_RETRY_SECONDS = 60
PROVIDER_NAMES = {"claude": "Claude", "gemini": "Gemini"}
# En champ select se espera a ver al menos estos picks rivales antes de generar automáticamente

PLAN_KINDS = ["route", "lane", "rival", "win_condition", "teamfight", "objectives", "alert"]

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "plan": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": PLAN_KINDS},
                    "title": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["kind", "title", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["headline", "plan", "items", "summary", "timeline", "power"],
    "additionalProperties": False,
}

# Vista nueva: resumen de 3 líneas, línea de tiempo por fases y curva de fuerza de los dos equipos.
# Sale de la misma consulta que el plan clásico (la interfaz permite volver a la vista clásica).
TIMELINE_PHASES = ["0-3", "3-14", "14-25", "25+"]
_POWER = {"type": "object", "properties": {k: {"type": "integer"} for k in ("early", "mid", "late")},
          "required": ["early", "mid", "late"], "additionalProperties": False}
PLAN_SCHEMA["properties"]["summary"] = {
    "type": "object",
    "properties": {"do": {"type": "string"}, "avoid": {"type": "string"}, "goal": {"type": "string"}},
    "required": ["do", "avoid", "goal"],
    "additionalProperties": False,
}
PLAN_SCHEMA["properties"]["timeline"] = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "phase": {"type": "string", "enum": TIMELINE_PHASES},
            "edge": {"type": "string", "enum": ["ally", "enemy", "even"]},
            "text": {"type": "string"},
        },
        "required": ["phase", "edge", "text"],
        "additionalProperties": False,
    },
}
PLAN_SCHEMA["properties"]["power"] = {
    "type": "object",
    "properties": {"ally": _POWER, "enemy": _POWER},
    "required": ["ally", "enemy"],
    "additionalProperties": False,
}

_ITEM_WITH_REASON = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "reason": {"type": "string"}},
    "required": ["name", "reason"],
    "additionalProperties": False,
}
PLAN_SCHEMA["properties"]["items"] = {
    "type": "object",
    "properties": {
        "starting": {"type": "array", "items": {"type": "string"}},
        # Orden de compra: los objetos centrales y las botas, en el orden en que se compran
        "build_order": {"type": "array", "items": _ITEM_WITH_REASON},
        "situational": {"type": "array", "items": _ITEM_WITH_REASON},
        "skills": {"type": "object", "properties": {"order": {"type": "string"}, "reason": {"type": "string"}},
                   "required": ["order", "reason"], "additionalProperties": False},
    },
    "required": ["starting", "build_order", "situational", "skills"],
    "additionalProperties": False,
}
MAX_CORE_ITEMS = 3
MAX_SITUATIONAL_ITEMS = 4
MAX_STARTING_ITEMS = 5

SYSTEM_PROMPT = """Eres un coach de League of Legends de nivel alto. Recibes los datos de una partida que está por empezar \
(campeones, roles, rangos, matchup de línea según Lolalytics y composición de daño) y devuelves un plan de juego \
concreto para el jugador marcado como "TÚ", en español.

Cómo escribir el plan:
- Entre 4 y 6 puntos. Cada uno con un título corto en mayúsculas (por ejemplo "RUTA", "JUNGLA RIVAL", \
"FASE DE LÍNEA", "WIN CONDITION", "ALERTA") y un texto de 1 a 3 frases.
- Sé específico: nombra campeones, niveles, habilidades, objetivos y momentos de la partida. Nada de consejos genéricos \
que sirvan para cualquier partida.
- Si el jugador va de jungla, el primer punto es la ruta inicial (por dónde empezar, hacia dónde ir, a quién ganquear y \
cuándo) y otro punto trata el duelo con el jungla rival.
- Si va a una línea, cubre la fase de línea contra su rival directo (cuándo tradear, picos de poder, cuándo rotar) y \
cómo jugar alrededor de su jungla.
- Incluye siempre la condición de victoria del equipo y 1 o 2 alertas sobre las amenazas rivales más peligrosas.
- Basa el plan en los datos recibidos. Si las posiciones rivales no se conocen todavía, dedúcelas de los campeones y \
dilo en el texto cuando importe. Las posiciones marcadas como "posición deducida" no están confirmadas por el juego: no las des por seguras (por ejemplo, "si Fiora va top..."). No inventes estadísticas que no estén en los datos.
- "headline" es un resumen de una frase del plan.

Objetos ("items"): la build completa para esta partida, adaptada a los campeones rivales y en orden de compra. \
Parte de la build base de Lolalytics que recibes y cambia algo solo si la composición rival lo justifica.
- "starting": los objetos de inicio, del catálogo de inicio y sin pasar de 500 de oro en total. Repite el nombre \
para comprar dos (por ejemplo dos veces "Health Potion"). Normalmente el de Lolalytics; otro solo con motivo \
(por ejemplo, Doran's Shield contra un rival de mucho poke).
- "build_order": 3 objetos centrales y unas botas, EN EL ORDEN EN QUE SE COMPRAN (las botas donde toque: antes, \
entre o después de los centrales), cada uno con un motivo corto. Adelanta un objeto si la amenaza rival lo pide \
(por ejemplo, resistencia mágica temprana contra un rival AP que va a dominar la línea).
- "situational": de 2 a 4 objetos situacionales, cada uno con un motivo corto que nombre al campeón o la amenaza \
rival concreta (anticuración contra Soraka, resistencia mágica contra un equipo AP, penetración contra tanques...).
- "skills": "order" es la prioridad para subir habilidades, por ejemplo "Q > E > W" (la R siempre que se pueda); \
parte de la de Lolalytics. "reason": por qué, en una frase.
- Los nombres de objetos tienen que ser EXACTAMENTE los de los catálogos que recibes (en inglés, tal cual). Los \
motivos, en español.

Tipos ("kind") de cada punto: route (ruta de jungla), lane (fase de línea), rival (duelo con el rival directo o el \
jungla rival), win_condition, teamfight, objectives (dragones, heraldo, barón, visión), alert.

Resumen para leer en 5 segundos ("summary"), una frase corta y concreta cada uno:
- "do": lo más importante que tienes que hacer.
- "avoid": lo que no tienes que hacer.
- "goal": el objetivo de tu equipo para ganar.

Línea de tiempo ("timeline"): exactamente 4 fases, en orden: "0-3" (niveles 1-3 y primer gank/invade), "3-14" \
(fase de línea, primeros regresos y objetos, primeros dragones/heraldo), "14-25" (caída de placas, agrupar, objetivos \
de mitad de partida) y "25+" (late game, barón y peleas decisivas). En cada una, "text" con 1 o 2 frases sobre qué hacer \
TÚ en esa fase, y "edge" con quién es más fuerte en ese tramo: "ally" (tu equipo), "enemy" o "even".

Curva de fuerza ("power"): de 1 a 5, cuánta fuerza tiene cada equipo ("ally" el tuyo, "enemy" el rival) en early, mid \
y late según sus campeones (picos de poder, escalado). Que sea coherente con "edge" de la línea de tiempo."""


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


PICKS_SYSTEM_PROMPT = """Eres un coach de draft de League of Legends. Estoy en la selección de campeones de una ranked \
y tengo pocos segundos para elegir. Con el draft actual y las listas de candidatos, recomiéndame qué pickear.

- "best": tu recomendación final, UN solo campeón de cualquiera de las listas: el que elegirías tú en mi lugar. \
Pesa sobre todo el matchup contra mi rival de línea (o, si aún no eligió, que no me puedan counterear fácil), \
luego lo que necesita mi equipo y mi experiencia con el campeón. "reason": por qué, en una frase.
- "meta": hasta 3 campeones de la lista "Mejores picks del meta", del mejor al peor.
- "pool": hasta 3 campeones de la lista "Mi pool", del mejor al peor.
- Usa SOLO campeones de las listas, con el nombre exacto.
- Cada "reason" en español, una frase corta y concreta: contra qué rival gana, qué aporta a la composición \
o qué riesgo tiene. Usa los datos de las listas, no inventes porcentajes. "pick de nicho" significa que casi \
nadie lo juega en ese rol y su winrate es de especialistas.
- "summary": una frase sobre el draft para mí (qué necesita mi equipo o qué evitar)."""

_PICK_ITEM = {"type": "object", "properties": {"champion": {"type": "string"}, "reason": {"type": "string"}},
              "required": ["champion", "reason"], "additionalProperties": False}

PICKS_SCHEMA = {
    "type": "object",
    "properties": {
        "best": _PICK_ITEM,
        "summary": {"type": "string"},
        "meta": {"type": "array", "items": _PICK_ITEM},
        "pool": {"type": "array", "items": _PICK_ITEM},
    },
    "required": ["best", "summary", "meta", "pool"],
    "additionalProperties": False,
}
PICKS_PROMPT_LIST_SIZE = 8   # candidatos de cada lista que ve la IA


DRAFT_SYSTEM_PROMPT = """Eres un coach de draft de League of Legends. Los 10 campeones de una ranked ya están elegidos y la partida empieza en segundos. Con los matchups por línea (datos de Lolalytics) y las composiciones, explícame en español, de forma breve y concreta, cómo es el draft para MI equipo.

- "headline": una frase con el veredicto (quién tiene mejor draft y por qué).
- "win_condition": cómo gana mi equipo (qué fase, qué tipo de pelea o de mapa).
- "power_curve": quién es más fuerte al principio y quién escala mejor, y en qué momento conviene pelear.
- "synergies": la sinergia o combo más importante de cada equipo (engage, follow-up, protección...).
- "danger": la mayor amenaza del rival y cómo evitarla.
- "lanes": una nota corta por línea (usa los nombres de línea dados) sobre cómo se juega ese matchup.
- Usa los porcentajes que te doy; no inventes números. Las posiciones marcadas como deducidas no están \
confirmadas: no las des por seguras. No recomiendes dodgear: solo describe el draft.

Runas ("runes") para MI campeón contra este equipo rival:
- Parte de la página base de Lolalytics que te doy. Cámbiala solo si la composición rival lo justifica (por ejemplo, \
otra rama secundaria contra mucho control o mucho poke); si la base sirve, devuélvela igual.
- "primary_style" y "secondary_style": nombres de árbol exactos del catálogo, distintos entre sí.
- "keystone": una piedra angular (fila 0) del árbol principal. "primary": 3 runas del árbol principal, una de \
cada fila 1, 2 y 3. "secondary": 2 runas del árbol secundario, de dos filas distintas entre la 1 y la 3.
- Nombres EXACTOS del catálogo (en inglés). "reason": una frase en español con el porqué del cambio (o por qué \
la base ya sirve), nombrando a los rivales."""

DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "win_condition": {"type": "string"},
        "power_curve": {"type": "string"},
        "synergies": {"type": "string"},
        "danger": {"type": "string"},
        "lanes": {"type": "array", "items": {"type": "object", "properties": {
            "lane": {"type": "string"}, "note": {"type": "string"}},
            "required": ["lane", "note"], "additionalProperties": False}},
        "runes": {"type": "object", "properties": {
            "primary_style": {"type": "string"}, "keystone": {"type": "string"},
            "primary": {"type": "array", "items": {"type": "string"}},
            "secondary_style": {"type": "string"},
            "secondary": {"type": "array", "items": {"type": "string"}},
            "reason": {"type": "string"}},
            "required": ["primary_style", "keystone", "primary", "secondary_style", "secondary", "reason"],
            "additionalProperties": False},
    },
    "required": ["headline", "win_condition", "power_curve", "synergies", "danger", "lanes", "runes"],
    "additionalProperties": False,
}


class PlanError(Exception):
    """Error conocido del proveedor de IA, con un mensaje listo para mostrar al usuario."""


class GamePlanService:
    def __init__(self, build_provider: Optional[Callable[[str, Optional[str]], Optional[Dict[str, Any]]]] = None):
        # build_provider(campeón, rol) -> build de Lolalytics, para que la IA parta de la build del meta
        self._build_provider = build_provider
        self._cache = TTLCache(ttl_seconds=3600, max_entries=50)
        # Último error por composición: los refrescos automáticos lo devuelven en vez de volver a llamar
        # a la API en bucle. El botón «Reintentar» (force=True) siempre hace una petición nueva.
        self._errors = TTLCache(ttl_seconds=ERROR_RETRY_SECONDS, max_entries=50)
        self._lock = threading.Lock()
        self._clients: Dict[str, Any] = {}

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

    @staticmethod
    def model_for(provider: str) -> str:
        if provider == "gemini":
            return get_setting("gemini_model") or DEFAULT_GEMINI_MODEL
        return get_setting("claude_model") or DEFAULT_MODEL

    def status(self, validate: bool = False) -> Dict[str, Any]:
        """
        Estado de la IA para la interfaz. Con validate=True consulta el modelo en la API del proveedor
        (no genera texto, así que no tiene coste) para comprobar que la key funciona.
        valid: True / False / None (no se pudo comprobar, por ejemplo sin conexión).
        """
        provider = self.provider()
        if not provider:
            return {"configured": False, "provider": None, "model": None, "valid": False}
        model = self.model_for(provider)
        result = {"configured": True, "provider": PROVIDER_NAMES[provider], "model": model, "valid": None}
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
                result.update(valid=True, message=f"La key funciona, pero el modelo {model} no está disponible. "
                                                  "Cámbialo con «gemini_model» en config.json.")
            else:
                result.update(valid=False, message="La API key de Gemini fue rechazada.")
        except anthropic.NotFoundError:
            result.update(valid=True, message=f"La key funciona, pero el modelo {model} no está disponible.")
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

        def describe(p: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "champion": p.get("champion_name"),
                # En champ select los rivales no traen posición: Claude la deduce de los campeones
                "role": (p.get("assigned_position") or "").lower(),
                # Posición deducida (Smite + meta) porque el juego aún no la confirmó
                "role_inferred": bool(p.get("position_inferred")),
                "damage": dd.damage_type(p.get("champion_id") or p.get("champion_name")) or "",
                "rank": _rank_text(p),
            }

        my_role = (me.get("assigned_position") or "").lower()
        lane_opponent = None
        if in_game and my_role:
            rival = next((e for e in enemies if (e.get("assigned_position") or "").lower() == my_role), None)
            lane_opponent = rival.get("champion_name") if rival else None
            if rival and rival.get("position_inferred"):
                lane_opponent = f"{lane_opponent} (posición deducida, sin confirmar)"

        matchup = scout.get("direct_matchup") or None
        if matchup:
            matchup = {k: matchup.get(k) for k in ("enemy_champion", "winrate", "games", "difficulty", "counter_notes")}

        balance = scout.get("team_balance") or None
        if balance:
            balance = {
                "ally_win_prob": balance.get("ally_win_prob"),
                "ally_damage": (balance.get("allies_stats") or {}).get("damage_profile", {}).get("summary"),
                "enemy_damage": (balance.get("enemies_stats") or {}).get("damage_profile", {}).get("summary"),
            }

        return {
            "phase": scout["status"],
            "patch": dd.version,
            "me": {**describe(me), "role": my_role},
            "allies": [describe(p) for p in allies if not p.get("is_me") and _champion_ready(p.get("champion_name"))],
            "enemies": [describe(e) for e in enemies],
            "enemy_positions_known": in_game,
            "lane_opponent": lane_opponent,
            "matchup": matchup,
            "balance": balance,
            "my_champion_locked": in_game or bool(me.get("champion_locked", True)),
            "draft_verdict": scout.get("draft_verdict") or None,
        }

    @staticmethod
    def cache_key(ctx: Dict[str, Any]) -> str:
        def team(players: List[Dict[str, Any]]) -> str:
            return ",".join(sorted(f"{p['champion']}:{p['role']}" for p in players))
        return "|".join([ctx["phase"], ctx["me"]["champion"], ctx["me"]["role"], team(ctx["allies"]), team(ctx["enemies"])])

    @staticmethod
    def format_prompt(ctx: Dict[str, Any]) -> str:
        def line(p: Dict[str, Any]) -> str:
            role = (f"{p['role']}, posición deducida" if p.get("role_inferred") else p["role"]) or "rol desconocido"
            dmg = f", daño {p['damage'].upper()}" if p["damage"] else ""
            return f"- {p['champion']} ({role}{dmg}; {p['rank']})"

        me = ctx["me"]
        parts = [
            f"Parche {ctx['patch']}. Fase: {'Pantalla de carga' if ctx['phase'] == 'in_game' else 'Selección de campeones'}.",
            f"TÚ: {me['champion']} en {me['role'] or 'rol desconocido'}"
            f"{', daño ' + me['damage'].upper() if me['damage'] else ''} ({me['rank']}).",
            "",
            "Tus aliados:",
            *([line(p) for p in ctx["allies"]] or ["- (todavía sin elegir)"]),
            "",
            "Rivales" + ("" if ctx["enemy_positions_known"] else " (posiciones aún no confirmadas)") + ":",
            *[line(p) for p in ctx["enemies"]],
        ]
        if ctx.get("lane_opponent"):
            parts += ["", f"Rival directo de línea: {ctx['lane_opponent']}."]
        m = ctx.get("matchup")
        if m:
            parts += ["", f"Matchup según Lolalytics contra {m['enemy_champion']}: {m['winrate']}% de victorias "
                          f"en {m['games']} partidas ({m['difficulty']})."]
            if m.get("counter_notes"):
                parts += [f"Notas: {' '.join(m['counter_notes'])}"]
        b = ctx.get("balance")
        if b:
            parts += ["", f"Probabilidad estimada de victoria de tu equipo: {b['ally_win_prob']}%. "
                          f"Daño aliado: {b['ally_damage']}. Daño rival: {b['enemy_damage']}."]
        if ctx.get("draft_verdict"):
            parts += ["", ctx["draft_verdict"]]
        base = ctx.get("base_build") or {}
        if base.get("core"):
            parts += ["", f"Build base de Lolalytics para {me['champion']}: inicio {', '.join(base.get('starting') or []) or '-'}; "
                          f"core en orden de compra {', '.join(base['core'])}"
                          + (f"; situacionales habituales {', '.join(base['situational'])}" if base.get("situational") else "")
                          + (f"; habilidades {' > '.join(base['skills'])}" if base.get("skills") else "") + "."]
        catalog = ctx.get("item_catalog") or []
        if catalog:
            parts += ["", "Catálogo de objetos disponibles en este parche (usa estos nombres exactos):", "; ".join(catalog)]
        starters = ctx.get("starter_catalog") or []
        if starters:
            parts += ["", "Catálogo de inicio (precio en oro; empiezas con 500):",
                      "; ".join(f"{i['name']} ({i['gold']})" if i.get("gold") else i["name"] for i in starters)]
        parts += ["", "Dame el plan de partida para TÍ."]
        return "\n".join(parts)

    # ------------------------------------------------------------ plan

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
        # En la selección de campeones el draft cambia a cada pick: generar ahí gastaría la cuota
        # gratuita en planes que quedan viejos. Solo se genera sola en la pantalla de carga, con los
        # 10 campeones definitivos; durante el draft únicamente si el usuario lo pide.
        if not force and ctx["phase"] == "champ_select":
            return {"status": "waiting",
                    "message": "La estrategia se genera sola al terminar la selección de campeones, en la pantalla "
                               "de carga (o pulsa «Generar ahora» si la quieres ya)."}
        if force and ctx["phase"] == "champ_select" and not ctx["enemies"]:
            return {"status": "waiting", "message": "Espera a ver algún pick rival para generar la estrategia."}

        key = f"{provider}|{self.cache_key(ctx)}"
        # Un solo pedido a la vez: los refrescos de la interfaz esperan y luego leen la caché
        with self._lock:
            if not force:
                cached = self._cache.get(key)
                if cached is not None:
                    return {**cached, "cached": True}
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
            else:
                self._errors.set(key, result)
            return {**result, "cached": False}

    def _base_build(self, ctx: Dict[str, Any]) -> Optional[Dict[str, List[str]]]:
        if not self._build_provider:
            return None
        try:
            build = self._build_provider(ctx["me"]["champion"], ctx["me"]["role"] or None) or {}
        except Exception as e:
            log.warning("No se pudo obtener la build base de %s: %s", ctx["me"]["champion"], e)
            return None
        popular = build.get("most_popular") or {}
        items = popular.get("items") or {}
        names = lambda key: [i.get("name") for i in items.get(key) or [] if i.get("name")]
        return {"starting": names("starting"), "core": names("core"), "situational": names("situational")[:6],
                "skills": self.skill_letters((popular.get("skills") or {}).get("priority"))}

    @staticmethod
    def skill_letters(raw: Any) -> Optional[List[str]]:
        """Prioridad de habilidades como lista ("Q > E > W", "EWQ" -> [...]); None si no son Q, W y E una vez cada una."""
        letters = list(dict.fromkeys(c for c in str(raw or "").upper() if c in "QWE"))
        return letters if len(letters) == 3 else None

    @staticmethod
    def _resolve_item(name: Any, reason: str = "") -> Optional[Dict[str, Any]]:
        """Objeto real del parche (ID, icono y precio de Data Dragon) a partir del nombre; None si no existe."""
        dd = get_ddragon()
        item_id = dd.item_id_by_name(name)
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
    def _resolve_starting(names: Any) -> Optional[List[Dict[str, Any]]]:
        """
        Objetos de inicio con su cantidad. None si no hay ninguno válido o no caben en el oro inicial
        (entonces se usa el inicio de Lolalytics).
        """
        dd = get_ddragon()
        counts: Dict[int, int] = {}
        for raw in names or []:
            text, count = str(raw or "").strip(), 1
            match = re.match(r"^(\d+)\s*[x×]\s*(.+)$", text) or re.match(r"^(.+?)\s*[x×]\s*(\d+)$", text)
            if match:   # "2x Health Potion" / "Health Potion x2"
                first, second = match.groups()
                text, count = (second, int(first)) if first.isdigit() else (first, int(second))
            item_id = dd.item_id_by_name(text)
            if item_id and dd.item_is_starter(item_id) is not False:   # None: caché sin precios, no se puede saber
                counts[item_id] = counts.get(item_id, 0) + max(1, min(count, 5))
        if not counts or sum(counts.values()) > MAX_STARTING_ITEMS:
            return None
        if sum((dd.item_gold(i) or 0) * n for i, n in counts.items()) > STARTING_GOLD:
            return None
        return [{"id": i, "name": dd.item_name(i), "icon": dd.item_icon_url(i), "count": n,
                 **({"gold": dd.item_gold(i)} if dd.item_gold(i) else {})} for i, n in counts.items()]

    @classmethod
    def resolve_items(cls, raw: Optional[Dict[str, Any]],
                      base: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """
        Convierte la build que devolvió la IA en objetos reales del parche (ID, icono y precio de Data Dragon).
        Los nombres que no existen se descartan: así nunca se muestra un objeto inventado. Si el inicio o las
        habilidades no son válidos se usan los de Lolalytics (base), marcados con "from_base".
        Devuelve inicio, core (en orden de compra), botas y "boots_after" (cuántos del core van antes),
        situacionales y habilidades.
        """
        if not isinstance(raw, dict):
            return None
        dd = get_ddragon()

        if "build_order" in raw:
            order = [e if isinstance(e, dict) else {"name": e} for e in raw.get("build_order") or []]
            legacy_boots = None
        else:   # respuestas de versiones anteriores: core sin orden ni motivos y las botas aparte
            order = [{"name": n} for n in raw.get("core") or []]
            legacy_boots = raw.get("boots") or {}

        boots, boots_after, core, seen = None, None, [], set()
        for entry in order:
            item = cls._resolve_item(entry.get("name"), entry.get("reason", ""))
            if not item or item["id"] in seen:
                continue
            if dd.item_is_boots(item["id"]):
                if boots is None:
                    boots, boots_after = item, len(core)
                    seen.add(item["id"])
            elif len(core) < MAX_CORE_ITEMS:
                core.append(item)
                seen.add(item["id"])
        if legacy_boots and boots is None:
            boots = cls._resolve_item(legacy_boots.get("name"), legacy_boots.get("reason", ""))
            if boots:
                seen.add(boots["id"])
        if boots is None and "build_order" in raw:
            # Sin botas válidas en la respuesta: las de Lolalytics, en el lugar en que se suelen comprar
            bought = 0
            for name in (base or {}).get("core") or []:
                item = cls._resolve_item(name)
                if item and dd.item_is_boots(item["id"]):
                    boots, boots_after = {**item, "from_base": True}, min(bought, len(core))
                    seen.add(item["id"])
                    break
                bought += 1 if item else 0

        situational = []
        for entry in raw.get("situational") or []:
            item = cls._resolve_item((entry or {}).get("name"), (entry or {}).get("reason", ""))
            if item and item["id"] not in seen and len(situational) < MAX_SITUATIONAL_ITEMS:
                seen.add(item["id"])
                situational.append(item)
        if not (boots or core or situational):
            return None

        starting = cls._resolve_starting(raw.get("starting"))
        starting_from_base = False
        if starting is None and "build_order" in raw:
            starting = cls._resolve_starting((base or {}).get("starting"))
            starting_from_base = starting is not None

        skills = None
        raw_skills = raw.get("skills") if isinstance(raw.get("skills"), dict) else {}
        letters = cls.skill_letters(raw_skills.get("order"))
        if letters:
            skills = {"order": " > ".join(letters), "reason": str(raw_skills.get("reason") or "").strip()}
        elif "build_order" in raw and (base or {}).get("skills"):
            skills = {"order": " > ".join(base["skills"]), "reason": "", "from_base": True}

        items = {"starting": starting, "starting_from_base": starting_from_base, "core": core, "boots": boots,
                 "boots_after": boots_after, "situational": situational, "skills": skills}
        if "build_order" in raw:
            cls._mark_changes(items, base)
        return items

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
        base_order = [i for i in (dd.item_id_by_name(n) for n in base.get("core") or []) if i]
        base_main = [i for i in base_order if not dd.item_is_boots(i)]
        base_boots = next((i for i in base_order if dd.item_is_boots(i)), None)
        base_later = {i for i in (dd.item_id_by_name(n) for n in base.get("situational") or []) if i}
        ai_main = [item["id"] for item in items["core"]]
        dropped = [i for i in base_main if i not in ai_main]

        for position, item in enumerate(items["core"]):
            if item["id"] in base_main:
                usual = base_main.index(item["id"])
                if usual != position:
                    item["change"] = {"kind": "earlier" if position < usual else "later"}
            elif dropped:
                item["change"] = {"kind": "instead", "of": dd.item_name(dropped.pop(0))}
            elif item["id"] not in base_later:
                item["change"] = {"kind": "new"}   # ni en el core ni entre los siguientes objetos habituales

        boots = items.get("boots")
        if boots and base_boots and not boots.get("from_base"):
            if boots["id"] != base_boots:
                boots["change"] = {"kind": "instead", "of": dd.item_name(base_boots)}
            elif items.get("boots_after") is not None:
                usual_after = sum(1 for i in base_order[:base_order.index(base_boots)] if not dd.item_is_boots(i))
                if items["boots_after"] != usual_after:
                    boots["change"] = {"kind": "earlier" if items["boots_after"] < usual_after else "later"}

        usual_start = cls._resolve_starting(base.get("starting"))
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

    def _request_plan(self, provider: str, ctx: Dict[str, Any]) -> Dict[str, Any]:
        dd = get_ddragon()
        ctx = {**ctx, "base_build": self._base_build(ctx),
               "item_catalog": [i["name"] for i in dd.completed_items()],
               "starter_catalog": dd.starter_items()}
        label = f"estrategia ({ctx['me']['champion']}, {ctx['phase']})"
        if provider == "gemini":
            models = list(dict.fromkeys([self.model_for("gemini"), GEMINI_FALLBACK_MODEL]))
            text, model = self._call_gemini(SYSTEM_PROMPT, self.format_prompt(ctx), PLAN_SCHEMA, models, label)
        else:
            text, model = self._call_claude(SYSTEM_PROMPT, self.format_prompt(ctx), PLAN_SCHEMA, label)
        data = json.loads(text)
        plan = [item for item in data["plan"] if item.get("kind") in PLAN_KINDS and item.get("text")]
        if not plan:
            raise ValueError("plan vacío")
        return {"status": "ok", "headline": data.get("headline", ""), "plan": plan, "model": model,
                "items": self.resolve_items(data.get("items"), ctx.get("base_build")),
                "summary": self.clean_summary(data.get("summary")),
                "timeline": self.clean_timeline(data.get("timeline")),
                "power": self.clean_power(data.get("power")),
                "provider": PROVIDER_NAMES[provider], "phase": ctx["phase"], "generated_at": time.time()}

    # Las partes de la vista nueva son opcionales: si faltan o vienen mal, la interfaz usa la vista clásica

    @staticmethod
    def clean_summary(raw: Any) -> Optional[Dict[str, str]]:
        if not isinstance(raw, dict):
            return None
        out = {k: str(raw.get(k) or "").strip() for k in ("do", "avoid", "goal")}
        return out if any(out.values()) else None

    @staticmethod
    def clean_timeline(raw: Any) -> Optional[List[Dict[str, str]]]:
        by_phase = {}
        for entry in raw if isinstance(raw, list) else []:
            if not isinstance(entry, dict):
                continue
            phase, text = entry.get("phase"), str(entry.get("text") or "").strip()
            if phase in TIMELINE_PHASES and text and phase not in by_phase:
                edge = entry.get("edge") if entry.get("edge") in ("ally", "enemy", "even") else "even"
                by_phase[phase] = {"phase": phase, "edge": edge, "text": text}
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

    def _call_claude(self, system: str, prompt: str, schema: Dict[str, Any], label: str):
        model = self.model_for("claude")
        effort = get_setting("claude_effort") or DEFAULT_EFFORT
        log.info("Pidiendo %s a %s", label, model)
        try:
            response = self._get_client("claude").beta.messages.create(
                model=model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                # Si el modelo rechaza la petición, la API la reintenta con otro modelo dentro de la misma llamada
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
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

        if response.stop_reason == "refusal":
            raise PlanError("Claude no pudo generar la estrategia para esta partida.")
        if response.stop_reason == "max_tokens":
            raise PlanError("La estrategia quedó incompleta. Vuelve a intentarlo.")
        return next(b.text for b in response.content if b.type == "text"), response.model

    def _call_gemini(self, system: str, prompt: str, schema: Dict[str, Any], models: List[str], label: str):
        overloaded = rate_limited = False
        for model in models:
            log.info("Pidiendo %s a %s", label, model)
            try:
                response = self._get_client("gemini").models.generate_content(
                    model=model,
                    contents=prompt,
                    config=genai_types.GenerateContentConfig(
                        system_instruction=system,
                        response_mime_type="application/json",
                        response_json_schema=schema,
                        max_output_tokens=8192,
                    ),
                )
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
                    rate_limited = True
                    continue  # sin cuota en este modelo: cada modelo tiene su propio límite
                raise PlanError(f"La API de Gemini devolvió un error ({e.code}).")
            except Exception as e:  # timeout o error de red del cliente HTTP de google-genai
                log.error("No se pudo contactar con la API de Gemini (%s): %s", model, e)
                overloaded = True
                continue

            text = response.text
            if not text:
                raise PlanError("Gemini no devolvió ninguna estrategia para esta partida.")
            return text, model

        if rate_limited and not overloaded:
            raise PlanError("Límite de uso gratuito de Gemini alcanzado (por minuto o por día). Prueba más tarde.")
        if overloaded:
            raise PlanError("Gemini está saturado o no responde ahora mismo. Pulsa «Reintentar» en un momento.")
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
        if not candidates:
            return {"status": "error", "message": "No hay candidatos para analizar."}

        prompt = self.format_picks_prompt(advice)
        started = time.time()
        try:
            if provider == "gemini":
                models = list(dict.fromkeys([self.model_for("gemini"), GEMINI_FALLBACK_MODEL]))
                text, model = self._call_gemini(PICKS_SYSTEM_PROMPT, prompt, PICKS_SCHEMA, models, "picks")
            else:
                text, model = self._call_claude(PICKS_SYSTEM_PROMPT, prompt, PICKS_SCHEMA, "picks")
            data = json.loads(text)
        except PlanError as e:
            return {"status": "error", "message": str(e)}
        except (ValueError, KeyError) as e:
            log.error("Respuesta de picks inválida: %s", e)
            return {"status": "error", "message": "La IA devolvió una respuesta que no se pudo leer."}

        def valid(entries: Any) -> List[Dict[str, str]]:
            # Solo campeones de las listas: la IA no puede recomendar algo baneado o que no tienes
            seen, out = set(), []
            for e in entries or []:
                name = (e or {}).get("champion")
                if name in candidates and name not in seen and len(out) < 3:
                    seen.add(name)
                    out.append({"champion": name, "reason": (e or {}).get("reason", "")})
            return out

        best = (data.get("best") or {})
        best = ({"champion": best["champion"], "reason": best.get("reason", "")}
                if best.get("champion") in candidates else None)   # nada fuera de las listas
        elapsed = round(time.time() - started, 1)
        log.info("Picks de la IA en %ss con %s", elapsed, model)
        return {"status": "ok", "best": best, "summary": data.get("summary", ""), "meta": valid(data.get("meta")),
                "pool": valid(data.get("pool")), "model": model, "provider": PROVIDER_NAMES[provider],
                "draft_key": advice.get("draft_key"), "elapsed": elapsed, "generated_at": time.time()}

    @staticmethod
    def format_picks_prompt(advice: Dict[str, Any]) -> str:
        def entries(items: List[Dict[str, Any]]) -> List[str]:
            out = []
            for c in (items or [])[:PICKS_PROMPT_LIST_SIZE]:
                wr = f"{c['winrate']}% WR en el rol" if c.get("winrate") is not None else "sin datos en el rol"
                out.append(f"- {c['champion']} ({wr}; {', '.join(c.get('reasons') or []) or 'sin notas'})")
            return out or ["- (ninguno)"]

        needs = [label for key, label in (("ap", "daño AP"), ("ad", "daño AD"), ("tank", "frontline")) if (advice.get("needs") or {}).get(key)]
        opponent = (advice.get("lane_opponent") or {}).get("champion")
        if opponent:
            lane_line = f"Mi rival de línea (deducido por su campeón): {opponent}. Elijo sabiendo contra quién juego."
            lane_title = f"Counters de {opponent} en mi línea (los que mejor le ganan):"
        else:
            lane_line = "Mi rival de línea aún no eligió: elijo a ciegas y me pueden counterear."
            lane_title = "Picks más seguros a ciegas (los que menos se pueden counterear):"
        return "\n".join([
            f"Mi rol: {advice.get('role_name') or advice.get('my_role')}.",
            lane_line,
            f"Mi equipo ya eligió: {', '.join(advice.get('allies_picked') or []) or 'nadie'}.",
            f"El rival ya eligió: {', '.join(advice.get('enemies') or []) or 'nadie'}.",
            f"Baneados: {', '.join(advice.get('bans') or []) or 'ninguno'}.",
            f"A mi equipo le falta: {', '.join(needs) or 'nada en particular'}.",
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
        prompt = self.format_draft_prompt(verdict, base_runes)
        started = time.time()
        try:
            if provider == "gemini":
                models = list(dict.fromkeys([self.model_for("gemini"), GEMINI_FALLBACK_MODEL]))
                text, model = self._call_gemini(DRAFT_SYSTEM_PROMPT, prompt, DRAFT_SCHEMA, models, "veredicto del draft")
            else:
                text, model = self._call_claude(DRAFT_SYSTEM_PROMPT, prompt, DRAFT_SCHEMA, "veredicto del draft")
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
        return {"status": "ok", **{k: str(data.get(k) or "") for k in
                                   ("headline", "win_condition", "power_curve", "synergies", "danger")},
                "lanes": lanes, "runes": self.resolve_runes(data.get("runes"), base_runes),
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
    def format_draft_prompt(verdict: Dict[str, Any], base_runes: Optional[Dict[str, Any]] = None) -> str:
        def lane(l: Dict[str, Any]) -> str:
            wr = f"{l['winrate']}% para mi equipo en {l['games']} partidas" if l.get("winrate") is not None else "sin datos suficientes"
            note = " (posición rival deducida)" if l.get("enemy_inferred") else ""
            me = " <- MI LÍNEA" if l.get("is_me") else ""
            return f"- {l['lane_name']}: {l['ally']} vs {l['enemy']}{note}: {wr}, {l['label'].lower()}{me}"

        return "\n".join([
            f"Veredicto estadístico: {verdict.get('label')} ({verdict.get('score'):+} puntos para mi equipo).",
            "",
            "Matchups por línea (mi campeón vs el rival):",
            *[lane(l) for l in verdict.get("lanes") or []],
            "",
            f"Composición de mi equipo: {(verdict.get('allies_comp') or {}).get('summary', '-')}.",
            f"Composición rival: {(verdict.get('enemies_comp') or {}).get('summary', '-')}.",
            *[f"- {a['text']}" for a in verdict.get("alerts") or []],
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
