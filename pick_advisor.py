"""
Asesor de picks para la selección de campeones (draft de ranked).

Calcula en local, al instante, tres listas de campeones que puedes elegir ahora mismo:
- "meta": los mejores de tu rol según Lolalytics, con su matchup contra tu rival de línea
  y lo que le falta a tu equipo (daño AP/AD, frontline).
- "lane": si tu rival de línea ya eligió, sus counters (los que mejor le ganan en tu línea); si no,
  los picks más seguros a ciegas (los que menos se pueden counterear).
- "pool": tus campeones (maestría), con esos mismos criterios más tu experiencia con ellos.
Cada candidato trae el desglose de su puntuación y "best" es la mejor opción de las tres listas.
Los winrates de matchups combinan el parche actual con los dos anteriores (matchup_patches.py): al salir
un parche no mandan unas pocas partidas, y cada matchup trae lo de cada parche para compararlos.
La IA (game_plan.GamePlanService.suggest_picks) solo afina y explica a partir de estas listas, así que
siempre hay una recomendación aunque la IA tarde o no esté configurada.
"""
import math
import time
import threading
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from ddragon import get_ddragon
from lolalytics import slugify_champion
from matchup_patches import flip
from pick_tactics import build_pick_angles
from positions import infer_team_positions
from roles import normalize_lane

log = logging.getLogger(__name__)

META_CANDIDATES = 30        # mejores del meta de tu rol que se consideran
POOL_CANDIDATES = 20        # campeones con más maestría que se consideran
LIST_SIZE = 10              # por lista (la interfaz muestra 5 y el resto con «Ver más»)
MIN_MATCHUP_GAMES = 50      # por debajo, el winrate de un matchup es ruido
MATCHUP_PRIOR_GAMES = 300   # con pocas partidas, el winrate de un matchup se acerca al del campeón
GOOD_MATCHUP = 51.5         # winrate de un matchup a partir del cual se dice que lo gana...
BAD_MATCHUP = 48.5          # ...y hasta el que se dice que es flojo (entre medias, parejo)
MATCHUP_DELTA_WEIGHT = 0.9  # ventaja pura del matchup (< 1.0 garantiza que nunca invierte el WR base ni lo cuenta 2x)
MASTERY_MAX_BONUS = 2.5     # techo de maestría para que no tape un hard counter brutal
HISTORY_MAX_BONUS = 2.5     # techo de winrate personal reciente (con shrinkage por partidas)
HARD_COUNTER_THRESHOLD = -2.5  # por debajo de este Δ de matchup, la maestría positiva se amortigua
REMAKE_MAX_DURATION = 300   # partidas de menos de 5 min (remakes) no cuentan para el historial personal
MIN_LANE_PICKRATE = 0.3     # % de pick mínimo en tu línea para dar a un rival por tu rival de línea
COUNTER_MIN_GAMES = 100     # partidas mínimas para listar a alguien como counter de tu rival
BLIND_META_CANDIDATES = 12  # candidatos cuyo riesgo a ciegas se calcula (sus páginas de counters)
BLIND_POOL_CANDIDATES = 8
PREFETCH_WORKERS = 4        # descargas de Lolalytics en paralelo en segundo plano (frena las ráfagas)
COMMON_PICKRATE = 1.0       # % de pick en tu línea para contar como rival habitual al elegir a ciegas
BLIND_WEIGHT = 0.6          # peso de tus peores matchups cuando aún no sabes contra quién juegas
SAFE_BLIND_RISK = -2.5      # a partir de aquí (puntos), un pick se considera seguro a ciegas
HARD_COUNTER_DELTA = -3.0   # puntos por debajo de su winrate para considerar a un rival counter duro
SAFE_MIN_GAMES = 3000       # partidas (contra rivales habituales) para afirmar que un pick es seguro a ciegas
NICHE_PICKRATE = 1.0        # % de pick: por debajo, su winrate viene sobre todo de especialistas
LOLALYTICS_AVERAGE = 51.5   # winrate medio en Lolalytics (Esmeralda+): los picks de nicho se acercan a él
MIN_ROLE_FIT = 0.3          # lo mínimo que cuenta tu experiencia con un campeón fuera de su rol habitual
FAILED_FETCH_TTL = 600      # segundos sin reintentar una página de Lolalytics que falló
BAN_LIST_SIZE = 3
BAN_POOL_MAINS = 3          # campeones de tu pool cuyos counters se miran para banear
GLOBAL_BAN_SIZE = 3         # "más baneados" y "winrate absurdo" (todas las líneas)
MOST_BANNED_MIN = 8.0       # % de baneo mínimo para entrar en "más baneados"
OP_WINRATE_MARGIN = 2.0     # puntos por encima del winrate medio de Lolalytics para ser "absurdo"
OP_MIN_PICKRATE = 1.0       # % de pickrate mínimo (por debajo, el winrate es de especialistas)
ALL_LANES = ("top", "jungle", "middle", "bottom", "support")
HISTORY_GAMES = 60          # partidas recientes de la Grieta que se miran para tu winrate real
HISTORY_MIN_GAMES = 5       # por debajo, tu winrate con un campeón es ruido
HISTORY_TTL = 600           # segundos que se reutiliza el historial
SR_QUEUES = {400, 420, 430, 440, 490}   # normales y ranked de la Grieta del Invocador
ROLE_NAMES = {"top": "Top", "jungle": "Jungla", "middle": "Mid", "bottom": "ADC", "support": "Support"}


