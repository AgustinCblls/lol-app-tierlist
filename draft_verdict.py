"""
Veredicto del draft: cuando los 10 campeones están fijados (antes de que empiece la partida),
compara línea por línea y las composiciones con datos de Lolalytics y Data Dragon.

Todo es local (sin IA): la IA (game_plan.GamePlanService.analyze_draft) solo explica estos números.
En la selección de campeones el cliente no dice en qué línea va cada rival: se deduce como en la
pantalla de carga (positions.infer_team_positions) y se marca como deducida.
"""
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from ddragon import get_ddragon
from positions import infer_team_positions
from roles import LANES, normalize_lane

log = logging.getLogger(__name__)

ROLE_NAMES = {"top": "Top", "jungle": "Jungla", "middle": "Mid", "bottom": "ADC", "support": "Support"}
MIN_MATCHUP_GAMES = 50
MY_LANE_WEIGHT = 1.5
JUNGLE_WEIGHT = 1.25
READY_PHASES = ("FINALIZATION", "GAME_STARTING")
FAVORABLE = 2.0          # puntos de ventaja para decir que el draft es favorable
VERY_UNFAVORABLE = -4.0  # a partir de aquí se avisa (la decisión de dodgear es tuya)


def game_key(champion_ids: List[int]) -> str:
    """Igual que AppAPI._game_key: identifica la partida por sus 10 campeones."""
    return ",".join(sorted(str(c) for c in champion_ids))


def parse_final_draft(session: Dict[str, Any], champion_name: Callable[[int], Optional[str]]) -> Dict[str, Any]:
    """Equipos del draft y si ya está cerrado (10 campeones fijados)."""
    my_cell = session.get("localPlayerCellId")

    def team(players, ally):
        out = []
        for p in players or []:
            cid = p.get("championId") or 0
            out.append({
                "champion_id": cid,
                "champion_name": champion_name(cid) if cid else None,
                "position": normalize_lane(p.get("assignedPosition")) or "",
                "is_me": ally and p.get("cellId") == my_cell,
                "is_ally": ally,
                "has_smite": 11 in (p.get("spell1Id"), p.get("spell2Id")),
            })
        return out

    allies, enemies = team(session.get("myTeam"), True), team(session.get("theirTeam"), False)
    picks = [a for group in session.get("actions") or [] for a in group if a.get("type") == "pick"]
    phase = (session.get("timer") or {}).get("phase", "")
    all_locked = bool(picks) and all(a.get("completed") for a in picks)
    full = len(allies) == 5 and len(enemies) == 5 and all(p["champion_name"] for p in allies + enemies)
    ids = [p["champion_id"] for p in allies + enemies]
    return {
        "allies": allies,
        "enemies": enemies,
        "ready": full and (phase in READY_PHASES or all_locked),
        "phase": phase,
        "game_key": game_key(ids),
        "draft_key": hashlib.sha1(
            "|".join(f"{p['champion_id']}:{p['position']}" for p in allies + enemies).encode()).hexdigest()[:12],
    }


def lane_label(winrate: Optional[float]) -> str:
    if winrate is None:
        return "Sin datos"
    if winrate >= 53:
        return "Muy favorable"
    if winrate >= 51:
        return "Favorable"
    if winrate > 49:
        return "Parejo"
    if winrate > 47:
        return "Difícil"
    return "Muy difícil"


