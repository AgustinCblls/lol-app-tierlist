"""
Asesor de picks para la selección de campeones (draft de ranked).

Calcula en local, al instante, dos listas de campeones que puedes elegir ahora mismo:
- "meta": los mejores de tu rol según Lolalytics, con su ventaja contra los rivales ya elegidos
  y lo que le falta a tu equipo (daño AP/AD, frontline).
- "pool": tus campeones (maestría), ordenados por esos mismos criterios más tu experiencia con ellos.
La IA (game_plan.GamePlanService.suggest_picks) solo afina y explica a partir de estas listas, así que
siempre hay una recomendación aunque la IA tarde o no esté configurada.
"""
import math
import time
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from ddragon import get_ddragon
from roles import normalize_lane

log = logging.getLogger(__name__)

META_CANDIDATES = 30        # mejores del meta de tu rol que se consideran
POOL_CANDIDATES = 20        # campeones con más maestría que se consideran
LIST_SIZE = 5
MIN_MATCHUP_GAMES = 50      # por debajo, el winrate de un matchup es ruido
BAN_LIST_SIZE = 3
BAN_POOL_MAINS = 3          # campeones de tu pool cuyos counters se miran para banear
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
    return {
        "ap": len(known) >= 2 and "ap" not in known,
        "ad": len(known) >= 2 and "ad" not in known,
        "tank": len(known) >= 3 and "tank" not in known,
    }