# ----------------------------------------------------------------------------- draft

def parse_draft(session: Dict[str, Any], champion_name: Callable[[int], Optional[str]]) -> Dict[str, Any]:
    """Estado del draft a partir de /lol-champ-select/v1/session: picks, bans, turno y tiempo."""
    my_cell = session.get("localPlayerCellId")
    groups = session.get("actions") or []

    allies, enemy_ids, ban_ids = [], [], set()
    for p in session.get("myTeam") or []:
        cid = p.get("championId") or 0
        allies.append({
            "cell": p.get("cellId"),
            "is_me": p.get("cellId") == my_cell,
            "role": normalize_lane(p.get("assignedPosition")) or "",
            "champion_id": cid,
            "champion": champion_name(cid) if cid else None,
            "hover_id": p.get("championPickIntent") or 0,
        })
    for p in session.get("theirTeam") or []:
        if p.get("championId"):
            enemy_ids.append(p["championId"])

    my_pick_group, current_group, my_turn, my_locked = None, None, False, False
    my_ban_pending, my_ban_turn = False, False
    for idx, group in enumerate(groups):
        for action in group:
            if action.get("type") == "ban" and action.get("completed") and action.get("championId"):
                ban_ids.add(action["championId"])
            if action.get("type") == "pick" and action.get("completed") and not action.get("isAllyAction") \
                    and action.get("championId") and action["championId"] not in enemy_ids:
                enemy_ids.append(action["championId"])
            if action.get("actorCellId") == my_cell and action.get("type") == "ban" and not action.get("completed"):
                my_ban_pending = True
                my_ban_turn = my_ban_turn or bool(action.get("isInProgress"))
            if action.get("actorCellId") == my_cell and action.get("type") == "pick":
                my_pick_group = idx
                my_locked = my_locked or bool(action.get("completed"))
                my_turn = my_turn or bool(action.get("isInProgress"))
        if current_group is None and any(not a.get("completed") for a in group):
            current_group = idx
    bans = session.get("bans") or {}
    ban_ids.update(c for c in (bans.get("myTeamBans") or []) + (bans.get("theirTeamBans") or []) if c)

    me = next((a for a in allies if a["is_me"]), None)
    if me and me["champion_id"] and not groups:
        my_locked = True  # sin acciones (blind/ARAM): el campeón asignado ya es el tuyo

    turns_until_mine = None
    if my_pick_group is not None and current_group is not None and not my_locked:
        turns_until_mine = max(0, my_pick_group - current_group)

    timer = session.get("timer") or {}
    locked_allies = sorted(a["champion_id"] for a in allies if a["champion_id"] and not a["is_me"])
    key_src = f"{me['role'] if me else ''}|{locked_allies}|{sorted(enemy_ids)}|{sorted(ban_ids)}"
    return {
        "my_role": me["role"] if me else "",
        "my_champion_id": me["champion_id"] if me else 0,
        "my_locked": my_locked,
        "my_turn": my_turn and not my_locked,
        "my_ban_pending": my_ban_pending,
        "my_ban_turn": my_ban_turn,
        "turns_until_mine": turns_until_mine,
        "allies": allies,
        "enemy_ids": enemy_ids,
        "ban_ids": sorted(ban_ids),
        "phase": timer.get("phase", ""),
        "seconds_left": round((timer.get("adjustedTimeLeftInPhase") or 0) / 1000),
        "draft_key": hashlib.sha1(key_src.encode()).hexdigest()[:12],
    }


# ---------------------------------------------------------------------------- puntuación

def team_needs(ally_ids: List[int]) -> Dict[str, bool]:
    """Qué le falta al equipo según las clases de Data Dragon de los aliados ya elegidos."""
    dd = get_ddragon()
    types = [dd.damage_type(cid) for cid in ally_ids]
    known = [t for t in types if t]
    ap_carries = [cid for cid, t in zip(ally_ids, types) if t == "ap" and not dd.is_enchanter(cid)]
    has_frontline = any(dd.is_frontline(cid) for cid in ally_ids)
    return {
        "ap": len(known) >= 2 and not ap_carries,
        "ad": len(known) >= 2 and "ad" not in known,
        "tank": len(known) >= 3 and not has_frontline,
    }


def shrink_winrate(winrate: float, games: int, base: float) -> float:
    """Winrate de un matchup acercado al del propio campeón cuando hay pocas partidas (estimación bayesiana)."""
    return (games * winrate + MATCHUP_PRIOR_GAMES * base) / (games + MATCHUP_PRIOR_GAMES)


def blind_risk(matchups: Dict[str, Dict[str, Any]], base: float, common: set) -> Optional[Dict[str, Any]]:
    """
    Cuánto te pueden counterear si eliges antes que tu rival de línea: la media de tus 3 peores matchups
    (en puntos respecto a tu propio winrate) contra los rivales habituales de tu línea que el enemigo
    todavía puede elegir. matchups: rival -> {"winrate": winrate DEL CANDIDATO contra él, "games": n}.
    None si no hay datos suficientes.
    """
    rows, games = [], 0
    for opponent, data in (matchups or {}).items():
        if opponent in common and data.get("games", 0) >= MIN_MATCHUP_GAMES:
            delta = shrink_winrate(data["winrate"], data["games"], base) - base
            rows.append((delta, opponent, round(data["winrate"], 1)))
            games += data["games"]
    if len(rows) < 3:
        return None
    rows.sort()
    worst = rows[:3]
    return {"risk": round(sum(delta for delta, _, _ in worst) / len(worst), 2), "games": games,
            "counters": [{"champion": opp, "winrate": wr} for delta, opp, wr in worst if delta <= HARD_COUNTER_DELTA]}


