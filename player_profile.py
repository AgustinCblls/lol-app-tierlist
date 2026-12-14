"""
Cálculos puros sobre el perfil de un jugador (rango, historial reciente, racha, KDA y etiquetas).
Sin red ni estado: se prueban con datos de ejemplo en tests/.
"""
from typing import Any, Callable, Dict, List, Optional

from roles import resolve_match_lane

UNRANKED = {"tier": "UNRANKED", "division": "", "lp": 0, "wins": 0, "losses": 0, "winrate": 0.0}


def empty_profile(name: str, position: str = "", puuid: str = "") -> Dict[str, Any]:
    """Perfil vacío para jugadores que no se pudieron identificar (sin PUUID o sin datos)."""
    return {
        "name": name,
        "puuid": puuid,
        "assigned_position": position,
        "rank": dict(UNRANKED),
        "recent_wr": 0.0,
        "streak": "N/A",
        "streak_type": None,
        "streak_count": 0,
        "kda_ratio": 0.0,
        "top_champions": [],
        "badges": [],
        # False si no hay rango ni historial: el balance de equipos no lo cuenta como dato real
        "has_data": False,
    }


def _rank_entry(tier: str, division: str, lp: int, wins: int, losses: int) -> Dict[str, Any]:
    total = wins + losses
    return {
        "tier": tier,
        "division": division,
        "lp": lp,
        "wins": wins,
        "losses": losses,
        "winrate": round(wins / total * 100, 1) if total > 0 else 0.0,
    }


def parse_lcu_rank(ranked_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Rango de SoloQ desde /lol-ranked/v1/ranked-stats/{puuid}."""
    soloq = ((ranked_data or {}).get("queueMap") or {}).get("RANKED_SOLO_5x5") or {}
    tier = soloq.get("tier") or "UNRANKED"
    if tier == "UNRANKED":
        return dict(UNRANKED)
    return _rank_entry(tier, soloq.get("division", ""), soloq.get("leaguePoints", 0),
                       soloq.get("wins", 0), soloq.get("losses", 0))


def parse_riot_rank(entries: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Rango de SoloQ desde league-v4 (Riot API)."""
    for entry in entries or []:
        if entry.get("queueType") == "RANKED_SOLO_5x5":
            return _rank_entry(entry.get("tier", "UNRANKED"), entry.get("rank", ""), entry.get("leaguePoints", 0),
                               entry.get("wins", 0), entry.get("losses", 0))
    return dict(UNRANKED)


def find_local_participant(game: Dict[str, Any], puuid: str,
                           fallback_pid: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """
    Localiza al jugador en una partida del LCU (tanto en el resumen de 1 participante como en el
    detalle completo de 10). En el LCU el puuid vive en participantIdentities, no en participants.
    """
    participants = game.get("participants") or []
    if not participants:
        return None
    if puuid:
        ident = next((i for i in game.get("participantIdentities") or []
                      if (i.get("player") or {}).get("puuid") == puuid), None)
        if ident and ident.get("participantId") is not None:
            pid = ident["participantId"]
            match = next((p for p in participants if p.get("participantId") == pid), None)
            if match is not None:
                return match
        direct = next((p for p in participants if p.get("puuid") == puuid), None)
        if direct is not None:
            return direct
    if fallback_pid is not None:
        match = next((p for p in participants if p.get("participantId") == fallback_pid), None)
        if match is not None:
            return match
    return participants[0] if len(participants) == 1 else None


def parse_lcu_match_history(matches_data: Optional[Dict[str, Any]],
                            champion_name: Callable[[int], Optional[str]],
                            limit: int = 15) -> List[Dict[str, Any]]:
    """Partidas recientes desde /lol-match-history (participants[0] es el jugador consultado)."""
    games = ((matches_data or {}).get("games") or {}).get("games") or []
    recent = []
    for g in games[:limit]:
        participants = g.get("participants") or []
        if not participants:
            continue
        p = participants[0]
        stats = p.get("stats", {})
        champ_id = p.get("championId", 0)
        recent.append({
            "win": bool(stats.get("win", False)),
            "kills": stats.get("kills", 0),
            "deaths": stats.get("deaths", 0),
            "assists": stats.get("assists", 0),
            "champion_name": champion_name(champ_id) or f"Champ {champ_id}",
            "champion_id": champ_id,
            "role": resolve_match_lane(p) or "",
        })
    return recent


def parse_riot_match(match: Optional[Dict[str, Any]], puuid: str) -> Optional[Dict[str, Any]]:
    """Resumen de una partida de match-v5 para el jugador indicado."""
    for part in ((match or {}).get("info") or {}).get("participants", []):
        if part.get("puuid") == puuid:
            c_id = part.get("championId", 0)
            return {
                "win": bool(part.get("win", False)),
                "kills": part.get("kills", 0),
                "deaths": part.get("deaths", 0),
                "assists": part.get("assists", 0),
                "champion_name": part.get("championName", f"Champ {c_id}"),
                "champion_id": c_id,
                "role": resolve_match_lane(part) or "",
            }
    return None


def summarize_recent_games(recent_games: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Racha actual, winrate y KDA de las últimas 10 partidas, campeones más jugados y etiquetas.

    Las etiquetas solo destacan rendimiento positivo: la app no marca a otros jugadores con
    etiquetas negativas (tilt, "muere mucho"...), en línea con las normas de Riot para apps de terceros.
    La racha negativa sigue disponible como dato numérico (streak_type / streak_count).
    """
    if not recent_games:
        return {"recent_wr": 0.0, "streak": "N/A", "streak_type": None, "streak_count": 0,
                "kda_ratio": 0.0, "top_champions": [], "badges": []}

    first_result = recent_games[0]["win"]
    streak_type = "W" if first_result else "L"
    streak_count = 0
    for g in recent_games:
        if g["win"] != first_result:
            break
        streak_count += 1

    sample = recent_games[:10]
    n = len(sample)
    wins = sum(1 for g in sample if g["win"])
    recent_wr = round(wins / n * 100, 1)
    avg_kills = sum(g["kills"] for g in sample) / n
    avg_deaths = sum(g["deaths"] for g in sample) / n
    avg_assists = sum(g["assists"] for g in sample) / n
    kda_ratio = round((avg_kills + avg_assists) / max(1, avg_deaths), 2)

    champ_counts: Dict[str, Dict[str, int]] = {}
    for g in sample:
        c = champ_counts.setdefault(g["champion_name"], {"games": 0, "wins": 0})
        c["games"] += 1
        c["wins"] += int(g["win"])
    top = sorted(champ_counts.items(), key=lambda x: x[1]["games"], reverse=True)[:3]
    top_champions = [f"{name} ({d['games']}P, {round(d['wins'] / d['games'] * 100, 1)}% WR)" for name, d in top]

    badges = []
    if streak_type == "W" and streak_count >= 3:
        badges.append(f"[!] EN RACHA (+{streak_count} Victorias)")
    if recent_wr >= 70.0:
        badges.append(f"[!] ALTO WINRATE ({recent_wr}% ultimas {n})")
    if kda_ratio >= 3.0:
        badges.append(f"[+] KDA SOLIDO ({kda_ratio}:1)")
    if top and top[0][1]["games"] >= 7:
        badges.append(f"[+] MAIN {top[0][0].upper()}")

    return {
        "recent_wr": recent_wr,
        "streak": f"+{streak_count} W" if streak_type == "W" else f"-{streak_count} L",
        "streak_type": streak_type,
        "streak_count": streak_count,
        "kda_ratio": kda_ratio,
        "top_champions": top_champions,
        "badges": badges,
    }