def composition(team: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Perfil de daño y frontline de un equipo según Data Dragon."""
    dd = get_ddragon()
    types = [dd.damage_type(p["champion_id"]) for p in team]
    counts = {k: types.count(k) for k in ("ad", "ap", "tank")}
    frontline = sum(1 for p in team if dd.is_frontline(p["champion_id"]))
    # Enchanters (Soraka, Lulu, Milio...) no evitan que un equipo 4-AD sea prácticamente todo daño físico
    ap_carries = sum(1 for p, t in zip(team, types) if t == "ap" and not dd.is_enchanter(p["champion_id"]))
    ad_carries = counts["ad"]
    dealers = ad_carries + ap_carries
    return {
        **counts,
        "frontline": frontline,
        "no_frontline": frontline == 0,
        # Casi todo el daño de un tipo: al rival le basta con armadura o con resistencia mágica
        "mono_damage": "ad" if dealers >= 3 and ap_carries == 0 else ("ap" if dealers >= 3 and ad_carries == 0 else None),
        "summary": f"{counts['ad']} AD · {counts['ap']} AP · {counts['tank']} tanque{'s' if counts['tank'] != 1 else ''}",
    }


def _comp_alerts(own: Dict[str, Any], enemy: Dict[str, Any]) -> List[Dict[str, Any]]:
    alerts = []
    if own["no_frontline"]:
        alerts.append({"good": False, "text": "Tu equipo no tiene frontline: cuidado con las peleas largas."})
    if enemy["no_frontline"]:
        alerts.append({"good": True, "text": "El rival no tiene frontline: castiga sus posiciones en las peleas."})
    if own["mono_damage"]:
        res = "armadura" if own["mono_damage"] == "ad" else "resistencia mágica"
        alerts.append({"good": False, "text": f"Tu daño es casi todo {own['mono_damage'].upper()}: al rival le rinde mucho la {res}."})
    if enemy["mono_damage"]:
        res = "armadura" if enemy["mono_damage"] == "ad" else "resistencia mágica"
        alerts.append({"good": True, "text": f"El rival hace casi todo daño {enemy['mono_damage'].upper()}: compra {res}."})
    return alerts


def analyze_draft(draft: Dict[str, Any],
                  counters: Callable[[str, str], Dict[str, Any]],
                  lane_pickrate: Callable[[str, str], float]) -> Dict[str, Any]:
    """
    counters(campeón, línea) -> {rival: {"winrate": winrate DE campeón contra rival, "games": n}}.
    lane_pickrate(campeón, línea) -> % de uso en esa línea (para deducir las posiciones rivales).
    """
    allies = [dict(p) for p in draft["allies"]]
    enemies = [dict(p) for p in draft["enemies"]]
    for team in (allies, enemies):
        infer_team_positions(team, lane_pickrate, key="position")
    my_lane = next((p["position"] for p in allies if p["is_me"]), "")

    pairs = []
    for lane in LANES:
        ally = next((p for p in allies if p["position"] == lane), None)
        enemy = next((p for p in enemies if p["position"] == lane), None)
        if ally and enemy:
            pairs.append((lane, ally, enemy))

    def fetch(pair):
        lane, ally, enemy = pair
        try:
            data = (counters(ally["champion_name"], lane) or {}).get(enemy["champion_name"])
        except Exception as e:
            log.warning("Sin matchup %s vs %s (%s): %s", ally["champion_name"], enemy["champion_name"], lane, e)
            data = None
        if data and data.get("games", 0) >= MIN_MATCHUP_GAMES:
            return round(data["winrate"], 1), data["games"], data.get("patches") or []
        return None, (data or {}).get("games", 0), (data or {}).get("patches") or []

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(fetch, pairs))

    lanes, weighted, weights = [], 0.0, 0.0
    for (lane, ally, enemy), (winrate, games, patches) in zip(pairs, results):
        weight = MY_LANE_WEIGHT if lane == my_lane else (JUNGLE_WEIGHT if lane == "jungle" else 1.0)
        if winrate is not None:
            weighted += (winrate - 50.0) * weight
            weights += weight
        lanes.append({
            "lane": lane,
            "lane_name": ROLE_NAMES.get(lane, lane),
            "is_me": lane == my_lane,
            "ally": ally["champion_name"],
            "enemy": enemy["champion_name"],
            "enemy_inferred": bool(enemy.get("position_inferred")),
            "ally_inferred": bool(ally.get("position_inferred")),
            "winrate": winrate,
            "games": games,
            "patches": patches,   # el matchup en cada parche (el winrate de arriba los combina)
            "label": lane_label(winrate),
        })

    own, rival = composition(allies), composition(enemies)
    alerts = _comp_alerts(own, rival)
    comp_score = sum(1.0 if a["good"] else -1.0 for a in alerts)
    lane_score = weighted / weights if weights else 0.0
    score = round(lane_score + comp_score, 1)

    if score >= FAVORABLE:
        label = "Favorable"
    elif score <= -FAVORABLE:
        label = "Desfavorable"
    else:
        label = "Parejo"

    warning = None
    if score <= VERY_UNFAVORABLE:
        worst = min((l for l in lanes if l["winrate"] is not None), key=lambda l: l["winrate"], default=None)
        reasons = [f"{worst['lane_name']} ({worst['ally']} vs {worst['enemy']}, {worst['winrate']}%)"] if worst else []
        reasons += [a["text"].split(":")[0].lower() for a in alerts if not a["good"]]
        warning = ("Draft muy desfavorable según las estadísticas" + (f": {'; '.join(reasons)}." if reasons else ".")
                   + " Dodgear cuesta LP y tiempo de espera: la decisión es tuya.")

    return {
        "status": "ok",
        "my_lane": my_lane,
        "lanes": lanes,
        "allies_comp": own,
        "enemies_comp": rival,
        "alerts": alerts,
        "score": score,
        "label": label,
        "warning": warning,
        "draft_key": draft["draft_key"],
        "game_key": draft["game_key"],
    }


def verdict_summary(verdict: Dict[str, Any]) -> str:
    """Texto corto del veredicto para el prompt de la estrategia en la pantalla de carga."""
    lanes = "; ".join(f"{l['lane_name']}: {l['ally']} vs {l['enemy']} "
                      f"({str(l['winrate']) + '%' if l['winrate'] is not None else 'sin datos'}, {l['label'].lower()})"
                      for l in verdict.get("lanes") or [])
    parts = [f"Veredicto del draft: {verdict.get('label')} ({verdict.get('score'):+}). {lanes}."]
    parts += [a["text"] for a in verdict.get("alerts") or []]
    ai = verdict.get("ai") or {}
    if ai.get("win_condition"):
        parts.append(f"Condición de victoria según el análisis del draft: {ai['win_condition']}")
    return " ".join(parts)
