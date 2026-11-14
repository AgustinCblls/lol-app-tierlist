import os
import logging
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List, Optional, Tuple

import requests
import urllib3

from cache import TTLCache
from config import get_setting
from ddragon import get_ddragon
from lcu_connector import LCUConnector
from lolalytics import LolalyticsClient
from player_profile import (empty_profile, parse_lcu_match_history, parse_lcu_rank, parse_riot_match,
                            parse_riot_rank, summarize_recent_games)
from riot_api import RiotAPIClient
from roles import normalize_lane
from team_balance import calculate_team_balance

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
log = logging.getLogger(__name__)

LIVE_CLIENT_URL = "https://127.0.0.1:2999/liveclientdata"
IN_GAME_PHASES = ("InProgress", "GameStart", "Reconnect")
# Partidas de Riot API que se descargan por jugador cuando el historial local no tiene datos.
# 10 jugadores x (1 rango + 1 lista + 5 partidas) = 70 peticiones, dentro del límite de 100 cada 2 min
RIOT_MATCHES_PER_PLAYER = 5
SCOUT_WORKERS = 5


class ScoutService:
    """
    Scouting de la partida activa:
    - En Selección de Campeones: aliados visibles (respeta el anonimato del draft de SoloQ) y picks rivales.
    - En Pantalla de Carga / Partida: los 10 jugadores, que el juego ya muestra en ese momento.
    Por jugador: rango SoloQ, racha y winrate recientes, KDA, campeones más jugados y etiquetas positivas.
    """
    def __init__(self, riot_api_key: Optional[str] = None, lcu: Optional[LCUConnector] = None,
                 lolalytics: Optional[LolalyticsClient] = None):
        self.lcu = lcu or LCUConnector()
        self.lolalytics = lolalytics or LolalyticsClient()
        self.api_key = riot_api_key or get_setting("riot_api_key") or os.environ.get("RIOT_API_KEY", "")
        self.riot_api = RiotAPIClient(api_key=self.api_key) if self.api_key else None
        self._platform_ready = False
        self._cached_game_data: Optional[Dict[str, Any]] = None
        self._cached_game_id: Optional[int] = None
        # Perfiles ya analizados: el champ select se refresca a menudo y no hace falta repetir peticiones
        self._profile_cache = TTLCache(ttl_seconds=180, max_entries=100)
        self._live_session = requests.Session()
        self._live_session.verify = False

    # ------------------------------------------------------------ utilidades

    def _ensure_platform(self):
        """Ajusta la región de la Riot API: config.json ("riot_platform") o la región del cliente de LoL."""
        if not self.riot_api or self._platform_ready:
            return
        platform = get_setting("riot_platform") or self.lcu.get_platform_id()
        if platform:
            self.riot_api.set_platform(platform)
            self._platform_ready = True
            log.info("Riot API configurada para la plataforma %s (%s)", self.riot_api.platform, self.riot_api.region)

    def is_in_game_live(self, timeout: float = 0.3) -> bool:
        """True si la Live Client Data API del juego (puerto 2999) responde, es decir, hay una partida en curso."""
        try:
            res = self._live_session.get(f"{LIVE_CLIENT_URL}/activeplayername", timeout=timeout)
            return res.status_code == 200
        except requests.RequestException:
            return False

    def resolve_summoner_puuid(self, name_or_riot_id: str) -> Optional[str]:
        """
        PUUID de un jugador a partir de su Riot ID (GameName#TAG): primero con el LCU local
        y, si no se encuentra y hay API key, con la Riot API.
        """
        if not name_or_riot_id:
            return None
        game_name, _, tag = name_or_riot_id.partition("#")

        if tag:
            res = self.lcu.request("GET", f"/lol-summoner/v1/alias/lookup?gameName={urllib.parse.quote(game_name)}"
                                          f"&tagLine={urllib.parse.quote(tag)}")
            if isinstance(res, dict) and res.get("puuid"):
                return res["puuid"]

        res = self.lcu.request("POST", "/lol-summoner/v1/summoners/by-names", json=[name_or_riot_id])
        if isinstance(res, list) and res and res[0].get("puuid"):
            return res[0]["puuid"]

        for name in dict.fromkeys([name_or_riot_id, game_name]):
            res = self.lcu.request("GET", f"/lol-summoner/v1/summoners?name={urllib.parse.quote(name)}")
            if isinstance(res, dict) and res.get("puuid"):
                return res["puuid"]

        if tag and self.riot_api:
            self._ensure_platform()
            acc = self.riot_api.get_account_by_riot_id(game_name, tag)
            if acc and acc.get("puuid"):
                return acc["puuid"]
        return None

    # --------------------------------------------------------- perfil jugador

    def scout_puuid(self, puuid: str, summoner_name: Optional[str] = None, assigned_position: str = "") -> Dict[str, Any]:
        """Analiza a un jugador por su PUUID con el LCU local, completando con la Riot API si hace falta."""
        cached = self._profile_cache.get(puuid)
        if cached is not None:
            return {**cached, "assigned_position": assigned_position or cached.get("assigned_position", ""),
                    "name": summoner_name or cached["name"]}

        if not summoner_name:
            info = self.lcu.request("GET", f"/lol-summoner/v1/summoners/by-puuid/{puuid}") or {}
            game_name = info.get("gameName") or info.get("displayName")
            if game_name:
                summoner_name = f"{game_name}#{info['tagLine']}" if info.get("tagLine") else game_name

        rank = parse_lcu_rank(self.lcu.request("GET", f"/lol-ranked/v1/ranked-stats/{puuid}"))
        recent_games = parse_lcu_match_history(
            self.lcu.request("GET", f"/lol-match-history/v1/products/lol/{puuid}/matches"),
            self.lcu.get_champion_name)

        if self.riot_api and (rank["tier"] == "UNRANKED" or not recent_games):
            self._ensure_platform()
            if rank["tier"] == "UNRANKED":
                rank = parse_riot_rank(self.riot_api.get_league_entries_by_puuid(puuid))
            if not recent_games:
                for match_id in self.riot_api.get_recent_matches(puuid, count=RIOT_MATCHES_PER_PLAYER) or []:
                    game = parse_riot_match(self.riot_api.get_match_details(match_id), puuid)
                    if game:
                        recent_games.append(game)

        profile = {**empty_profile(summoner_name or "Aliado", assigned_position, puuid),
                   "rank": rank, **summarize_recent_games(recent_games)}
        self._profile_cache.set(puuid, profile)
        return dict(profile)

    def _scout_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """Perfil completo de una entrada de roster (nombre, puuid, posición, campeón, equipo)."""
        name = entry.get("name") or ""
        try:
            puuid = entry.get("puuid") or self.resolve_summoner_puuid(name)
            profile = (self.scout_puuid(puuid, summoner_name=name or None, assigned_position=entry["position"])
                       if puuid else empty_profile(name or "Invocador", entry["position"]))
        except Exception:
            log.exception("Error analizando a %s", name or entry.get("puuid"))
            profile = empty_profile(name or "Invocador", entry["position"])
        profile.update(champion_name=entry["champion_name"], champion_id=entry["champion_id"], is_me=entry["is_me"])
        return profile

    def _scout_roster(self, entries: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Analiza a todos los jugadores en paralelo y los separa en aliados y rivales (manteniendo el orden)."""
        if not entries:
            return [], []
        with ThreadPoolExecutor(max_workers=SCOUT_WORKERS) as pool:
            profiles = list(pool.map(self._scout_entry, entries))
        allies = [p for p, e in zip(profiles, entries) if e["is_ally"]]
        enemies = [p for p, e in zip(profiles, entries) if not e["is_ally"]]
        return allies, enemies

    # -------------------------------------------------------- roster en juego

    def _roster_from_live_client(self, my_puuid: Optional[str]) -> List[Dict[str, Any]]:
        """CAPA 1: Live Client Data API (puerto 2999), disponible en pantalla de carga y en partida."""
        try:
            res = self._live_session.get(f"{LIVE_CLIENT_URL}/playerlist", timeout=0.8)
            raw_players = res.json() if res.status_code == 200 else []
        except (requests.RequestException, ValueError):
            return []
        if not isinstance(raw_players, list) or not raw_players:
            return []

        my_name = ""
        try:
            res_name = self._live_session.get(f"{LIVE_CLIENT_URL}/activeplayername", timeout=0.5)
            if res_name.status_code == 200:
                my_name = res_name.text.replace('"', '').strip()
        except requests.RequestException:
            pass

        def display_name(p: Dict[str, Any]) -> str:
            return p.get("riotId") or p.get("summonerName") or "Invocador"

        def is_me(p: Dict[str, Any]) -> bool:
            return bool(my_name) and my_name in (display_name(p), p.get("summonerName"), p.get("riotIdGameName"))

        my_team = next((p.get("team") for p in raw_players if is_me(p)), "ORDER")
        dd = get_ddragon()
        entries = []
        for p in raw_players:
            # championName viene traducido ("Maestro Yi"); rawChampionName no, y Lolalytics espera el nombre en inglés
            raw_champ = str(p.get("rawChampionName", "")).replace("game_character_displayname_", "")
            champ_id = dd.champion_id(raw_champ) or dd.champion_id(p.get("championName", ""))
            me = is_me(p)
            entries.append({
                "name": display_name(p),
                "puuid": my_puuid if (me and my_puuid) else "",
                "position": normalize_lane(p.get("position")) or "",
                "champion_name": dd.champion_name(champ_id) or p.get("championName", ""),
                "champion_id": champ_id,
                "is_me": me,
                "is_ally": p.get("team") == my_team,
            })
        log.info("Live Client Data detectó %d jugadores (mi equipo: %s)", len(entries), my_team)
        return entries

    def _roster_from_gameflow(self, my_puuid: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """CAPA 2: LCU /lol-gameflow/v1/session (teamOne/teamTwo o playerChampionSelections)."""
        gameflow = self.lcu.request("GET", "/lol-gameflow/v1/session")
        if not gameflow or gameflow.get("phase") not in IN_GAME_PHASES:
            return [], None
        game_data = gameflow.get("gameData", {})
        game_id = game_data.get("gameId")
        team_one, team_two = game_data.get("teamOne", []), game_data.get("teamTwo", [])

        entries = []
        if team_one or team_two:
            mine_is_two = any(p.get("puuid") == my_puuid for p in team_two)
            for team, is_ally in ((team_one, not mine_is_two), (team_two, mine_is_two)):
                for p in team:
                    champ_id = p.get("championId", 0)
                    name = p.get("summonerName") or p.get("gameName") or "Invocador"
                    if p.get("tagLine") and "#" not in name:
                        name = f"{name}#{p['tagLine']}"
                    entries.append({
                        "name": name,
                        "puuid": p.get("puuid") or "",
                        "position": normalize_lane(p.get("selectedPosition")) or "",
                        "champion_name": self.lcu.get_champion_name(champ_id) or f"Champ {champ_id}",
                        "champion_id": champ_id,
                        "is_me": bool(my_puuid) and p.get("puuid") == my_puuid,
                        "is_ally": is_ally,
                    })
            return entries, game_id

        for idx, sel in enumerate(game_data.get("playerChampionSelections", [])):
            cid = sel.get("championId", 0)
            entries.append({
                "name": sel.get("summonerInternalName") or f"Invocador {idx + 1}",
                "puuid": sel.get("puuid") or "",
                "position": normalize_lane(sel.get("selectedPosition")) or "",
                "champion_name": self.lcu.get_champion_name(cid) or f"Champ {cid}",
                "champion_id": cid,
                "is_me": bool(my_puuid) and sel.get("puuid") == my_puuid,
                "is_ally": idx < 5,
            })
        return entries, game_id

    def _roster_from_spectator(self, my_puuid: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """CAPA 3: Riot Spectator API v5 (requiere API key)."""
        if not self.riot_api or not my_puuid:
            return [], None
        self._ensure_platform()
        spec = self.riot_api.get_active_game_by_puuid(my_puuid)
        if not spec or "participants" not in spec:
            return [], None
        parts = spec["participants"]
        me = next((p for p in parts if p.get("puuid") == my_puuid), None)
        my_team_id = me.get("teamId", 100) if me else 100
        entries = []
        for p in parts:
            cid = p.get("championId", 0)
            entries.append({
                "name": p.get("riotId") or p.get("summonerName") or "Invocador",
                "puuid": p.get("puuid") or "",
                "position": "",
                "champion_name": self.lcu.get_champion_name(cid) or f"Champ {cid}",
                "champion_id": cid,
                "is_me": p.get("puuid") == my_puuid,
                "is_ally": p.get("teamId") == my_team_id,
            })
        return entries, spec.get("gameId", 999998)

    def _resolve_in_game_roster(self, my_puuid: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """Entradas de los 10 jugadores en Pantalla de Carga / Partida y el ID de la partida."""
        entries = self._roster_from_live_client(my_puuid)
        if entries:
            gameflow = self.lcu.request("GET", "/lol-gameflow/v1/session") or {}
            return entries, (gameflow.get("gameData") or {}).get("gameId") or 999999
        entries, game_id = self._roster_from_gameflow(my_puuid)
        if entries:
            return entries, game_id
        return self._roster_from_spectator(my_puuid)

    # ------------------------------------------------------------- principal

    def scout_active_match(self, force: bool = False) -> Dict[str, Any]:
        """
        Escanea la partida activa:
        1. Pantalla de Carga / En Partida: los 10 jugadores (5 aliados y 5 rivales) con su análisis.
        2. Selección de Campeones: aliados visibles (el draft anónimo de SoloQ se respeta) y picks rivales.
        """
        if not self.lcu.session or not self.lcu.port:
            if not self.lcu.connect():
                return {"status": "disconnected", "message": "Cliente LoL no detectado"}

        me_info = self.lcu.get_current_summoner()
        my_puuid = me_info.get("puuid") if me_info else None

        entries, game_id = self._resolve_in_game_roster(my_puuid)
        if entries:
            # No re-analizar la misma partida en cada refresco
            if not force and game_id and game_id == self._cached_game_id and self._cached_game_data is not None:
                return self._cached_game_data
            allies, enemies = self._scout_roster(entries)
            if allies:
                result = self._build_in_game_result(allies, enemies)
                self._cached_game_id = game_id
                self._cached_game_data = result
                return result

        self._cached_game_id = None
        self._cached_game_data = None
        session = self.lcu.get_champ_select_session()
        if session:
            return self._build_champ_select_result(session)

        return {"status": "idle", "phase_name": "Esperando partida", "allies": [], "enemies": []}

    def _build_in_game_result(self, allies: List[Dict[str, Any]], enemies: List[Dict[str, Any]]) -> Dict[str, Any]:
        log.info("Partida activa con %d aliados y %d rivales", len(allies), len(enemies))
        direct_matchup = None
        me = next((p for p in allies if p.get("is_me")), None)
        if me and me.get("assigned_position") and me.get("champion_name"):
            rival = next((e for e in enemies if e.get("assigned_position") == me["assigned_position"]), None)
            if rival and rival.get("champion_name"):
                try:
                    direct_matchup = self.lolalytics.get_matchup_analysis(
                        me["champion_name"], rival["champion_name"], me["assigned_position"])
                except Exception as e:
                    log.warning("No se pudo obtener el matchup de línea: %s", e)

        return {
            "status": "in_game",
            "phase_name": "En Partida / Pantalla de Carga",
            "allies": allies,
            "enemies": enemies,
            "direct_matchup": direct_matchup,
            "team_balance": calculate_team_balance(allies, enemies),
        }

    def _build_champ_select_result(self, session: Dict[str, Any]) -> Dict[str, Any]:
        my_cell_id = session.get("localPlayerCellId")
        has_anonymous = False
        entries: List[Dict[str, Any]] = []
        anonymous: List[Tuple[int, Dict[str, Any]]] = []

        for idx, p in enumerate(session.get("myTeam", [])):
            is_me = p.get("cellId") == my_cell_id
            role = normalize_lane(p.get("assignedPosition")) or ""
            champ_id = p.get("championId") or p.get("championPickIntent") or 0
            champ_name = self.lcu.get_champion_name(champ_id) or "Eligiendo..."
            puuid = p.get("puuid")
            if not puuid or len(puuid) < 5:
                # Draft anónimo: Riot oculta la identidad de los aliados hasta la pantalla de carga
                has_anonymous = True
                profile = empty_profile("TU (Tu cuenta)" if is_me else f"Aliado {p.get('cellId', 0) + 1}", role)
                profile.update(rank={**profile["rank"], "tier": "ANONIMO"}, streak="En Draft",
                               badges=["[i] SoloQ Draft Anonimo"], champion_name=champ_name, is_me=is_me)
                anonymous.append((idx, profile))
            else:
                # Sin nombre: scout_puuid lo obtiene del LCU a partir del PUUID
                entries.append({"name": "", "puuid": puuid, "position": role, "champion_name": champ_name,
                                "champion_id": champ_id, "is_me": is_me, "is_ally": True})

        allies, _ = self._scout_roster(entries)
        for idx, profile in anonymous:
            allies.insert(idx, profile)

        enemy_picks: List[str] = []
        champ_ids = [p.get("championId", 0) for p in session.get("theirTeam", [])]
        champ_ids += [a.get("championId", 0) for group in session.get("actions", []) for a in group
                      if a.get("type") == "pick" and a.get("completed") and not a.get("isAllyAction")]
        for cid in champ_ids:
            name = self.lcu.get_champion_name(cid) if cid else None
            if name and name not in enemy_picks:
                enemy_picks.append(name)

        direct_matchup = counter_suggestions = None
        me = next((p for p in allies if p.get("is_me")), None)
        if me and enemy_picks:
            my_champ = me.get("champion_name")
            my_role = me.get("assigned_position") or None
            try:
                if my_champ and my_champ != "Eligiendo...":
                    direct_matchup = self.lolalytics.get_matchup_analysis(my_champ, enemy_picks[0], my_role)
                else:
                    counters = self.lolalytics.get_champion_counters(enemy_picks[0], my_role)
                    counter_suggestions = {"enemy_champion": enemy_picks[0], "counters": counters.get("worst", [])}
            except Exception as e:
                log.warning("No se pudo obtener matchup/counters en champ select: %s", e)

        return {
            "status": "champ_select",
            "phase_name": "Selección de Campeones",
            "has_anonymous": has_anonymous,
            "allies": allies,
            "enemies": [{"name": "Rival", "champion_name": c, "rank": {"tier": "ANONIMO", "division": "", "lp": 0, "winrate": 0.0},
                         "streak": "Draft", "top_champions": [], "badges": []} for c in enemy_picks],
            "direct_matchup": direct_matchup,
            "counter_suggestions": counter_suggestions,
        }


if __name__ == "__main__":
    from app_logging import setup_logging
    setup_logging()
    scout = ScoutService()
    if scout.lcu.connect():
        me = scout.lcu.get_current_summoner()
        if me:
            res = scout.scout_puuid(me["puuid"], summoner_name=f"{me.get('gameName')}#{me.get('tagLine')}")
            print(f"{res['name']}: {res['rank']['tier']} {res['rank']['division']} | racha {res['streak']} | "
                  f"WR reciente {res['recent_wr']}% | KDA {res['kda_ratio']} | {' '.join(res['badges'])}")
    else:
        print("[-] Cliente de LoL no detectado.")
