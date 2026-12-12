"""
Winrates de matchups combinando el parche actual con los anteriores (páginas de counters de Lolalytics).

Al salir un parche, Lolalytics tiene pocas partidas de cada matchup y los números bailan: un 49,7% con
300 partidas no dice casi nada, y muchos rivales ni aparecen. Por eso:

1. Cada parche anterior se lleva al momento actual antes de mezclarlo:
   - el rival: se le suma cuánto cambió lo que consiguen todos contra él (la columna «WR de todos» de
     Lolalytics). Sale de todas sus partidas, así que recoge sus buffs y nerfs aunque el parche sea nuevo;
   - el dueño de la página: se le suma cuánto le cambió el winrate, comparando rival a rival los que
     aparecen en los dos parches (con pocas partidas del actual, ese cambio se toma con cautela).
2. Se mezcla con el parche actual: los anteriores cuentan como mucho HISTORY_PRIOR_GAMES partidas (el
   anterior entero, el de antes a la mitad). Al empezar el parche mandan los anteriores y, a medida que el
   actual junta partidas, pasa a mandar él. Sin parches anteriores el resultado es el del parche actual.
"""
import math
from typing import Any, Dict, List, Optional

HISTORY_WEIGHTS = (1.0, 0.5)   # peso por partida del parche anterior y del de antes
HISTORY_PRIOR_GAMES = 1000     # lo máximo que valen los parches anteriores en un matchup (en partidas)
SHIFT_PRIOR_GAMES = 5000       # partidas del actual para fiarse del todo del cambio de winrate del campeón
CHANGE_MIN_GAMES = 500         # partidas del parche actual para afirmar que un matchup cambió con el parche
CHANGE_MIN_POINTS = 2.5        # puntos de diferencia con lo esperado para decir que cambió


def _usable(page: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filas con nombre, winrate y partidas (las demás no aportan)."""
    return [r for r in ((page or {}).get("rows") or [])
            if r.get("name") and r.get("winrate") is not None and (r.get("games") or 0) > 0]


def _bases(rows: List[Dict[str, Any]]) -> Dict[str, float]:
    """Lo que consiguen todos contra cada rival (WR de todos), o la media de la página si Lolalytics no lo da."""
    total = sum(r["games"] for r in rows)
    average = sum(r["winrate"] * r["games"] for r in rows) / total if total else 50.0
    return {r["name"]: r["all_winrate"] if r.get("all_winrate") is not None else average for r in rows}


def _shift(now: Dict[str, Dict[str, Any]], base_now: Dict[str, float],
           rows: List[Dict[str, Any]], base: Dict[str, float]) -> float:
    """
    Cuánto mejoró (o empeoró) el dueño de la página desde un parche anterior: la diferencia, rival a rival,
    entre su ventaja sobre la media ahora y entonces, ponderada por las partidas del actual y acercada a 0
    mientras el actual tenga pocas.
    """
    num = den = 0.0
    for r in rows:
        cur = now.get(r["name"])
        if cur:
            num += cur["games"] * ((cur["winrate"] - base_now[r["name"]]) - (r["winrate"] - base[r["name"]]))
            den += cur["games"]
    return num / (den + SHIFT_PRIOR_GAMES) if den else 0.0


def combine_patches(current: Optional[Dict[str, Any]], history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    current: página del parche actual {"patch": "16.24", "rows": [{"name", "slug", "winrate", "all_winrate",
             "games"}]} (None o sin filas si aún no hay datos).
    history: páginas de los parches anteriores, del más reciente al más antiguo.
    Devuelve {"patch", "patches": [{"patch", "games"}], "matchups": {rival: {...}}} con, por rival:
      slug: el de Lolalytics; winrate: el combinado; games: partidas efectivas (las del parche actual + lo
      que valen las anteriores, para los umbrales de muestra); total_games: partidas reales de todos los
      parches; patches: [{"patch", "winrate", "games"}] tal cual en cada parche (el actual primero);
      change: {"patch", "points"} si en el parche actual le va claramente distinto de lo esperado.
    """
    current_patch = (current or {}).get("patch")
    rows = _usable(current)
    now = {r["name"]: r for r in rows}
    base_now = _bases(rows)
    total_now = sum(r["games"] for r in rows)

    # Los parches anteriores, llevados al momento actual y ponderados por antigüedad y partidas
    past: Dict[str, Dict[str, Any]] = {}
    used = [{"patch": current_patch, "games": total_now}] if total_now else []
    for weight, page in zip(HISTORY_WEIGHTS, history or []):
        page_rows = _usable(page)
        if not page_rows:
            continue
        base = _bases(page_rows)
        shift = _shift(now, base_now, page_rows, base)
        used.append({"patch": (page or {}).get("patch"), "games": sum(r["games"] for r in page_rows)})
        for r in page_rows:
            name = r["name"]
            adjusted = r["winrate"] + shift + (base_now[name] - base[name] if name in now else 0.0)
            acc = past.setdefault(name, {"w": 0.0, "sum": 0.0, "games": 0, "patches": [], "slug": r.get("slug")})
            acc["w"] += weight * r["games"]
            acc["sum"] += weight * r["games"] * adjusted
            acc["games"] += r["games"]
            acc["patches"].append({"patch": (page or {}).get("patch"), "winrate": r["winrate"], "games": r["games"]})

    matchups: Dict[str, Dict[str, Any]] = {}
    for name in list(now) + [n for n in past if n not in now]:
        row, acc = now.get(name), past.get(name)
        prior = min(acc["w"], HISTORY_PRIOR_GAMES) if acc else 0.0
        expected = acc["sum"] / acc["w"] if acc else None   # lo que dicen los anteriores, llevado a hoy
        if row and acc:
            winrate = (row["games"] * row["winrate"] + prior * expected) / (row["games"] + prior)
        else:
            winrate = row["winrate"] if row else expected   # sin anteriores, o solo en ellos (aún sin datos)
        entry = {
            "slug": (row or {}).get("slug") or (acc or {}).get("slug"),
            "winrate": round(winrate, 2),
            "games": int(round((row["games"] if row else 0) + prior)),
            "total_games": (row["games"] if row else 0) + (acc["games"] if acc else 0),
            "patches": ([{"patch": current_patch, "winrate": row["winrate"], "games": row["games"]}] if row else [])
                       + (acc["patches"] if acc else []),
            "change": None,
        }
        # El parche actual contra lo esperado por los anteriores: ¿cambió el matchup en sí con el parche?
        if row and acc and row["games"] >= CHANGE_MIN_GAMES:
            points = row["winrate"] - expected
            noise = 2 * 100 * math.sqrt(0.25 / row["games"])   # dos errores típicos de un winrate con n partidas
            if abs(points) >= max(CHANGE_MIN_POINTS, noise):
                entry["change"] = {"patch": current_patch, "points": round(points, 1)}
        matchups[name] = entry
    return {"patch": current_patch, "patches": used, "matchups": matchups}


def flip(entry: Dict[str, Any]) -> Dict[str, Any]:
    """El mismo matchup visto desde el rival: los winrates son el complemento (100 − WR)."""
    change = entry.get("change")
    return {
        **entry,
        "winrate": round(100.0 - entry["winrate"], 2),
        "patches": [{**p, "winrate": round(100.0 - p["winrate"], 2)} for p in entry.get("patches") or []],
        "change": {**change, "points": -change["points"]} if change else None,
    }
