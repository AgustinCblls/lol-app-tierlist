"""
Deducción de posiciones de un equipo cuando la API no las da (por ejemplo, los rivales en la pantalla
de carga: la Spectator API no trae posiciones y el juego puede tardar en publicarlas).

1. Quien lleva Smite va a la jungla.
2. El resto se reparte entre las líneas libres maximizando lo habitual que es cada campeón en cada
   línea (pickrate por línea de Lolalytics).
Las posiciones deducidas se marcan con "position_inferred" para no darlas por seguras.
"""
import math
from itertools import permutations
from typing import Any, Callable, Dict, List

from roles import LANES

SMITE_SPELL_ID = 11


def infer_team_positions(players: List[Dict[str, Any]], lane_pickrate: Callable[[str, str], float],
                         key: str = "position") -> bool:
    """
    Rellena en el sitio las posiciones vacías (players[i][key]) de un equipo y marca position_inferred.
    lane_pickrate(campeón, línea) -> % de partidas de esa línea en las que se elige ese campeón.
    Devuelve True si dedujo alguna posición.
    """
    known = {p.get(key) for p in players if p.get(key)}
    unknown = [p for p in players if not p.get(key)]
    if not unknown:
        return False
    free = [lane for lane in LANES if lane not in known]

    if "jungle" in free:
        smiters = [p for p in unknown if p.get("has_smite")]
        if len(smiters) == 1:
            smiters[0][key] = "jungle"
            smiters[0]["position_inferred"] = True
            unknown.remove(smiters[0])
            free.remove("jungle")

    if unknown and free:
        def fit(assignment) -> float:
            return sum(math.log(lane_pickrate(p.get("champion_name") or "", lane) + 0.05)
                       for p, lane in zip(unknown, assignment))
        best = max(permutations(free, min(len(unknown), len(free))), key=fit)
        for p, lane in zip(unknown, best):
            p[key] = lane
            p["position_inferred"] = True
    return True
