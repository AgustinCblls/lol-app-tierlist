import os
import logging
import threading
import urllib.parse
from hashlib import sha256
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List, Optional, Tuple

import requests
import urllib3

from cache import TTLCache
from config import get_setting
from ddragon import get_ddragon
from lcu_connector import LCUConnector
from lolalytics import LolalyticsClient, slugify_champion
from matchup_patches import flip
from pick_advisor import find_lane_opponent
from positions import SMITE_SPELL_ID, infer_team_positions
from player_profile import (empty_profile, parse_lcu_match_history, parse_lcu_rank, parse_riot_match,
                            parse_riot_rank, summarize_recent_games)
from riot_api import RiotAPIClient
from roles import LANES, normalize_lane
from team_balance import calculate_team_balance

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
log = logging.getLogger(__name__)

LIVE_CLIENT_URL = "https://127.0.0.1:2999/liveclientdata"
IN_GAME_PHASES = ("InProgress", "GameStart", "Reconnect")
# Partidas de Riot API que se descargan por jugador cuando el historial local no tiene datos.
# 10 jugadores x (1 rango + 1 lista + 5 partidas) = 70 peticiones, dentro del límite de 100 cada 2 min
RIOT_MATCHES_PER_PLAYER = 5
SCOUT_WORKERS = 5

HOWLING_ABYSS_MAP_ID = 12   # Abismo de los Lamentos: ARAM, ARAM: Mayhem y demás modos de un solo carril
MAYHEM_QUEUE_ID = 2400      # ARAM: Mayhem (con aumentos)
# Colas de ARAM: clásica, cooperativa, Puente del Carnicero, Clash y Mayhem
ARAM_QUEUE_IDS = {65, 67, 100, 450, 720, MAYHEM_QUEUE_ID}


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def normalize_game_mode(mode: Any = "", map_id: Any = None, queue_id: Any = None) -> str:
    """
    Modo de juego para la app: 'ARAM' en cualquier partida del Abismo de los Lamentos o de una cola de ARAM
    (ARAM: Mayhem y otras variantes el juego las informa con otro nombre de modo, y sin esto se tratarían
    como la Grieta: carriles deducidos y builds de support o de jungla). Si no, el modo que informa el juego
    en mayúsculas ('CLASSIC', 'CHERRY'...).
    """
    if _as_int(map_id) == HOWLING_ABYSS_MAP_ID or _as_int(queue_id) in ARAM_QUEUE_IDS:
        return "ARAM"
    return str(mode or "").upper()


def game_variant(queue_id: Any) -> str:
    """'MAYHEM' en ARAM: Mayhem (se eligen aumentos durante la partida); '' en el resto."""
    return "MAYHEM" if _as_int(queue_id) == MAYHEM_QUEUE_ID else ""


def spell_names(player: Dict[str, Any], dd: Any) -> List[str]:
    """Hechizos de invocador por número (spell1Id / spell2Id del cliente o de la Riot API), en inglés."""
    names = [dd.spell_name(player.get(key)) for key in ("spell1Id", "spell2Id")]
    return [n for n in names if n]


