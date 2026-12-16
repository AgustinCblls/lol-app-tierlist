"""
Balance competitivo entre equipos: probabilidad de victoria estimada, perfil de daño y jugadores clave.
Funciones puras sobre los perfiles que genera ScoutService.
"""
from typing import Any, Dict, List, Optional

from ddragon import get_ddragon


def calculate_team_balance(allies: List[Dict[str, Any]], enemies: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Calcula el balance competitivo y predicción de victoria entre ambos equipos:
    - Probabilidad de victoria estimada (% Aliados vs % Enemigos)
    - Winrate promedio y rango medio por bando
    - Perfil y balance de daño (AD, AP, Tanque) con alertas tácticas
    - Identificación de MVP Aliado, Mayor Amenaza Rival y Objetivo Vulnerable
    - Veredicto estratégico de partida
    """
    if not allies or not enemies or len(allies) < 1 or len(enemies) < 1:
        return None

    TIER_SCORES = {
        "IRON": 15, "BRONZE": 25, "SILVER": 35, "GOLD": 48,
        "PLATINUM": 60, "EMERALD": 72, "DIAMOND": 85,
        "MASTER": 95, "GRANDMASTER": 100, "CHALLENGER": 105, "UNRANKED": 50
    }

    def score_to_tier_label(score: float) -> str:
        if score >= 101: return "Challenger"
        if score >= 96: return "Grandmaster"
        if score >= 88: return "Master"
        if score >= 78: return "Diamond"
        if score >= 65: return "Emerald"
        if score >= 53: return "Platinum"
        if score >= 40: return "Gold"
        if score >= 30: return "Silver"
        if score >= 20: return "Bronze"
        return "Iron"

    def calc_damage_profile(team_players: List[Dict[str, Any]]) -> Dict[str, Any]:
        ad = 0
        ap = 0
        tank = 0
        total = len(team_players)
        if total == 0:
            return {"ad_pct": 50, "ap_pct": 50, "tank_pct": 0, "summary": "N/A", "alert": None}

        dd = get_ddragon()
        for p in team_players:
            # Clase según Data Dragon (cubre campeones nuevos); si no se conoce, cuenta como AD
            damage = dd.damage_type(p.get("champion_id") or p.get("champion_name"))
            if damage == "tank":
                tank += 1
            elif damage == "ap":
                ap += 1
            else:
                ad += 1

        ad_pct = int(round((ad / total) * 100))
        ap_pct = int(round((ap / total) * 100))
        tank_pct = int(round((tank / total) * 100))

        alert = None
        if ad_pct >= 75:
            summary = "Casi Full Físico (AD)"
            alert = "⚠️ Composición ~80% AD: Compra Botas Blindadas (Tabis) y Armadura temprano."
        elif ap_pct >= 75:
            summary = "Casi Full Mágico (AP)"
            alert = "⚠️ Composición ~80% AP: Compra Botas de Mercurio y Resistencia Mágica temprano."
        elif tank_pct >= 40:
            summary = "Alta Presencia de Tanques"
            alert = "🛡️ Rival con alta Frontline: Prepara penetración (Lord Dominik / Vacío / Liandry)."
        else:
            summary = "Balance Mixto Equilibrado"

        return {
            "ad_pct": ad_pct,
            "ap_pct": ap_pct,
            "tank_pct": tank_pct,
            "summary": summary,
            "alert": alert
        }

    def evaluate_player(p: Dict[str, Any]) -> Dict[str, Any]:
        rank_data = p.get("rank", {})
        tier_str = str(rank_data.get("tier", "UNRANKED")).upper()
        tier_base = TIER_SCORES.get(tier_str, 50.0)

        # Winrate (preferir SoloQ rank wr, o recent_wr)
        wr = rank_data.get("winrate") or p.get("recent_wr") or 50.0
        if wr == 0:
            wr = 50.0
        wr_impact = (wr - 50.0) * 0.9

        # Racha (campos numéricos de scout_puuid; los perfiles sin historial no tienen racha)
        streak_type = p.get("streak_type")
        streak_count = int(p.get("streak_count") or 0)
        is_win_streak = streak_type == "W" and streak_count > 0
        is_loss_streak = streak_type == "L" and streak_count > 0
        streak_impact = 0.0
        if is_win_streak:
            streak_impact = min(streak_count * 2.5, 9.0)
        elif is_loss_streak:
            streak_impact = -min(streak_count * 3.0, 11.0)

        # KDA
        kda = float(p.get("kda_ratio", 2.0) or 2.0)
        kda_impact = min(max((kda - 2.0) * 1.6, -5.0), 5.0)

        # Especialista en su campeón (etiqueta MAIN de player_profile)
        badge_impact = 3.5 if any("main" in str(b).lower() for b in p.get("badges", [])) else 0.0

        total_score = max(10.0, tier_base + wr_impact + streak_impact + kda_impact + badge_impact)

        return {
            "player": p,
            "score": total_score,
            "tier_base": tier_base,
            "wr": wr,
            "kda": kda,
            "is_win_streak": is_win_streak,
            "is_loss_streak": is_loss_streak
        }

    evaluated_allies = [evaluate_player(p) for p in allies]
    evaluated_enemies = [evaluate_player(p) for p in enemies]

    # Solo los jugadores con datos reales (rango o historial) cuentan para medias y jugadores clave.
    # Bots y cuentas sin datos puntúan neutro (50) en la probabilidad.
    def known(evaluated: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [ep for ep in evaluated if ep["player"].get("has_data", True)]

    known_allies, known_enemies = known(evaluated_allies), known(evaluated_enemies)

    def avg(evaluated: List[Dict[str, Any]], key: str, default: float) -> float:
        return sum(ep[key] for ep in evaluated) / len(evaluated) if evaluated else default

    # Métricas Colectivas
    avg_ally_wr = round(avg(known_allies, "wr", 50.0), 1)
    avg_enemy_wr = round(avg(known_enemies, "wr", 50.0), 1)

    avg_ally_kda = round(avg(known_allies, "kda", 2.0), 1)
    avg_enemy_kda = round(avg(known_enemies, "kda", 2.0), 1)

    avg_ally_tier_score = avg(known_allies, "tier_base", 50.0)
    avg_enemy_tier_score = avg(known_enemies, "tier_base", 50.0)

    ally_win_streaks = sum(1 for ep in evaluated_allies if ep["is_win_streak"])
    ally_loss_streaks = sum(1 for ep in evaluated_allies if ep["is_loss_streak"])
    enemy_win_streaks = sum(1 for ep in evaluated_enemies if ep["is_win_streak"])
    enemy_loss_streaks = sum(1 for ep in evaluated_enemies if ep["is_loss_streak"])

    # Puntuación global y probabilidad de victoria
    ally_total_score = sum(ep["score"] for ep in evaluated_allies) / len(evaluated_allies)
    enemy_total_score = sum(ep["score"] for ep in evaluated_enemies) / len(evaluated_enemies)

    diff = ally_total_score - enemy_total_score
    # Proyectar a probabilidad suave (rango competitivo 34% a 66%)
    prob_delta = max(-16.0, min(16.0, diff * 0.75))
    ally_prob = round(50.0 + prob_delta, 1)
    enemy_prob = round(100.0 - ally_prob, 1)

    # Determinar Veredicto Táctico
    if ally_prob >= 56.0:
        verdict_title = f"🌟 Gran Ventaja para Tu Equipo (+{round(ally_prob - 50.0, 1)} pts)"
        verdict_desc = f"Tu escuadra supera al rival en consistencia (Winrate medio {avg_ally_wr}% vs {avg_enemy_wr}%) y cuenta con mejor inercia competitiva."
        verdict_type = "ally_dominant"
    elif ally_prob >= 51.5:
        verdict_title = f"🔵 Ligera Ventaja para Tu Equipo (+{round(ally_prob - 50.0, 1)} pts)"
        verdict_desc = f"Matchup favorable en estadísticas individuales. Mantén la calma en juego temprano y asegura objetivos."
        verdict_type = "ally_favored"
    elif 48.5 <= ally_prob < 51.5:
        verdict_title = "⚖️ Partida Altamente Equilibrada (sin ventaja clara)"
        verdict_desc = "Fuerzas muy parejas entre ambas escuadras. La partida se definirá por la toma del Dragón/Heraldo y escaramuzas de equipo."
        verdict_type = "balanced"
    elif ally_prob <= 44.0:
        verdict_title = f"🔴 Ventaja Estadística para el Rival (+{round(enemy_prob - 50.0, 1)} pts)"
        verdict_desc = f"El equipo enemigo cuenta con mejores indicadores recientes ({avg_enemy_wr}% WR rival). Juega agrupado y castiga sus sobreextensiones."
        verdict_type = "enemy_dominant"
    else:
        verdict_title = f"🟡 Ligera Ventaja Rival (+{round(enemy_prob - 50.0, 1)} pts)"
        verdict_desc = "El rival presenta un rendimiento ligeramente superior. Evita peleas innecesarias antes de alcanzar los picos de objetos."
        verdict_type = "enemy_favored"

    known_total = len(known_allies) + len(known_enemies)
    if known_total < 4:
        verdict_desc += (f" Ojo: solo hay datos de {known_total} de {len(allies) + len(enemies)} jugadores "
                         "(bots o cuentas sin historial), así que la estimación es poco fiable.")

    # Identificar Jugadores Clave (solo entre jugadores con datos)
    def key_player(evaluated: List[Dict[str, Any]], default_name: str, default_streak: str) -> Optional[Dict[str, Any]]:
        if not evaluated:
            return None
        best = max(evaluated, key=lambda x: x["score"])
        return {
            "name": best["player"].get("name", default_name),
            "champion": best["player"].get("champion_name", "Campeón"),
            "role": best["player"].get("assigned_position", "").upper() or "LANE",
            "reason": f"{best['wr']}% WR | KDA {best['kda']}:1 | {best['player'].get('streak', default_streak)}"
        }

    ally_mvp_data = key_player(known_allies, "Aliado", "Estable")
    enemy_threat_data = key_player(known_enemies, "Rival", "Peligro")

    # Perfiles de Daño
    ally_damage = calc_damage_profile(allies)
    enemy_damage = calc_damage_profile(enemies)

    return {
        "ally_win_prob": ally_prob,
        "enemy_win_prob": enemy_prob,
        "verdict_title": verdict_title,
        "verdict_desc": verdict_desc,
        "verdict_type": verdict_type,
        "allies_stats": {
            "avg_winrate": avg_ally_wr,
            "avg_tier": score_to_tier_label(avg_ally_tier_score),
            "avg_kda": avg_ally_kda,
            "streaks_win": ally_win_streaks,
            "streaks_loss": ally_loss_streaks,
            "damage_profile": ally_damage
        },
        "enemies_stats": {
            "avg_winrate": avg_enemy_wr,
            "avg_tier": score_to_tier_label(avg_enemy_tier_score),
            "avg_kda": avg_enemy_kda,
            "streaks_win": enemy_win_streaks,
            "streaks_loss": enemy_loss_streaks,
            "damage_profile": enemy_damage
        },
        "known_players": {"allies": len(known_allies), "enemies": len(known_enemies)},
        "key_players": {
            "ally_mvp": ally_mvp_data,
            "enemy_threat": enemy_threat_data
        }
    }