def score_candidate(name: str, meta: Optional[Dict[str, Any]], matchup: Optional[Dict[str, Any]],
                    needs: Optional[Dict[str, bool]], mastery_points: int = 0, use_mastery: bool = False,
                    history: Optional[Dict[str, int]] = None, blind: Optional[Dict[str, Any]] = None,
                    avg_winrate: Optional[float] = None, opponent_winrate: Optional[float] = None) -> Dict[str, Any]:
    """
    Puntuación de un candidato, sus motivos y el desglose ("breakdown": meta, matchup, blind, team, you).
    matchup: {"opponent": tu rival de línea, "winrate": winrate DEL CANDIDATO contra él (ya centrado en 50%
              y combinando parches), "games": n, "delta2": ventaja normalizada opcional,
              "patches": [{"patch", "winrate", "games"}], "change": {"patch", "points"} o None} o None.
    blind: resultado de blind_risk (solo si aún no sabes contra quién juegas) o None.
    avg_winrate: winrate medio real del tier en Lolalytics (p. ej. ~51.5% en Esmeralda+); si es None usa 50.0.
    opponent_winrate: winrate del rival de línea en el mismo tier (para calcular el WR esperado sin sesgo).
    """
    dd = get_ddragon()
    needs = needs or {}
    reasons: List[str] = []
    parts: Dict[str, float] = {}

    tier_avg = float(avg_winrate) if avg_winrate is not None else 50.0
    niche_anchor = float(avg_winrate) if avg_winrate is not None else LOLALYTICS_AVERAGE

    winrate = meta.get("winrate") if meta else None
    strength = float(winrate) if winrate is not None else tier_avg
    # Lo habitual que es el campeón en este rol (1 = normal): la maestría y tu historial son del campeón,
    # no del rol, así que cuentan menos si casi no se juega aquí (un main de Ahri mid no lo es de Ahri top)
    role_fit = 1.0
    if winrate is not None:
        pickrate = meta.get("pickrate")
        if pickrate is not None and pickrate < NICHE_PICKRATE:
            # Poco elegido: lo juegan sobre todo sus especialistas, así que su winrate se toma con cautela
            strength = niche_anchor + (winrate - niche_anchor) * max(pickrate, 0.0) / NICHE_PICKRATE
            role_fit = max(MIN_ROLE_FIT, pickrate / NICHE_PICKRATE)
            reasons.append(f"pick de nicho ({pickrate}% de pick)")
        meta_edge = strength - tier_avg
        parts["meta"] = meta_edge
    else:
        meta_edge = 0.0
        parts["meta"] = -3.0
        role_fit = MIN_ROLE_FIT
        reasons.append("poco jugado en este rol")

    # Ventaja pura del matchup (sin contar dos veces el WR base ni arrastrar la inflación de Esmeralda+):
    # total = 1.0 * meta_edge + 0.9 * delta ≈ 0.1 * meta_edge + 0.9 * (lane_wr - 50) + const
    opp_edge = (float(opponent_winrate) - tier_avg) if opponent_winrate is not None else 0.0
    expected_wr = max(35.0, min(65.0, 50.0 + meta_edge - opp_edge))
    lane_wr = None
    lane_delta = None
    detail = None
    if matchup and matchup.get("games", 0) >= MIN_MATCHUP_GAMES:
        wr, opponent = round(matchup["winrate"], 1), matchup["opponent"]
        games = matchup["games"]
        lane_wr = shrink_winrate(wr, games, expected_wr)
        raw_d2 = matchup.get("delta2")
        if raw_d2 is not None:
            # delta2 de Lolalytics ya descuenta la inflación del tier y la fuerza base de ambos campeones
            lane_delta = (games * float(raw_d2)) / (games + MATCHUP_PRIOR_GAMES)
        else:
            lane_delta = lane_wr - expected_wr
        parts["matchup"] = lane_delta * MATCHUP_DELTA_WEIGHT
        if wr >= GOOD_MATCHUP:
            reasons.append(f"{wr}% vs {opponent}")
        elif wr <= BAD_MATCHUP:
            reasons.append(f"flojo vs {opponent} ({wr}%)")
        else:
            reasons.append(f"parejo vs {opponent} ({wr}%)")
        change = matchup.get("change")
        if change:   # en el parche actual le va claramente distinto que en los anteriores
            reasons.append(f"{'↑ mejor' if change['points'] > 0 else '↓ peor'} en {change['patch']} "
                           f"({change['points']:+.1f})")
        detail = {"opponent": opponent, "winrate": wr, "games": games, "delta": round(lane_delta, 1),
                  "patches": matchup.get("patches") or [], "change": change}

    # A ciegas: lo que pierdes si el rival te elige un counter
    if blind:
        parts["blind"] = blind["risk"] * BLIND_WEIGHT
        if blind.get("estimated"):
            pass   # aún sin su página de counters: se le supone un riesgo típico, sin motivo visible
        elif blind["risk"] >= SAFE_BLIND_RISK:
            if blind.get("games", SAFE_MIN_GAMES) >= SAFE_MIN_GAMES:
                reasons.append("seguro a ciegas")
        elif blind.get("counters"):
            worst = blind["counters"][0]
            reasons.append(f"fácil de counterear ({worst['champion']} {worst['winrate']}%)")

    damage = dd.damage_type(name)
    team = 0.0
    if needs.get("ap") and damage == "ap" and not dd.is_enchanter(name):
        team += 1.5
        reasons.append("tu equipo no tiene daño AP")
    if needs.get("ad") and damage == "ad":
        team += 1.5
        reasons.append("tu equipo no tiene daño AD")
    if needs.get("tank") and dd.is_frontline(name):
        team += 1.5
        reasons.append("le falta frontline a tu equipo")
    if team:
        parts["team"] = team

    you = 0.0
    if use_mastery and mastery_points:
        you += min(MASTERY_MAX_BONUS, math.log10(mastery_points / 1000.0 + 1.0) * 1.0)
        reasons.insert(0, f"{mastery_points // 1000}k de maestría")

    # Tu winrate real reciente con el campeón (suavizado por muestra para que 5 partidas no saturen el bonus)
    if history and history.get("games", 0) >= HISTORY_MIN_GAMES:
        games, wr = history["games"], round(100.0 * history["wins"] / history["games"])
        shrunk_edge = (wr - 50.0) * (games / (games + 10.0))
        you += max(-HISTORY_MAX_BONUS, min(HISTORY_MAX_BONUS, shrunk_edge * 0.15))
        if wr >= 55:
            reasons.insert(0, f"{wr}% en tus últimas {games}")
        elif wr <= 45:
            reasons.insert(0, f"solo {wr}% en tus últimas {games}")
        else:
            reasons.append(f"{wr}% en tus últimas {games}")
    if you:
        comfort_mult = 1.0
        if you > 0 and lane_delta is not None and lane_delta < HARD_COUNTER_THRESHOLD:
            # Contra un hard counter severo, la comodidad con el main se amortigua para no tapar el counter
            comfort_mult = max(0.35, 1.0 + (lane_delta - HARD_COUNTER_THRESHOLD) * 0.15)
        parts["you"] = you * role_fit * comfort_mult

    return {
        "champion": name,
        "slug": slugify_champion(name),
        "score": round(sum(parts.values()), 2),
        "winrate": winrate,
        "tier": meta.get("tier") if meta else None,
        "reasons": reasons,
        "history": history if history and history.get("games") else None,
        "breakdown": {k: round(v, 1) for k, v in parts.items() if abs(v) >= 0.05},
        "lane_wr": round(lane_wr, 1) if lane_wr is not None else None,
        "lane_delta": round(lane_delta, 1) if lane_delta is not None else None,
        # El matchup contra tu rival de línea con lo de cada parche (para comparar en la tarjeta y la IA)
        "matchup": detail,
        "blind_risk": blind["risk"] if blind and not blind.get("estimated") else None,
    }