def live_spell_names(player: Dict[str, Any], dd: Any) -> List[str]:
    """
    Hechizos de invocador de la Live Client Data API. "displayName" viene en el idioma del cliente; el
    identificador interno de "rawDisplayName" (GeneratedTip_SummonerSpell_SummonerDot_DisplayName) da el
    nombre en inglés, el mismo que el resto de la app.
    """
    names = []
    for spell in (player.get("summonerSpells") or {}).values():
        spell = spell or {}
        raw = str(spell.get("rawDisplayName") or "")
        internal = next((part for part in raw.split("_") if part.startswith("Summoner") and part != "SummonerSpell"), "")
        name = dd.spell_name_by_id(internal) or spell.get("displayName")
        if name:
            names.append(str(name))
    return names[:2]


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
        self.api_key = ""
        self.riot_api: Optional[RiotAPIClient] = None
        self._platform_ready = False
        # PUUID del jugador local según la Riot API (Riot ID -> PUUID), por Riot ID
        self._riot_me: Dict[str, str] = {}
        self.set_api_key(riot_api_key or get_setting("riot_api_key") or os.environ.get("RIOT_API_KEY", ""))
        self._cached_game_data: Optional[Dict[str, Any]] = None
        self._cached_game_id: Optional[int] = None
        # Perfiles ya analizados: el champ select se refresca a menudo y no hace falta repetir peticiones
        self._profile_cache = TTLCache(ttl_seconds=180, max_entries=100)
        # La interfaz puede pedir el scouting varias veces seguidas (cambio de fase, botón, refresco):
        # un solo análisis a la vez, y los demás leen el resultado cacheado de la partida
        self._scan_lock = threading.Lock()
        self._lane_pickrates: Optional[Dict[str, Dict[str, float]]] = None
        self._live_session = requests.Session()
        self._live_session.verify = False

    # ------------------------------------------------------------ Riot API

    def set_api_key(self, api_key: str):
        """Cambia la API key de Riot en caliente (desde la interfaz)."""
        self.api_key = (api_key or "").strip()
        self.riot_api = RiotAPIClient(api_key=self.api_key) if self.api_key else None
        self._platform_ready = False
        self._riot_me.clear()
        if hasattr(self, "_profile_cache"):
            self._profile_cache.clear()

    def _riot_ok(self) -> bool:
        """Hay key de Riot y no fue rechazada (401/403)."""
        return bool(self.riot_api and not self.riot_api.key_invalid)

    def riot_status(self, validate: bool = False) -> Dict[str, Any]:
        """Estado de la key de Riot para la interfaz: configurada, válida (True/False/None) y plataforma."""
        if not self.riot_api:
            return {"configured": False, "valid": False, "platform": None}
        self._ensure_platform()
        valid = self.riot_api.validate() if validate else (not self.riot_api.key_invalid)
        return {"configured": True, "valid": valid, "platform": self.riot_api.platform}

    def _riot_my_puuid(self, me_info: Optional[Dict[str, Any]]) -> Optional[str]:
        """
        PUUID del jugador local para la Riot API, buscado por su Riot ID con account-v1.
        Si no se puede, se usa el del cliente local.
        """
        if not me_info:
            return None
        lcu_puuid = me_info.get("puuid")
        game_name, tag = me_info.get("gameName"), me_info.get("tagLine")
        if not (self._riot_ok() and game_name and tag):
            return lcu_puuid
        riot_id = f"{game_name}#{tag}"
        if riot_id not in self._riot_me:
            self._ensure_platform()
            acc = self.riot_api.get_account_by_riot_id(game_name, tag)
            if not (acc and acc.get("puuid")):
                return lcu_puuid
            self._riot_me[riot_id] = acc["puuid"]
        return self._riot_me[riot_id]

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

    def live_game_data(self, timeout: float = 1.5) -> Optional[Dict[str, Any]]:
        """
        Todos los datos de la partida en curso según el propio juego (/liveclientdata/allgamedata): tu oro,
        y los objetos y el KDA de cada jugador, lo mismo que se ve con Tab. None si no hay partida.
        """
        try:
            res = self._live_session.get(f"{LIVE_CLIENT_URL}/allgamedata", timeout=timeout)
            return res.json() if res.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return None

    def _resolve_lcu_puuid(self, riot_id: Optional[str]) -> Optional[str]:
        if not riot_id or "#" not in riot_id:
            return None
        game_name, _, tag = riot_id.partition("#")
        if not game_name or not tag:
            return None
        res = self.lcu.request("GET", f"/lol-summoner/v1/alias/lookup?gameName={urllib.parse.quote(game_name)}"
                                      f"&tagLine={urllib.parse.quote(tag)}")
        return res["puuid"] if isinstance(res, dict) and res.get("puuid") else None

    def _resolve_riot_puuid(self, riot_id: Optional[str]) -> Optional[str]:
        if not riot_id or "#" not in riot_id or not self._riot_ok():
            return None
        game_name, _, tag = riot_id.partition("#")
        if not game_name or not tag:
            return None
        self._ensure_platform()
        acc = self.riot_api.get_account_by_riot_id(game_name, tag)
        return acc["puuid"] if isinstance(acc, dict) and acc.get("puuid") else None

    def resolve_summoner_puuid(self, name_or_riot_id: str) -> Optional[str]:
        """
        PUUID de un jugador a partir de su Riot ID (GameName#TAG): con la Riot API si hay key y,
        si no, con el LCU local. Sin #TAG no se busca: un nombre suelto coincide con cuentas
        de otra gente (por ejemplo, "Invocador") y mostraría estadísticas ajenas.
        """
        if not name_or_riot_id or "#" not in name_or_riot_id:
            return None
        riot_puuid = self._resolve_riot_puuid(name_or_riot_id)
        if riot_puuid:
            return riot_puuid
        return self._resolve_lcu_puuid(name_or_riot_id)

    # --------------------------------------------------------- perfil jugador

    def scout_puuid(self, puuid: str, summoner_name: Optional[str] = None, assigned_position: str = "",
                    puuid_source: Optional[str] = None) -> Dict[str, Any]:
        """
        Analiza a un jugador por su PUUID con el LCU local, completando con la Riot API si hace falta.
        Respeta el ámbito del PUUID (Riot API encripta PUUIDs por aplicación y son distintos a los del LCU).
        """
        cache_key = f"{puuid_source or 'any'}:{puuid}"
        cached = self._profile_cache.get(cache_key)
        if cached is not None:
            # Nunca heredar assigned_position de una partida anterior (p. ej. Support -> ARAM)
            return {**cached, "assigned_position": assigned_position,
                    "name": summoner_name or cached["name"]}

        # Determinar el PUUID válido para cada API sin enviar un PUUID de Riot al LCU (ni viceversa)
        lcu_puuid = self._resolve_lcu_puuid(summoner_name) if puuid_source == "riot" else puuid
        riot_puuid: Optional[str] = puuid if puuid_source != "lcu" else None

        if not summoner_name and lcu_puuid:
            info = self.lcu.request("GET", f"/lol-summoner/v1/summoners/by-puuid/{lcu_puuid}") or {}
            game_name = info.get("gameName") or info.get("displayName")
            if game_name:
                summoner_name = f"{game_name}#{info['tagLine']}" if info.get("tagLine") else game_name

        if lcu_puuid:
            rank = parse_lcu_rank(self.lcu.request("GET", f"/lol-ranked/v1/ranked-stats/{lcu_puuid}"))
            recent_games = parse_lcu_match_history(
                self.lcu.request("GET", f"/lol-match-history/v1/products/lol/{lcu_puuid}/matches"),
                self.lcu.get_champion_name)
        else:
            rank = parse_lcu_rank(None)
            recent_games = []

        if self._riot_ok() and (rank["tier"] == "UNRANKED" or not recent_games):
            if riot_puuid is None and summoner_name:
                riot_puuid = self._resolve_riot_puuid(summoner_name)
            if riot_puuid:
                self._ensure_platform()
                if rank["tier"] == "UNRANKED":
                    rank = parse_riot_rank(self.riot_api.get_league_entries_by_puuid(riot_puuid))
                if not recent_games:
                    for match_id in self.riot_api.get_recent_matches(riot_puuid, count=RIOT_MATCHES_PER_PLAYER) or []:
                        game = parse_riot_match(self.riot_api.get_match_details(match_id), riot_puuid)
                        if game:
                            recent_games.append(game)

        profile = {**empty_profile(summoner_name or "Aliado", assigned_position, puuid),
                   "rank": rank, **summarize_recent_games(recent_games),
                   "has_data": rank["tier"] != "UNRANKED" or bool(recent_games)}
        self._profile_cache.set(cache_key, profile)
        return dict(profile)

    def _scout_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """Perfil completo de una entrada de roster (nombre, puuid, posición, campeón, equipo)."""
        name = entry.get("name") or ""
        fallback_name = f"{entry['champion_name']} (Bot)" if entry.get("is_bot") else (name or "Jugador sin nombre")
        try:
            puuid = ""
            puuid_source = entry.get("puuid_source")
            if not entry.get("is_bot"):
                puuid = entry.get("puuid") or ""
                if not puuid and name:
                    # Preferimos LCU (gratis y local) o Riot si hay key, etiquetando siempre su origen
                    lcu_id = self._resolve_lcu_puuid(name)
                    if lcu_id:
                        puuid, puuid_source = lcu_id, "lcu"
                    else:
                        riot_id = self._resolve_riot_puuid(name)
                        if riot_id:
                            puuid, puuid_source = riot_id, "riot"
            if puuid:
                kwargs = {"puuid_source": puuid_source} if puuid_source else {}
                profile = self.scout_puuid(puuid, summoner_name=name or None, assigned_position=entry["position"], **kwargs)
            else:
                profile = empty_profile(fallback_name, entry["position"])
        except Exception:
            log.exception("Error analizando a %s", name or entry.get("puuid"))
            profile = empty_profile(fallback_name, entry["position"])
        if entry.get("is_bot"):
            profile["badges"] = ["[i] BOT"]
        profile.update(champion_name=entry["champion_name"], champion_id=entry["champion_id"], is_me=entry["is_me"],
                       champion_locked=entry.get("champion_locked", True),
                       position_inferred=bool(entry.get("position_inferred")), has_smite=bool(entry.get("has_smite")),
                       spells=list(entry.get("spells") or []))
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
                try:
                    # json() decodifica correctamente escapes Unicode (\u00e1, etc.) en Riot IDs con tildes
                    parsed_name = res_name.json()
                    my_name = parsed_name.strip() if isinstance(parsed_name, str) else str(parsed_name).strip()
                except ValueError:
                    my_name = res_name.text.strip().strip('"').strip()
        except requests.RequestException:
            pass

        def display_name(p: Dict[str, Any]) -> str:
            if p.get("riotId"):
                return p["riotId"]
            if p.get("riotIdGameName") and p.get("riotIdTagLine"):
                return f"{p['riotIdGameName']}#{p['riotIdTagLine']}"
            return p.get("summonerName") or ""

        def is_me_exact(p: Dict[str, Any]) -> bool:
            return bool(my_name) and my_name in (display_name(p) or None, p.get("summonerName") or None)

        has_exact_me = any(is_me_exact(p) for p in raw_players)

        def is_me(p: Dict[str, Any]) -> bool:
            if has_exact_me:
                return is_me_exact(p)
            return bool(my_name) and my_name == (p.get("riotIdGameName") or None)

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
                "puuid_source": "lcu" if (me and my_puuid) else None,
                "position": normalize_lane(p.get("position")) or "",
                "champion_name": dd.champion_name(champ_id) or p.get("championName", ""),
                "champion_id": champ_id,
                "is_me": me,
                "is_ally": p.get("team") == my_team,
                "is_bot": bool(p.get("isBot")),
                "has_smite": any("SummonerSmite" in str((spells or {}).get("rawDisplayName", ""))
                                 for spells in (p.get("summonerSpells") or {}).values()),
                "spells": live_spell_names(p, dd),
            })
        log.info("Live Client Data detectó %d jugadores (mi equipo: %s)", len(entries), my_team)
        return entries

    @staticmethod
    def _mode_from_gameflow(gameflow: Optional[Dict[str, Any]]) -> str:
        """Extrae el modo de juego ('ARAM', 'CLASSIC', 'CHERRY'...) de /lol-gameflow/v1/session."""
        gdata = (gameflow or {}).get("gameData") or {}
        queue, game_map = gdata.get("queue") or {}, gdata.get("map") or {}
        return normalize_game_mode(queue.get("gameMode") or game_map.get("gameMode"),
                                   game_map.get("id") or queue.get("mapId"), queue.get("id"))

    @staticmethod
    def _variant_from_gameflow(gameflow: Optional[Dict[str, Any]]) -> str:
        """'MAYHEM' si la cola de /lol-gameflow/v1/session es ARAM: Mayhem."""
        gdata = (gameflow or {}).get("gameData") or {}
        return game_variant((gdata.get("queue") or {}).get("id"))

    def _live_game_mode(self) -> str:
        """Lee el modo (y el mapa) desde Live Client Data (/liveclientdata/gamestats) si está disponible."""
        try:
            res = self._live_session.get(f"{LIVE_CLIENT_URL}/gamestats", timeout=0.5)
            if res.status_code == 200:
                data = res.json()
                if isinstance(data, dict):
                    return normalize_game_mode(data.get("gameMode"), data.get("mapNumber"))
        except (requests.RequestException, ValueError):
            pass
        return ""

    def _roster_from_gameflow(self, my_puuid: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """CAPA 2: LCU /lol-gameflow/v1/session (teamOne/teamTwo o playerChampionSelections)."""
        gameflow = self.lcu.request("GET", "/lol-gameflow/v1/session")
        if not gameflow or gameflow.get("phase") not in IN_GAME_PHASES:
            return [], None
        game_data = gameflow.get("gameData", {})
        game_id = game_data.get("gameId")
        self._last_game_mode = self._mode_from_gameflow(gameflow)
        self._last_game_variant = self._variant_from_gameflow(gameflow)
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
                        "puuid_source": "lcu" if p.get("puuid") else None,
                        "position": normalize_lane(p.get("selectedPosition")) or "",
                        "champion_name": self.lcu.get_champion_name(champ_id) or f"Champ {champ_id}",
                        "champion_id": champ_id,
                        "is_me": bool(my_puuid) and p.get("puuid") == my_puuid,
                        "is_ally": is_ally,
                    })
            return entries, game_id

        dd = get_ddragon()
        selections = game_data.get("playerChampionSelections", [])
        my_idx = next((i for i, sel in enumerate(selections) if my_puuid and sel.get("puuid") == my_puuid), 0)
        my_side_second = my_idx >= 5
        for idx, sel in enumerate(selections):
            cid = sel.get("championId", 0)
            entries.append({
                "name": sel.get("summonerInternalName") or f"Invocador {idx + 1}",
                "puuid": sel.get("puuid") or "",
                "puuid_source": "lcu" if sel.get("puuid") else None,
                "position": normalize_lane(sel.get("selectedPosition")) or "",
                "champion_name": self.lcu.get_champion_name(cid) or f"Champ {cid}",
                "champion_id": cid,
                "is_me": bool(my_puuid) and sel.get("puuid") == my_puuid,
                "is_ally": (idx >= 5) if my_side_second else (idx < 5),
                "spells": spell_names(sel, dd),
            })
        return entries, game_id

    def _roster_from_spectator(self, my_puuid: Optional[str]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """
        Riot Spectator API v5 (requiere API key): los 10 jugadores con su PUUID y Riot ID en una sola
        petición, sin tener que buscar a cada uno por nombre. Disponible desde la pantalla de carga.
        """
        if not self._riot_ok() or not my_puuid:
            return [], None
        self._ensure_platform()
        spec = self.riot_api.get_active_game_by_puuid(my_puuid)
        if not spec or "participants" not in spec:
            return [], None
        self._last_game_mode = normalize_game_mode(spec.get("gameMode"), spec.get("mapId"), spec.get("gameQueueConfigId"))
        self._last_game_variant = game_variant(spec.get("gameQueueConfigId"))
        parts = spec["participants"]
        me = next((p for p in parts if p.get("puuid") == my_puuid), None)
        my_team_id = me.get("teamId", 100) if me else 100
        dd = get_ddragon()
        entries = []
        for p in parts:
            cid = p.get("championId", 0)
            entries.append({
                "name": p.get("riotId") or p.get("summonerName") or "Invocador",
                "puuid": p.get("puuid") or "",
                "puuid_source": "riot",
                "position": "",
                "champion_name": self.lcu.get_champion_name(cid) or f"Champ {cid}",
                "champion_id": cid,
                "is_me": p.get("puuid") == my_puuid,
                "is_ally": p.get("teamId") == my_team_id,
                "is_bot": bool(p.get("bot")),
                "has_smite": SMITE_SPELL_ID in (p.get("spell1Id"), p.get("spell2Id")),
                "spells": spell_names(p, dd),
            })
        log.info("Spectator API devolvió %d jugadores", len(entries))
        return entries, spec.get("gameId") or 999998

    def _fill_positions(self, entries: List[Dict[str, Any]], lcu_puuid: Optional[str]):
        """
        La Spectator API no trae posiciones: se toman del juego (puerto 2999) o del cliente,
        emparejando por (bando, campeón) para soportar mirror matchups (con respaldo por campeón).
        """
        if not entries or all(e["position"] for e in entries):
            return
        by_team_champ: Dict[Tuple[bool, int], str] = {}
        by_champ: Dict[int, str] = {}
        for source in (self._roster_from_live_client(lcu_puuid),):
            for e in source:
                if e.get("champion_id") and e["position"]:
                    by_team_champ[(bool(e.get("is_ally")), e["champion_id"])] = e["position"]
                    by_champ[e["champion_id"]] = e["position"]
        if not by_champ:
            gameflow_entries, _ = self._roster_from_gameflow(lcu_puuid)
            for e in gameflow_entries:
                if e.get("champion_id") and e["position"]:
                    by_team_champ[(bool(e.get("is_ally")), e["champion_id"])] = e["position"]
                    by_champ[e["champion_id"]] = e["position"]
        for e in entries:
            pos = by_team_champ.get((bool(e.get("is_ally")), e["champion_id"])) or by_champ.get(e["champion_id"], "")
            e["position"] = e["position"] or pos

    def _resolve_in_game_roster(self, me_info: Optional[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
        """
        Entradas de los 10 jugadores en Pantalla de Carga / Partida y el ID de la partida.
        Con key de Riot se usa primero la Spectator API (rápida y siempre con los 10 jugadores);
        si no, el juego (puerto 2999) y luego el cliente (gameflow).
        """
        lcu_puuid = me_info.get("puuid") if me_info else None
        self._last_game_mode = ""
        self._last_game_variant = ""
        entries, game_id = [], None
        if self._riot_ok():
            entries, game_id = self._roster_from_spectator(self._riot_my_puuid(me_info))
            if entries:
                self._fill_positions(entries, lcu_puuid)
        if not entries:
            entries = self._roster_from_live_client(lcu_puuid)
            if entries:
                gameflow = self.lcu.request("GET", "/lol-gameflow/v1/session") or {}
                gdata = gameflow.get("gameData") or {}
                game_id = gdata.get("gameId") or 999999
                mode = self._mode_from_gameflow(gameflow)
                # El juego (puerto 2999) también dice el mapa: confirma ARAM aunque el cliente no lo diga
                self._last_game_mode = mode if mode in ("ARAM", "CHERRY") else (self._live_game_mode() or mode)
                self._last_game_variant = self._variant_from_gameflow(gameflow)
        if not entries:
            entries, game_id = self._roster_from_gameflow(lcu_puuid)
        if self._last_game_mode in ("ARAM", "CHERRY"):
            for e in entries:
                e["position"] = ""
        else:
            self._infer_missing_positions(entries, "position")
        return entries, game_id

    def _lane_pickrate(self, champion: str, lane: str) -> float:
        if self._lane_pickrates is None:
            # Se arma aparte y se publica entero: otro hilo (el veredicto, el banner) nunca ve las líneas a medias
            rates: Dict[str, Dict[str, float]] = {}
            for name in LANES:
                try:
                    tier = self.lolalytics.get_tierlist(name)
                    rates[name] = {c["name"]: c.get("pickrate") or 0.0 for c in tier.get("champions", [])}
                except Exception as e:
                    log.warning("Sin pickrates de %s para deducir posiciones: %s", name, e)
            self._lane_pickrates = rates
        return self._lane_pickrates.get(lane, {}).get(champion, 0.0)

    def _infer_missing_positions(self, players: List[Dict[str, Any]], key: str) -> None:
        """Deduce las posiciones que falten, equipo por equipo (Smite -> jungla, resto por pickrate)."""
        for is_ally in (True, False):
            team = [p for p in players if bool(p.get("is_ally")) == is_ally]
            if 0 < len(team) <= 5 and infer_team_positions(team, self._lane_pickrate, key=key):
                log.info("Posiciones deducidas (%s): %s", "aliados" if is_ally else "rivales",
                         {p.get("champion_name"): p.get(key) for p in team if p.get("position_inferred")})

    def _refresh_positions(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Con la partida ya analizada, vuelve a leer las posiciones reales del juego (puerto 2999).
        - Si alguna deducida resulta distinta, corrige y rehace el resultado (matchup de línea incluido).
        - Si las posiciones reales confirman las que se habían deducido, limpia position_inferred=False
          para que la estrategia automática no quede esperando 90 s sin motivo.
        """
        if data.get("game_mode") in ("ARAM", "CHERRY"):
            return None
        live_entries = self._roster_from_live_client(None)
        real_by_team: Dict[Tuple[bool, int], str] = {}
        real_by_champ: Dict[int, str] = {}
        for e in live_entries:
            if e.get("champion_id") and e.get("position"):
                real_by_team[(bool(e.get("is_ally")), e["champion_id"])] = e["position"]
                real_by_champ[e["champion_id"]] = e["position"]
        if not real_by_champ:
            return None
        changed = False
        confirmed = False
        teams = [[dict(p) for p in data.get("allies") or []], [dict(p) for p in data.get("enemies") or []]]
        for is_ally, team in ((True, teams[0]), (False, teams[1])):
            team_changed = False
            for p in team:
                cid = p.get("champion_id")
                actual = real_by_team.get((is_ally, cid)) or real_by_champ.get(cid)
                if actual and (p.get("position_inferred") or p.get("assigned_position") != actual):
                    if p.get("assigned_position") != actual:
                        changed = True
                        team_changed = True
                    if p.get("position_inferred"):
                        confirmed = True
                    p["assigned_position"], p["position_inferred"] = actual, False
            if team_changed:
                # Las que siguen sin confirmar se vuelven a deducir con las nuevas posiciones fijas
                for p in team:
                    if p.get("position_inferred"):
                        p["assigned_position"] = ""
                infer_team_positions(team, self._lane_pickrate, key="assigned_position")
        if not changed and not confirmed:
            return None
        log.info("Posiciones reales recibidas del juego: %s",
                 {p.get("champion_name"): p.get("assigned_position") for p in teams[1]})
        if not changed:
            return {**data, "allies": teams[0], "enemies": teams[1]}
        return self._build_in_game_result(teams[0], teams[1])

    # ------------------------------------------------------------- principal

    def scout_active_match(self, force: bool = False) -> Dict[str, Any]:
        with self._scan_lock:
            return self._scout_active_match(force)

    def _scout_active_match(self, force: bool = False) -> Dict[str, Any]:
        """
        Escanea la partida activa:
        1. Pantalla de Carga / En Partida: los 10 jugadores (5 aliados y 5 rivales) con su análisis.
        2. Selección de Campeones: aliados visibles (el draft anónimo de SoloQ se respeta) y picks rivales.
        """
        if not self.lcu.session or not self.lcu.port:
            if not self.lcu.connect():
                return {"status": "disconnected", "message": "Cliente LoL no detectado"}

        me_info = self.lcu.get_current_summoner()

        account = (me_info or {}).get("puuid")
        account_key = sha256(account.encode()).hexdigest() if account else None
        entries, game_id = self._resolve_in_game_roster(me_info)
        if entries:
            # No re-analizar la misma partida en cada refresco
            cached = self._cached_game_data or {}
            previous_size = len(cached.get("allies") or []) + len(cached.get("enemies") or [])
            if (not force and game_id and game_id == self._cached_game_id and cached
                    and account_key == cached.get("account_key") and len(entries) <= previous_size
                    and (cached.get("game_mode") not in ("CLASSIC", "", None) or
                         (previous_size >= 10 and all(p.get("champion_name") for side in ("allies", "enemies")
                                                      for p in cached.get(side) or [])))):
                cached = self._cached_game_data
                if any(p.get("position_inferred") for p in (cached.get("allies") or []) + (cached.get("enemies") or [])):
                    refreshed = self._refresh_positions(cached)
                    if refreshed:
                        self._cached_game_data = {**refreshed, "game_id": cached.get("game_id"), "account_key": account_key}
                return self._cached_game_data
            allies, enemies = self._scout_roster(entries)
            if allies:
                result = self._build_in_game_result(allies, enemies)
                result["account_key"] = account_key
                result["game_id"] = game_id if game_id not in (999998, 999999) else None
                self._cached_game_id = game_id
                self._cached_game_data = result
                return result

        self._cached_game_id = None
        self._cached_game_data = None
        session = self.lcu.get_champ_select_session()
        if session:
            return {**self._build_champ_select_result(session), "account_key": account_key}

        return {"status": "idle", "phase_name": "Esperando partida", "allies": [], "enemies": []}

    def _build_in_game_result(self, allies: List[Dict[str, Any]], enemies: List[Dict[str, Any]]) -> Dict[str, Any]:
        log.info("Partida activa con %d aliados y %d rivales", len(allies), len(enemies))
        direct_matchup = None
        me = next((p for p in allies if p.get("is_me")), None)
        if me and me.get("assigned_position") and me.get("champion_name"):
            rival = next((e for e in enemies if e.get("assigned_position") == me["assigned_position"]), None)
            if rival and rival.get("champion_name"):
                try:
                    analysis = self.lolalytics.get_matchup_analysis(
                        me["champion_name"], rival["champion_name"], me["assigned_position"])
                    if analysis:
                        # Copia: el análisis puede venir de la caché de Lolalytics
                        direct_matchup = {**analysis, "rival_inferred": bool(rival.get("position_inferred"))}
                except Exception as e:
                    log.warning("No se pudo obtener el matchup de línea: %s", e)

        game_mode = getattr(self, "_last_game_mode", "") or ""
        return {
            "status": "in_game",
            "phase_name": "En Partida / Pantalla de Carga",
            "game_mode": game_mode,
            "game_variant": getattr(self, "_last_game_variant", "") or "",
            "allies": allies,
            "enemies": enemies,
            "direct_matchup": direct_matchup,
            "team_balance": calculate_team_balance(allies, enemies),
        }

    COUNTER_SUGGESTIONS = 5
    COUNTER_SUGGESTION_MIN_GAMES = 100

    def _counter_suggestions(self, enemy: str, role: Optional[str]) -> List[Dict[str, Any]]:
        """
        Los que mejor le ganan al rival en tu línea, combinando parches: su página da el winrate DEL RIVAL
        contra cada uno, así que se muestra el complemento (el tuyo si eliges a ese counter) y lo de cada parche.
        """
        matchups = self.lolalytics.get_champion_matchups(enemy, role).get("matchups") or {}
        best = sorted((item for item in matchups.items() if item[1]["games"] >= self.COUNTER_SUGGESTION_MIN_GAMES),
                      key=lambda item: item[1]["winrate"])[:self.COUNTER_SUGGESTIONS]
        out = []
        for name, data in best:
            mine = flip(data)
            slug = data.get("slug") or slugify_champion(name)
            out.append({"name": name, "avatar_url": f"https://cdn5.lolalytics.com/champx46/{slug}.webp",
                        "winrate": round(mine["winrate"], 1), "patches": mine["patches"]})
        return out

    def _build_champ_select_result(self, session: Dict[str, Any]) -> Dict[str, Any]:
        my_cell_id = session.get("localPlayerCellId")
        has_anonymous = False
        entries: List[Dict[str, Any]] = []
        anonymous: List[Tuple[int, Dict[str, Any]]] = []
        dd = get_ddragon()
        game_mode = "ARAM" if session.get("benchEnabled") else self._mode_from_gameflow(
            self.lcu.request("GET", "/lol-gameflow/v1/session")
        )
        no_lanes = game_mode in ("ARAM", "CHERRY")

        for idx, p in enumerate(session.get("myTeam", [])):
            is_me = p.get("cellId") == my_cell_id
            role = "" if no_lanes else (normalize_lane(p.get("assignedPosition")) or "")
            champ_id = p.get("championId") or p.get("championPickIntent") or 0
            champ_name = self.lcu.get_champion_name(champ_id) or "Eligiendo..."
            # championId solo se rellena al fijar; mientras tanto es el campeón en hover (championPickIntent)
            locked = bool(p.get("championId"))
            puuid = p.get("puuid")
            spells = spell_names(p, dd)
            if not puuid or len(puuid) < 5:
                # Draft anónimo: Riot oculta la identidad de los aliados hasta la pantalla de carga
                has_anonymous = True
                profile = empty_profile("TU (Tu cuenta)" if is_me else f"Aliado {p.get('cellId', 0) + 1}", role)
                profile.update(rank={**profile["rank"], "tier": "ANONIMO"}, streak="En Draft",
                               badges=["[i] SoloQ Draft Anonimo"], champion_name=champ_name, is_me=is_me,
                               champion_locked=locked, spells=spells)
                anonymous.append((idx, profile))
            else:
                # Sin nombre: scout_puuid lo obtiene del LCU a partir del PUUID
                entries.append({"name": "", "puuid": puuid, "puuid_source": "lcu", "position": role,
                                "champion_name": champ_name, "champion_id": champ_id, "is_me": is_me,
                                "is_ally": True, "champion_locked": locked, "spells": spells})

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
        my_role = normalize_lane(me.get("assigned_position")) if me and not no_lanes else None
        # En la selección el cliente no dice en qué línea va cada rival: tu rival de línea se deduce por los
        # campeones que eligieron (como en el asesor de picks). Si todavía no eligió, no hay banner.
        lane_rival = find_lane_opponent(enemy_picks, my_role, self._lane_pickrate) if my_role and enemy_picks else None
        if lane_rival:
            rival = lane_rival["champion"]
            my_champ = me.get("champion_name")
            try:
                if my_champ and my_champ != "Eligiendo...":
                    analysis = self.lolalytics.get_matchup_analysis(my_champ, rival, my_role)
                    if analysis:
                        direct_matchup = {**analysis, "rival_inferred": True}
                else:
                    counter_suggestions = {"enemy_champion": rival, "rival_inferred": True,
                                           "counters": self._counter_suggestions(rival, my_role)}
            except Exception as e:
                log.warning("No se pudo obtener matchup/counters en champ select: %s", e)

        return {
            "status": "champ_select",
            "game_id": session.get("gameId"),
            "phase_name": "Selección de Campeones",
            "game_mode": game_mode,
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
