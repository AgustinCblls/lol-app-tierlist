"""Normalización de nombres de rol/línea entre el cliente de LoL, Lolalytics y la interfaz."""
from typing import Any, Dict, Optional

LANES = ("top", "jungle", "middle", "bottom", "support")

_ALIASES = {
    "top": "top",
    "jungle": "jungle", "jg": "jungle", "jungler": "jungle",
    "middle": "middle", "mid": "middle",
    "bottom": "bottom", "bot": "bottom", "adc": "bottom",
    "support": "support", "utility": "support", "supp": "support", "sup": "support",
}


def normalize_lane(role: Optional[str]) -> Optional[str]:
    """
    Convierte cualquier variante ('mid', 'UTILITY', 'adc', 'all', '') al nombre de línea
    de Lolalytics ('middle', 'support', 'bottom'...). Devuelve None si no es una línea concreta.
    """
    if not role:
        return None
    return _ALIASES.get(str(role).strip().lower())


def resolve_match_lane(participant: Optional[Dict[str, Any]]) -> Optional[str]:
    """
    Línea real jugada por un participante del historial (LCU o Riot Match-v5).

    En el LCU, los supports vienen con timeline.lane='BOTTOM' y timeline.role='DUO_SUPPORT'
    (nunca 'UTILITY'/'SUPPORT'), así que timeline.role tiene prioridad sobre timeline.lane.
    """
    if not isinstance(participant, dict):
        return None
    for field in ("teamPosition", "individualPosition"):
        lane = normalize_lane(participant.get(field))
        if lane:
            return lane
    timeline = participant.get("timeline") or {}
    role = str(timeline.get("role") or "").strip().upper()
    if "SUPPORT" in role:
        return "support"
    lane = normalize_lane(timeline.get("lane"))
    if lane:
        return lane
    if role in ("CARRY", "DUO_CARRY"):
        return "bottom"
    return None