def _patch_key(patch: str) -> Tuple[int, ...]:
    try:
        return tuple(int(part) for part in str(patch).split("."))
    except ValueError:
        return (0,)


def patches_in(pages: List[Dict[str, Dict[str, Any]]]) -> List[str]:
    """Parches con datos en estas páginas de matchups (rival -> datos), del más nuevo al más viejo."""
    seen = set()
    for page in pages:
        for data in (page or {}).values():
            seen.update(p["patch"] for p in data.get("patches") or [] if p.get("patch"))
    return sorted(seen, key=_patch_key, reverse=True)


def find_lane_opponent(enemy_names: List[str], role: str,
                       lane_pickrate: Callable[[str, str], float]) -> Optional[Dict[str, Any]]:
    """
    Tu rival de línea entre los rivales ya elegidos. En la selección el cliente no da sus posiciones:
    se deducen por pickrate (como en el veredicto del draft), así que siempre es "probable".
    """
    team = [{"champion_name": name} for name in enemy_names if name]
    if not team or not role:
        return None
    infer_team_positions(team, lane_pickrate, key="position")
    rival = next((p for p in team if p.get("position") == role), None)
    if not rival or lane_pickrate(rival["champion_name"], role) < MIN_LANE_PICKRATE:
        return None   # nadie del equipo rival se juega de verdad en tu línea: aún no eligió
    return {"champion": rival["champion_name"], "inferred": True}


def summarize_history(matches_data: Any, champion_name: Callable[[int], Optional[str]]) -> Dict[str, Dict[str, int]]:
    """Campeón -> {"games", "wins"} en tus partidas recientes de la Grieta (excluyendo remakes < 5 min)."""
    games = (((matches_data or {}).get("games") or {}).get("games") or []) if isinstance(matches_data, dict) else []
    out: Dict[str, Dict[str, int]] = {}
    for g in games:
        if g.get("mapId") not in (None, 11) or (g.get("queueId") is not None and g.get("queueId") not in SR_QUEUES):
            continue
        duration = g.get("gameDuration")
        if duration is not None and duration < REMAKE_MAX_DURATION:
            continue
        p = (g.get("participants") or [{}])[0]
        name = champion_name(p.get("championId") or 0)
        if not name:
            continue
        entry = out.setdefault(name, {"games": 0, "wins": 0})
        entry["games"] += 1
        entry["wins"] += int(bool((p.get("stats") or {}).get("win")))
    return out


