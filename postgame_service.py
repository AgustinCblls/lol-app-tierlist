from hashlib import sha256
from typing import Dict, Any, Optional

from lcu_connector import LCUConnector
from lolalytics import slugify_champion
from player_profile import find_local_participant
from profile_service import NON_SR_MODES, NON_SR_QUEUES, QUEUE_NAMES, REMAKE_SECONDS, _hydrate_game
from roles import resolve_match_lane


class PostGameService:
    """
    Servicio de Análisis Post-Partida (Autopsia del Game).
    Evalúa la última partida jugada con los 10 jugadores completos (/games/{gameId}) y asigna
    medallas de rendimiento adaptadas al rol y modo de juego:
    - ¿Qué hiciste bien? (Supervivencia, Farmeo / Visión de Support, Alto P/Kill, KDA)
    - ¿Qué te costó la partida? (Muertes excesivas, desconexión de peleas, déficit de farmeo/visión)
    """
    def __init__(self, lcu_connector: Optional[LCUConnector] = None):
        self.lcu = lcu_connector or LCUConnector()
        self._last_analyzed_game_id: Optional[int] = None
        self._cached_autopsy: Optional[Dict[str, Any]] = None

    def analyze_last_game(self, force: bool = False) -> Dict[str, Any]:
        if not self.lcu.session or not self.lcu.port:
            if not self.lcu.connect():
                return {"status": "disconnected", "message": "Cliente LoL no detectado."}

        me = self.lcu.get_current_summoner()
        if not me or not me.get("puuid"):
            return {"status": "disconnected", "message": "Inicia sesión en el cliente de LoL."}

        puuid = me["puuid"]

        # Consultar la última partida del historial
        endpoint = f"/lol-match-history/v1/products/lol/{puuid}/matches?begIndex=0&endIndex=1"
        data = self.lcu.request("GET", endpoint)
        if not isinstance(data, dict):
            return {"status": "empty", "message": "No se pudo obtener el historial reciente."}

        games = (data.get("games") or {}).get("games") or []
        if not games:
            return {"status": "empty", "message": "No hay partidas recientes registradas."}

        summary_game = games[0]
        game_id = summary_game.get("gameId")

        account_key = sha256(puuid.encode()).hexdigest()
        if (not force and game_id and game_id == self._last_analyzed_game_id and self._cached_autopsy
                and self._cached_autopsy.get("account_key") == account_key):
            return self._cached_autopsy

        fallback_pid = ((summary_game.get("participants") or [{}])[0]).get("participantId")
        g = _hydrate_game(self.lcu, summary_game)
        participants = g.get("participants") or []
        if not participants:
            return {"status": "empty", "message": "Datos de participantes no disponibles."}

        p_local = find_local_participant(g, puuid, fallback_pid=fallback_pid)
        if not p_local:
            return {"status": "empty", "message": "No se encontró tu rendimiento en los datos de la partida."}

        stats = p_local.get("stats") or {}
        win = bool(stats.get("win", False))
        kills = stats.get("kills", 0)
        deaths = stats.get("deaths", 0)
        assists = stats.get("assists", 0)
        kda_ratio = round((kills + assists) / max(1, deaths), 2)

        champ_id = p_local.get("championId", 0)
        champ_name = self.lcu.get_champion_name(champ_id) or f"Campeón {champ_id}"
        champ_slug = slugify_champion(champ_name)

        duration_sec = int(g.get("gameDuration") or 0)
        is_remake = duration_sec < REMAKE_SECONDS
        duration_min = max(1.0, duration_sec / 60.0)
        duration_str = f"{duration_sec // 60}m {duration_sec % 60:02d}s"
        minions = stats.get("totalMinionsKilled", 0) + stats.get("neutralMinionsKilled", 0)
        cs_per_min = round(minions / duration_min, 1)

        team_id = p_local.get("teamId", 100)
        team_members = [p for p in participants if p.get("teamId") == team_id]
        has_team_stats = len(team_members) >= 2
        if has_team_stats:
            team_kills = sum((p.get("stats") or {}).get("kills", 0) for p in team_members)
            team_deaths = sum((p.get("stats") or {}).get("deaths", 0) for p in team_members)
            kill_participation: Optional[int] = (
                min(100, round(((kills + assists) / team_kills) * 100)) if team_kills > 0 else 0
            )
            death_share_pct: Optional[int] = (
                min(100, round((deaths / team_deaths) * 100)) if team_deaths > 0 else 0
            )
        else:
            team_kills = 0
            kill_participation = None
            death_share_pct = None

        damage_dealt = stats.get("totalDamageDealtToChampions", 0)
        gold_earned = stats.get("goldEarned", 0)
        vision_score = stats.get("visionScore", 0)
        vision_per_min = round(vision_score / duration_min, 2)

        queue_id = g.get("queueId", 0)
        game_mode = str(g.get("gameMode") or "").upper()
        queue_name = QUEUE_NAMES.get(queue_id, g.get("gameMode", "Clásica"))
        is_sr = queue_id not in NON_SR_QUEUES and game_mode not in NON_SR_MODES
        lane = resolve_match_lane(p_local) or ""

        strengths = []
        weaknesses = []

        if is_remake:
            verdict_title = "🔄 PARTIDA ANULADA (REMAKE)"
            verdict_summary = (
                "La partida terminó antes del minuto 5 (remake), por lo que no se evalúan medallas ni rendimiento."
            )
        else:
            # 1. Supervivencia
            if deaths <= 2 and duration_min >= 12:
                strengths.append({
                    "badge": "🛡️ Supervivencia S+",
                    "title": f"Solo {deaths} {'muerte' if deaths == 1 else 'muertes'} en toda la partida",
                    "desc": "Excelente control de oleadas y posicionamiento; no regalaste presión ni oro por cazar al rival."
                })
            elif deaths <= 4 and duration_min >= 12:
                strengths.append({
                    "badge": "🛡️ Buena Cautela A",
                    "title": f"{deaths} muertes en {duration_sec // 60} minutos",
                    "desc": "Mantuviste un margen de riesgo controlado en la mayoría de peleas."
                })
            elif deaths >= 7:
                death_title = (
                    f"{deaths} muertes ({death_share_pct}% de las muertes de tu equipo)"
                    if death_share_pct is not None
                    else f"{deaths} muertes en {duration_sec // 60} minutos"
                )
                weaknesses.append({
                    "badge": "⚠️ Riesgo Crítico: Muertes Excesivas",
                    "title": death_title,
                    "desc": "Entregaste demasiado oro y tiempo muerto. Cada muerte en el juego medio/tardío abrió un objetivo para el rival."
                })

            # 2. Recursos / Visión (solo en Grieta del Invocador; adaptado a Support, Jungla y Líneas)
            if is_sr:
                if lane == "support":
                    if vision_per_min >= 1.8 and duration_min >= 12:
                        strengths.append({
                            "badge": "👁️ Control de Visión S+",
                            "title": f"{vision_score} pts de visión ({vision_per_min}/min)",
                            "desc": "Dominaste el mapa con centinelas y limpieza de visión alrededor de objetivos."
                        })
                    elif vision_per_min >= 1.3 and duration_min >= 12:
                        strengths.append({
                            "badge": "👁️ Buena Visión A",
                            "title": f"{vision_score} pts de visión ({vision_per_min}/min)",
                            "desc": "Aporte sólido de visión para acompañar las rotaciones de tu equipo."
                        })
                    elif vision_per_min < 0.7 and duration_min >= 15:
                        weaknesses.append({
                            "badge": "⚠️ Déficit de Visión",
                            "title": f"Solo {vision_score} pts de visión ({vision_per_min}/min)",
                            "desc": "Como Support necesitas preparar visión 45–60s antes de cada Dragón y Barón, y cambiar a Lente del Oráculo al completar la misión."
                        })
                elif lane == "jungle":
                    if cs_per_min >= 7.0:
                        strengths.append({
                            "badge": "🌾 Ritmo de Jungla S+",
                            "title": f"{cs_per_min} CS/min ({minions} monstruos y súbditos)",
                            "desc": "Excelente secuencia de campamentos y generación constante de oro y experiencia."
                        })
                    elif cs_per_min >= 5.8:
                        strengths.append({
                            "badge": "🌾 Buen Ritmo de Jungla A",
                            "title": f"{cs_per_min} CS/min ({minions} totales)",
                            "desc": "Mantuviste un equilibrio sólido entre limpiar campamentos y presionar líneas."
                        })
                    elif cs_per_min < 4.2 and duration_min > 12:
                        weaknesses.append({
                            "badge": "⚠️ Déficit de Farmeo en Jungla",
                            "title": f"{cs_per_min} CS/min ({minions} totales)",
                            "desc": "Dejaste demasiados campamentos sin ciclar. Alterna tus ganks con la limpieza de tus cuadrantes para no quedarte atrás en nivel."
                        })
                else:
                    if cs_per_min >= 8.2:
                        strengths.append({
                            "badge": "🌾 Farmeo Maestro S+",
                            "title": f"{cs_per_min} CS/min ({minions} súbditos totales)",
                            "desc": "Ritmo de farmeo de nivel Master/Challenger. Maximizaste el ingreso de oro continuo."
                        })
                    elif cs_per_min >= 6.8:
                        strengths.append({
                            "badge": "🌾 Buen Ritmo de Recursos A",
                            "title": f"{cs_per_min} CS/min ({minions} súbditos)",
                            "desc": "Consistencia sólida en la recolección de oleadas."
                        })
                    elif cs_per_min < 5.0 and duration_min > 12:
                        weaknesses.append({
                            "badge": "⚠️ Déficit de Farmeo",
                            "title": f"{cs_per_min} CS/min ({minions} súbditos)",
                            "desc": "Perdiste demasiadas oleadas tras la fase de líneas. Recuerda recoger las oleadas laterales antes de agrupar en el carril central."
                        })

            # 3. Participación en Bajas (solo con datos reales de todo el equipo)
            if has_team_stats and kill_participation is not None:
                kp_high = 60 if lane == "support" else 55
                kp_low = 35 if lane == "support" else 30
                if kill_participation >= kp_high and team_kills >= 5:
                    strengths.append({
                        "badge": "⚔️ Presencia Global S+",
                        "title": f"{kill_participation}% de Participación en Bajas",
                        "desc": "Estuviste involucrado en la mayoría de las jugadas decisivas de tu equipo."
                    })
                elif kill_participation < kp_low and team_kills >= 8:
                    weaknesses.append({
                        "badge": "⚠️ Desconexión de Teamfights",
                        "title": f"Solo {kill_participation}% de Participación",
                        "desc": "Estuviste ausente en las peleas clave. Analiza si invertiste demasiado tiempo lejos de los objetivos del equipo."
                    })

            # 4. KDA y Eficiencia
            if kda_ratio >= 4.0 and (kills + assists) >= 4:
                strengths.append({
                    "badge": "👑 Dominio de Combate S",
                    "title": f"{kda_ratio}:1 KDA ({kills}/{deaths}/{assists})",
                    "desc": "Altísima eficiencia de daño y asistencias sin conceder bajas."
                })

            # Veredicto Principal de la Autopsia
            if win:
                verdict_title = "🏆 VICTORIA DESTACADA"
                if strengths:
                    verdict_summary = f"Ganaste liderando con {strengths[0]['badge']}: {strengths[0]['title']}."
                else:
                    verdict_summary = "Victoria sólida y coordinada con tu equipo para cerrar los objetivos."
            else:
                verdict_title = "💀 AUTOPSIA DE LA DERROTA"
                if weaknesses:
                    verdict_summary = f"Punto crítico que inclinó la balanza: {weaknesses[0]['badge']} — {weaknesses[0]['desc']}"
                else:
                    verdict_summary = "La partida se definió por superioridad rival en objetivos o peleas grupales tardías a pesar de un esfuerzo individual balanceado."

        result = {
            "status": "ready",
            "game_id": game_id,
            "account_key": account_key,
            "teammates": [{"champion": self.lcu.get_champion_name(p.get("championId")) or "",
                           **{key: (p.get("stats") or {}).get(key, 0) for key in ("kills", "deaths", "assists")}}
                          for p in team_members if p is not p_local and p.get("championId")],
            "win": win,
            "is_remake": is_remake,
            "lane": lane,
            "queue_name": queue_name,
            "has_team_stats": has_team_stats,
            "champion_name": champ_name,
            "champion_slug": champ_slug,
            "kills": kills,
            "deaths": deaths,
            "assists": assists,
            "kda_ratio": kda_ratio,
            "cs": minions,
            "cs_per_min": cs_per_min,
            "vision_score": vision_score,
            "kill_participation": kill_participation,
            "damage_dealt": damage_dealt,
            "gold_earned": gold_earned,
            "duration_str": duration_str,
            "verdict_title": verdict_title,
            "verdict_summary": verdict_summary,
            "strengths": strengths,
            "weaknesses": weaknesses
        }

        self._last_analyzed_game_id = game_id
        self._cached_autopsy = result
        return result
