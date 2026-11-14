"""Normalización de nombres de rol/línea entre el cliente de LoL, Lolalytics y la interfaz."""
from typing import Optional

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