def score_ban(name: str, meta: Optional[Dict[str, Any]], pool_matchups: Dict[str, Dict[str, Any]],
              avg_winrate: float = 50.0) -> Dict[str, Any]:
    """
    Puntuación de un baneo: lo fuerte que es en tu línea (meta) y cuánto les gana a tus mains.
    pool_matchups: tu main -> {rival: {"winrate": winrate DE tu main contra ese rival, "games": n}}.
    """
    reasons: List[str] = []
    score = 0.0
    winrate = meta.get("winrate") if meta else None
    if winrate is not None:
        score += winrate - avg_winrate
        if winrate >= avg_winrate + 1.5:
            reasons.append(f"{winrate}% WR en tu línea")
    if meta and (meta.get("banrate") or 0) >= 10:
        reasons.append(f"{meta['banrate']}% de baneo")
    threats = []
    for main, matchups in pool_matchups.items():
        data = (matchups or {}).get(name)
        if data and data.get("games", 0) >= MIN_MATCHUP_GAMES:
            threats.append((round(data["winrate"], 1), main))
    if threats:
        score += sum(avg_winrate - wr for wr, _ in threats) * 1.2
        wr, main = min(threats)
        if wr <= avg_winrate - 1.5:
            reasons.insert(0, f"tu {main} tiene {wr}% contra él")
    return {"champion": name, "slug": slugify_champion(name),
            "score": round(score, 2), "winrate": winrate, "tier": meta.get("tier") if meta else None,
            "reasons": reasons}


def global_bans(overall: Dict[str, Any], lane_tiers: Dict[str, Dict[str, Any]],
                skip: Callable[[str], bool]) -> Dict[str, List[Dict[str, Any]]]:
    """
    Baneos fuera de tu línea: los más baneados en general y los de winrate absurdo en alguna línea
    (muy por encima de la media y con pickrate suficiente). skip(nombre) descarta lo no baneable.
    """
    def entry(c: Dict[str, Any], lane: Optional[str], reasons: List[str]) -> Dict[str, Any]:
        name = c["name"]
        return {"champion": name, "slug": slugify_champion(name),
                "tier": c.get("tier"), "winrate": c.get("winrate"), "banrate": c.get("banrate"),
                "lane_name": ROLE_NAMES.get(lane or "", ""), "reasons": reasons}

    banned = []
    for c in sorted(overall.get("champions", []), key=lambda c: -(c.get("banrate") or 0)):
        if len(banned) >= GLOBAL_BAN_SIZE or (c.get("banrate") or 0) < MOST_BANNED_MIN:
            break
        if not skip(c["name"]):
            banned.append(entry(c, c.get("lane"), [f"{c['banrate']}% de baneo", f"{c.get('winrate')}% WR"]))

    shown = {b["champion"] for b in banned}
    best: Dict[str, tuple] = {}   # campeón -> (ventaja sobre la media, datos, línea)
    for lane, tier in lane_tiers.items():
        average = tier.get("average_winrate") or 50.0
        for c in tier.get("champions", []):
            if (c.get("pickrate") or 0) < OP_MIN_PICKRATE or c.get("winrate") is None:
                continue
            edge = c["winrate"] - average
            if edge >= OP_WINRATE_MARGIN and edge > best.get(c["name"], (-99,))[0]:
                best[c["name"]] = (edge, c, lane)
    op = []
    for name, (edge, c, lane) in sorted(best.items(), key=lambda kv: -kv[1][0]):
        if len(op) >= GLOBAL_BAN_SIZE:
            break
        if name not in shown and not skip(name):
            op.append(entry(c, lane, [f"{c['winrate']}% WR en {ROLE_NAMES.get(lane, lane)} (+{edge:.1f} sobre la media)",
                                      f"{c.get('pickrate')}% de pick"]))
    return {"most_banned": banned, "op": op}


# ------------------------------------------------------------------------------ asesor