def score_candidate(name: str, meta: Optional[Dict[str, Any]], enemy_matchups: Dict[str, Dict[str, Any]],
                    needs: Dict[str, bool], mastery_points: int = 0, use_mastery: bool = False,
                    history: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """
    Puntuación de un candidato y sus motivos.
    enemy_matchups: rival -> {campeón: {"winrate": winrate DEL RIVAL contra ese campeón, "games": n}}.
    """
    dd = get_ddragon()
    reasons: List[str] = []
    score = 0.0

    winrate = meta.get("winrate") if meta else None
    if winrate is not None:
        score += (winrate - 50.0)
    elif use_mastery:
        score -= 3.0
        reasons.append("poco jugado en este rol")

    advantages = []
    for enemy, matchups in enemy_matchups.items():
        data = (matchups or {}).get(name)
        if data and data.get("games", 0) >= MIN_MATCHUP_GAMES:
            advantages.append((round(100.0 - data["winrate"], 1), enemy))
    if advantages:
        score += sum(adv - 50.0 for adv, _ in advantages) * 0.8
        best = max(advantages)
        worst = min(advantages)
        if best[0] >= 51.5:
            reasons.append(f"{best[0]}% vs {best[1]}")
        if worst[0] <= 48 and worst != best:
            reasons.append(f"flojo vs {worst[1]} ({worst[0]}%)")

    damage = dd.damage_type(name)
    if needs.get("ap") and damage == "ap":
        score += 1.5
        reasons.append("tu equipo no tiene daño AP")
    if needs.get("ad") and damage == "ad":
        score += 1.5
        reasons.append("tu equipo no tiene daño AD")
    if needs.get("tank") and damage == "tank":
        score += 1.5
        reasons.append("le falta frontline a tu equipo")

    if use_mastery and mastery_points:
        score += min(4.0, math.log10(mastery_points / 1000.0 + 1.0) * 1.6)
        reasons.insert(0, f"{mastery_points // 1000}k de maestría")

    # Tu winrate real reciente con el campeón (cuenta más que la maestría cuando hay partidas suficientes)
    if history and history.get("games", 0) >= HISTORY_MIN_GAMES:
        games, wr = history["games"], round(100.0 * history["wins"] / history["games"])
        score += max(-3.0, min(3.0, (wr - 50) * 0.15))
        if wr >= 55:
            reasons.insert(0, f"{wr}% en tus últimas {games}")
        elif wr <= 45:
            reasons.insert(0, f"solo {wr}% en tus últimas {games}")
        else:
            reasons.append(f"{wr}% en tus últimas {games}")

    return {
        "champion": name,
        "slug": "".join(ch for ch in name.lower() if ch.isalnum()),
        "score": round(score, 2),
        "winrate": winrate,
        "tier": meta.get("tier") if meta else None,
        "reasons": reasons,
        "history": history if history and history.get("games") else None,
    }


def summarize_history(matches_data: Any, champion_name: Callable[[int], Optional[str]]) -> Dict[str, Dict[str, int]]:
    """Campeón -> {"games", "wins"} en tus partidas recientes de la Grieta (historial del cliente)."""
    games = (((matches_data or {}).get("games") or {}).get("games") or []) if isinstance(matches_data, dict) else []
    out: Dict[str, Dict[str, int]] = {}
    for g in games:
        if g.get("mapId") not in (None, 11) or (g.get("queueId") is not None and g.get("queueId") not in SR_QUEUES):
            continue
        p = (g.get("participants") or [{}])[0]
        name = champion_name(p.get("championId") or 0)
        if not name:
            continue
        entry = out.setdefault(name, {"games": 0, "wins": 0})
        entry["games"] += 1
        entry["wins"] += int(bool((p.get("stats") or {}).get("win")))
    return out


def score_ban(name: str, meta: Optional[Dict[str, Any]], pool_matchups: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    Puntuación de un baneo: lo fuerte que es en tu línea (meta) y cuánto les gana a tus mains.
    pool_matchups: tu main -> {rival: {"winrate": winrate DE tu main contra ese rival, "games": n}}.
    """
    reasons: List[str] = []
    score = 0.0
    winrate = meta.get("winrate") if meta else None
    if winrate is not None:
        score += winrate - 50.0
        if winrate >= 51.5:
            reasons.append(f"{winrate}% WR en tu línea")
    if meta and (meta.get("banrate") or 0) >= 10:
        reasons.append(f"{meta['banrate']}% de baneo")
    threats = []
    for main, matchups in pool_matchups.items():
        data = (matchups or {}).get(name)
        if data and data.get("games", 0) >= MIN_MATCHUP_GAMES:
            threats.append((round(data["winrate"], 1), main))
    if threats:
        score += sum(50.0 - wr for wr, _ in threats) * 1.2
        wr, main = min(threats)
        if wr <= 48.5:
            reasons.insert(0, f"tu {main} tiene {wr}% contra él")
    return {"champion": name, "slug": "".join(ch for ch in name.lower() if ch.isalnum()),
            "score": round(score, 2), "winrate": winrate, "tier": meta.get("tier") if meta else None,
            "reasons": reasons}


# ------------------------------------------------------------------------------ asesor

class PickAdvisor:
    def __init__(self, lcu, lolalytics):
        self.lcu = lcu
        self.lolalytics = lolalytics
        self._history_cache = None   # (momento, datos)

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
            try:
                return main, self.lolalytics.get_champion_counters(main, role).get("matchups") or {}
            except Exception as e:
                log.warning("Sin counters de %s para los baneos: %s", main, e)
                return main, {}
        pool_matchups = {}
        if mains:
            with ThreadPoolExecutor(max_workers=3) as pool:
                pool_matchups = dict(pool.map(fetch, mains))

        names = {c["name"] for c in sorted(tier.get("champions", []), key=lambda c: c.get("rank") or 999)[:META_CANDIDATES]}
        for matchups in pool_matchups.values():
            names.update(n for n, d in matchups.items()
                         if d.get("games", 0) >= MIN_MATCHUP_GAMES and d.get("winrate", 50) < 48.5)
        bans = []
        for name in names:
            cid = dd.champion_id(name)
            if not cid or not allowed(cid) or cid in hovers:   # nunca sugerir banear lo que mira un aliado
                continue
            bans.append(score_ban(name, meta_by_name.get(name), pool_matchups))
        bans.sort(key=lambda b: b["score"], reverse=True)
        return bans[:BAN_LIST_SIZE]

    def _pickable_ids(self) -> Optional[set]:
        ids = self.lcu.request("GET", "/lol-champ-select/v1/pickable-champion-ids")
        return set(ids) if isinstance(ids, list) and ids else None

    def _mastery(self) -> Dict[int, int]:
        data = self.lcu.request("GET", "/lol-champion-mastery/v1/local-player/champion-mastery") or []
        return {m["championId"]: m.get("championPoints", 0) for m in data if isinstance(m, dict) and m.get("championId")}

    def _enemy_matchups(self, enemy_names: List[str]) -> Dict[str, Dict[str, Any]]:
        """Counters de cada rival ya elegido (en paralelo; Lolalytics los cachea 6 h)."""
        def fetch(enemy):
            try:
                return enemy, self.lolalytics.get_champion_counters(enemy, None).get("matchups") or {}
            except Exception as e:
                log.warning("Sin datos de counters de %s: %s", enemy, e)
                return enemy, {}
        if not enemy_names:
            return {}
        with ThreadPoolExecutor(max_workers=5) as pool:
            return dict(pool.map(fetch, enemy_names))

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
        meta_by_name = {c["name"]: c for c in tier.get("champions", [])}
        enemy_names = [dd.champion_name(cid) for cid in state["enemy_ids"] if dd.champion_name(cid)]
        matchups = self._enemy_matchups(enemy_names)
        ally_ids = [a["champion_id"] for a in state["allies"] if a["champion_id"] and not a["is_me"]]
        needs = team_needs(ally_ids)

        def decorate(entry: Dict[str, Any], cid: int) -> Dict[str, Any]:
            if cid in hovers:
                entry["reasons"].append("lo está mirando un aliado")
            return entry

        meta_list = []
        for c in sorted(tier.get("champions", []), key=lambda c: c.get("rank") or 999)[:META_CANDIDATES]:
            cid = dd.champion_id(c["name"])
            if cid and allowed(cid):
                meta_list.append(decorate(score_candidate(c["name"], c, matchups, needs), cid))

        mastery = self._mastery()
        history = self._history()
        pool_list = []
        for cid, points in sorted(mastery.items(), key=lambda kv: -kv[1])[:POOL_CANDIDATES]:
            name = dd.champion_name(cid)
            if name and allowed(cid):
                pool_list.append(decorate(score_candidate(name, meta_by_name.get(name), matchups, needs, points, True,
                                                          history.get(name)), cid))
        bans = self._bans(role, tier, mastery, allowed, hovers) if state["my_ban_pending"] else []

        meta_list.sort(key=lambda e: e["score"], reverse=True)
        pool_list.sort(key=lambda e: e["score"], reverse=True)
        return {
            **state,
            "status": "ok",
            "role_name": ROLE_NAMES.get(role, role),
            "enemies": enemy_names,
            "allies_picked": [dd.champion_name(cid) for cid in ally_ids],
            "bans": [dd.champion_name(cid) for cid in state["ban_ids"] if dd.champion_name(cid)],
            "needs": needs,
            "meta": meta_list[:LIST_SIZE],
            "pool": pool_list[:LIST_SIZE],
            "ban_suggestions": bans,
            # Momento de pedir la IA sola: tu turno (con el draft más completo posible), sin haber fijado
            "auto_ai": state["my_turn"],
        }