class PickAdvisor:
    def __init__(self, lcu, lolalytics):
        self.lcu = lcu
        self.lolalytics = lolalytics
        self._history_cache = None   # (momento, datos)
        self._failed: Dict[Tuple[str, Optional[str]], float] = {}
        self._prefetching = set()
        self._prefetch_lock = threading.Lock()
        self._prefetch_pool = ThreadPoolExecutor(max_workers=PREFETCH_WORKERS, thread_name_prefix="lolalytics")

    def _history(self) -> Dict[str, Dict[str, int]]:
        """Tu winrate reciente por campeón (historial del cliente, sin API key); se reutiliza unos minutos."""
        if self._history_cache and time.time() - self._history_cache[0] < HISTORY_TTL:
            return self._history_cache[1]
        data: Dict[str, Dict[str, int]] = {}
        try:
            me = self.lcu.request("GET", "/lol-summoner/v1/current-summoner") or {}
            puuid = me.get("puuid")
            if puuid:
                games = []
                for start in range(0, HISTORY_GAMES, 20):   # el cliente devuelve como mucho 20 por página
                    page = self.lcu.request("GET", f"/lol-match-history/v1/products/lol/{puuid}/matches"
                                                   f"?begIndex={start}&endIndex={start + 20}")
                    chunk = ((page or {}).get("games") or {}).get("games") or []
                    games += chunk
                    if len(chunk) < 20:
                        break
                data = summarize_history({"games": {"games": games}}, get_ddragon().champion_name)
        except Exception as e:
            log.warning("No se pudo leer tu historial para el asesor de picks: %s", e)
        self._history_cache = (time.time(), data)
        return data

    def _bans(self, role: str, tier: Dict[str, Any], mastery: Dict[int, int], allowed: Callable[[int], bool],
              hovers: Dict[int, Any]) -> List[Dict[str, Any]]:
        """Los 3 mejores baneos: fuertes en tu línea y/o que les ganan a tus mains."""
        dd = get_ddragon()
        meta_by_name = {c["name"]: c for c in tier.get("champions", [])}
        mains = [dd.champion_name(cid) for cid, _ in sorted(mastery.items(), key=lambda kv: -kv[1])]
        mains = [m for m in mains if m in meta_by_name][:BAN_POOL_MAINS] or [m for m in mains if m][:BAN_POOL_MAINS]

        def fetch(main):
            return main, self._counters(main, role)
        pool_matchups = {}
        if mains:
            with ThreadPoolExecutor(max_workers=3) as pool:
                pool_matchups = dict(pool.map(fetch, mains))

        names = {c["name"] for c in sorted(tier.get("champions", []), key=lambda c: c.get("rank") or 999)[:META_CANDIDATES]}
        for matchups in pool_matchups.values():
            names.update(n for n, d in matchups.items()
                         if d.get("games", 0) >= MIN_MATCHUP_GAMES and d.get("winrate", 50) < 48.5)
        avg_wr = tier.get("average_winrate") or 50.0
        bans = []
        for name in names:
            cid = dd.champion_id(name)
            if not cid or not allowed(cid) or cid in hovers:   # nunca sugerir banear lo que mira un aliado
                continue
            bans.append(score_ban(name, meta_by_name.get(name), pool_matchups, avg_winrate=avg_wr))
        bans.sort(key=lambda b: b["score"], reverse=True)
        return bans[:BAN_LIST_SIZE]

    def _global_bans(self, allowed: Callable[[int], bool], hovers: Dict[int, Any],
                     exclude: set) -> Dict[str, List[Dict[str, Any]]]:
        """Más baneados y winrate absurdo en todas las líneas (tier lists de Lolalytics, cacheadas)."""
        dd = get_ddragon()

        def skip(name: str) -> bool:
            cid = dd.champion_id(name)
            return name in exclude or not cid or not allowed(cid) or cid in hovers

        def fetch(lane):
            try:
                return lane, self.lolalytics.get_tierlist(lane)
            except Exception as e:
                log.warning("Sin tier list de %s para los baneos: %s", lane, e)
                return lane, {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            tiers = dict(pool.map(fetch, ("all",) + ALL_LANES))
        overall = tiers.pop("all", {}) or {}
        return global_bans(overall, {l: t for l, t in tiers.items() if t}, skip)

    def _pickable_ids(self) -> Optional[set]:
        ids = self.lcu.request("GET", "/lol-champ-select/v1/pickable-champion-ids")
        return set(ids) if isinstance(ids, list) and ids else None

    def _mastery(self) -> Dict[int, int]:
        data = self.lcu.request("GET", "/lol-champion-mastery/v1/local-player/champion-mastery") or []
        return {m["championId"]: m.get("championPoints", 0) for m in data if isinstance(m, dict) and m.get("championId")}

    def _counters(self, champion: str, lane: Optional[str]) -> Dict[str, Dict[str, Any]]:
        """
        Matchups de un campeón en una línea combinando el parche actual con los anteriores (Lolalytics,
        cacheado): rival -> {"winrate" del campeón, "games", "patches", "change"}.
        {} si no hay datos; un fallo no se reintenta en unos minutos (el asesor se consulta cada pocos segundos).
        """
        key = (champion, lane)
        if time.time() - self._failed.get(key, 0) < FAILED_FETCH_TTL:
            return {}
        try:
            return self.lolalytics.get_champion_matchups(champion, lane).get("matchups") or {}
        except Exception as e:
            self._failed[key] = time.time()
            log.warning("Sin counters de %s (%s): %s", champion, lane or "general", e)
            return {}

    def _counters_async(self, champion: str, lane: Optional[str]) -> Optional[Dict[str, Dict[str, Any]]]:
        """
        Como _counters, pero sin esperar a Lolalytics: lo que ya está en caché, o None mientras se descarga
        en segundo plano. El asesor se consulta cada pocos segundos, así que los datos aparecen enseguida
        sin bloquear la tarjeta (y sin ráfagas de descargas, que Lolalytics frena).
        """
        peek = getattr(self.lolalytics, "cached_champion_matchups", None)
        if peek is None:
            return self._counters(champion, lane)   # cliente sin caché consultable: descarga directa
        cached = peek(champion, lane)
        if cached is not None:
            return cached.get("matchups") or {}
        key = (champion, lane)
        if time.time() - self._failed.get(key, 0) < FAILED_FETCH_TTL:
            return {}
        with self._prefetch_lock:
            if key not in self._prefetching:
                self._prefetching.add(key)
                self._prefetch_pool.submit(self._prefetch, champion, lane)
        return None

    def _prefetch(self, champion: str, lane: Optional[str]) -> None:
        try:
            self._counters(champion, lane)
        finally:
            with self._prefetch_lock:
                self._prefetching.discard((champion, lane))

    def _lane_pickrates(self, role: str, role_tier: Dict[str, Any]) -> Callable[[str, str], float]:
        """lane_pickrate(campeón, línea): % de pick en cada línea (para deducir dónde juega cada rival)."""
        def fetch(lane):
            if lane == role:
                return lane, role_tier
            try:
                return lane, self.lolalytics.get_tierlist(lane)
            except Exception as e:
                log.warning("Sin tier list de %s para deducir posiciones: %s", lane, e)
                return lane, {}
        with ThreadPoolExecutor(max_workers=5) as pool:
            tiers = dict(pool.map(fetch, ALL_LANES))
        rates = {lane: {c["name"]: c.get("pickrate") or 0.0 for c in (t or {}).get("champions", [])}
                 for lane, t in tiers.items()}
        return lambda champion, lane: rates.get(lane, {}).get(champion, 0.0)

    def _blind_risks(self, names: List[str], role: str, meta_by_name: Dict[str, Any], common: set,
                     pages: Optional[List[Dict[str, Any]]] = None) -> Tuple[Dict[str, Optional[Dict[str, Any]]], bool]:
        """
        Riesgo a ciegas de cada candidato (su página de counters en tu línea) y si faltan páginas
        que todavía se están descargando. pages: si se pasa, se le añaden las páginas usadas.
        """
        risks, pending = {}, False
        for name in names:
            page = self._counters_async(name, role)
            if page is None:
                pending = True
                continue
            if pages is not None:
                pages.append(page)
            meta = meta_by_name.get(name) or {}
            base = meta.get("winrate")
            if base is None:   # sin datos en el tier list: su winrate medio en los matchups de la página
                games = sum(d.get("games", 0) for d in page.values())
                base = sum(d["winrate"] * d.get("games", 0) for d in page.values()) / games if games else 50.0
            risks[name] = blind_risk(page, base, common - {name})
        return risks, pending

    def analyze(self, session: Dict[str, Any]) -> Dict[str, Any]:
        dd = get_ddragon()
        state = parse_draft(session, dd.champion_name)
        role = state["my_role"]
        if not role:
            return {**state, "status": "no_role",
                    "message": "Sin rol asignado (normal a ciegas o ARAM): el asesor de picks funciona en el draft."}

        taken = set(state["ban_ids"]) | set(state["enemy_ids"]) | {a["champion_id"] for a in state["allies"] if a["champion_id"]}
        pickable = self._pickable_ids()
        # Siempre se excluye lo baneado/elegido, aunque el cliente lo incluya entre los disponibles
        allowed = lambda cid: cid not in taken and (pickable is None or cid in pickable)
        hovers = {a["hover_id"]: a for a in state["allies"] if a["hover_id"] and not a["is_me"] and not a["champion_id"]}

        tier = self.lolalytics.get_tierlist(role)
        tier_avg = tier.get("average_winrate")
        meta_by_name = {c["name"]: c for c in tier.get("champions", [])}
        enemy_names = [dd.champion_name(cid) for cid in state["enemy_ids"] if dd.champion_name(cid)]
        ally_ids = [a["champion_id"] for a in state["allies"] if a["champion_id"] and not a["is_me"]]
        needs = team_needs(ally_ids)
        mastery = self._mastery()
        history = self._history()

        # Tu rival de línea (si ya eligió) y su página de counters en TU línea
        lane_opponent = find_lane_opponent(enemy_names, role, self._lane_pickrates(role, tier))
        opponent_wr = (meta_by_name.get(lane_opponent["champion"]) or {}).get("winrate") if lane_opponent else None
        opponent_page = self._counters_async(lane_opponent["champion"], role) if lane_opponent else {}
        lane_pending = opponent_page is None
        opponent_page = opponent_page or {}

        def lane_matchup(name: str) -> Optional[Dict[str, Any]]:
            data = opponent_page.get(name)
            if not lane_opponent or not data:
                return None
            # La página es la del rival: descontamos la inflación de Esmeralda+ (avg_winrate vs 50%) al invertirla
            mine = flip(data, avg_winrate=tier_avg if tier_avg is not None else 50.0)
            out = {"opponent": lane_opponent["champion"], "winrate": mine["winrate"],
                   "games": mine.get("games", 0), "patches": mine.get("patches") or [],
                   "change": mine.get("change")}
            if mine.get("delta2") is not None:
                out["delta2"] = mine["delta2"]
            return out

        def build(name: str, cid: int, use_mastery: bool, blind: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
            entry = score_candidate(name, meta_by_name.get(name), lane_matchup(name), needs,
                                    mastery.get(cid, 0) if use_mastery else 0, use_mastery,
                                    history.get(name) if use_mastery else None, blind,
                                    avg_winrate=tier_avg, opponent_winrate=opponent_wr)
            entry["mastery"] = mastery.get(cid, 0)
            if cid in hovers:
                entry["reasons"].append("lo está mirando un aliado")
            return entry

        meta_ids = []
        for c in sorted(tier.get("champions", []), key=lambda c: c.get("rank") or 999)[:META_CANDIDATES]:
            cid = dd.champion_id(c["name"])
            if cid and allowed(cid):
                meta_ids.append((c["name"], cid))
        pool_ids = []
        for cid, _ in sorted(mastery.items(), key=lambda kv: -kv[1])[:POOL_CANDIDATES]:
            name = dd.champion_name(cid)
            if name and allowed(cid):
                pool_ids.append((name, cid))

        def ranked(ids, use_mastery, blind_for=lambda name: None):
            entries = [build(name, cid, use_mastery, blind_for(name)) for name, cid in ids]
            return sorted(entries, key=lambda e: e["score"], reverse=True)

        meta_list, pool_list = ranked(meta_ids, False), ranked(pool_ids, True)

        used_pages = [opponent_page]   # páginas de matchups usadas (para decir de qué parches son los datos)
        blind_lookup: Callable[[str], Optional[Dict[str, Any]]] = lambda name: None
        if lane_opponent:
            # Counters de tu rival: los que mejor le ganan en tu línea (y puedes elegir)
            lane_mode, lane_list = "counter", []
            for name, data in opponent_page.items():
                cid = dd.champion_id(name)
                if data.get("games", 0) >= COUNTER_MIN_GAMES and cid and allowed(cid):
                    lane_list.append(build(name, cid, False))
            lane_list.sort(key=lambda e: (e["lane_wr"] or 0, e["score"]), reverse=True)
        else:
            # A ciegas: lo que te puede counterear el rival que aún no eligió, para los mejores candidatos
            lane_mode = "blind"
            taken_names = {dd.champion_name(cid) for cid in taken}
            common = {c["name"] for c in tier.get("champions", [])
                      if (c.get("pickrate") or 0) >= COMMON_PICKRATE and c["name"] not in taken_names}
            names = list(dict.fromkeys([e["champion"] for e in meta_list[:BLIND_META_CANDIDATES]] +
                                       [e["champion"] for e in pool_list[:BLIND_POOL_CANDIDATES]]))
            risks, lane_pending = self._blind_risks(names, role, meta_by_name, common, used_pages)
            # Los que aún no tienen datos (o quedan fuera de los mejores) cargan con un riesgo típico:
            # así no salen favorecidos solo por faltar su página
            known = sorted(r["risk"] for r in risks.values() if r)
            typical = known[len(known) // 2] if known else None

            def blind_for(name: str) -> Optional[Dict[str, Any]]:
                if risks.get(name):
                    return risks[name]
                return {"risk": typical, "counters": [], "estimated": True} if typical is not None else None
            blind_lookup = blind_for
            meta_list, pool_list = ranked(meta_ids, False, blind_for), ranked(pool_ids, True, blind_for)
            by_name = {e["champion"]: e for e in meta_list}
            by_name.update({e["champion"]: e for e in pool_list})   # la del pool trae tu experiencia
            lane_list = [by_name[n] for n in names if risks.get(n) and n in by_name]
            # Fuerza en el meta corregida por lo counteable que es
            lane_list.sort(key=lambda e: e["breakdown"].get("meta", 0.0) + e["blind_risk"], reverse=True)

        # La mejor opción equilibrada: compara a TODOS los finalistas en igualdad de condiciones (con tu experiencia
        # real si tienes maestría/historial con ese campeón, no solo si estaba en el top 20 de maestría)
        best = None
        seen_best: set = set()
        for entry in meta_list[:LIST_SIZE] + lane_list[:LIST_SIZE] + pool_list[:LIST_SIZE]:
            name = entry["champion"]
            if name in seen_best:
                continue
            seen_best.add(name)
            cid = dd.champion_id(name)
            fair = build(name, cid, True, blind_lookup(name)) if cid else entry
            if best is None or fair["score"] > best["score"]:
                best = fair

        # Enfoques tácticos separados (1v1 / blind, sinergia 2v2 o equipo, anti-comp rival) sin mezclar probabilidades
        angles = build_pick_angles(
            role=role,
            lane_mode=lane_mode,
            lane_opponent=lane_opponent,
            allies=state["allies"],
            enemies=enemy_names,
            needs=needs,
            lane_list=lane_list,
            candidates=meta_list + lane_list + pool_list,
            dd=dd,
        )

        bans = self._bans(role, tier, mastery, allowed, hovers) if state["my_ban_pending"] else []
        if state["my_ban_pending"]:
            ban_global = self._global_bans(allowed, hovers, {b["champion"] for b in bans})
        else:
            ban_global = {"most_banned": [], "op": []}

        return {
            **state,
            "status": "ok",
            "role_name": ROLE_NAMES.get(role, role),
            "enemies": enemy_names,
            "allies_picked": [dd.champion_name(cid) for cid in ally_ids],
            "bans": [dd.champion_name(cid) for cid in state["ban_ids"] if dd.champion_name(cid)],
            "needs": needs,
            "lane_opponent": lane_opponent,
            "lane_mode": lane_mode,
            "lane_pending": lane_pending,   # aún se descargan datos de la tercera columna
            # Parches combinados en los matchups (el actual primero), p. ej. ["16.24", "16.23", "16.22"]
            "data_patches": patches_in(used_pages),
            "meta": meta_list[:LIST_SIZE],
            "lane": lane_list[:LIST_SIZE],
            "pool": pool_list[:LIST_SIZE],
            "best": best,
            "angles": angles,
            "ban_suggestions": bans,
            "ban_global": ban_global,
            # Momento de pedir la IA sola: tu turno (con el draft más completo posible), sin haber fijado
            # (si aún faltan los datos de tu rival de línea, espera unos segundos a que lleguen)
            "auto_ai": state["my_turn"] and not lane_pending,
        }
