import os
import time
import logging
import threading
import urllib.parse
from collections import deque
from typing import Optional, Dict, Any, List, Tuple

import requests

from cache import TTLCache

log = logging.getLogger(__name__)


class RateLimiter:
    """
    Limitador de ventana deslizante. Por defecto respeta los límites de una clave de desarrollo
    de Riot (20 peticiones/1 s y 100 peticiones/2 min), que se aplican por cada host de enrutamiento.
    """
    def __init__(self, limits: Tuple[Tuple[int, float], ...] = ((20, 1.0), (100, 120.0))):
        self.limits = limits
        self._calls: deque = deque()
        self._lock = threading.Lock()

    def acquire(self, max_wait: float = 15.0) -> bool:
        """Espera hasta poder hacer una petición. Devuelve False si habría que esperar más de max_wait."""
        deadline = time.monotonic() + max_wait
        while True:
            with self._lock:
                now = time.monotonic()
                longest = max(window for _, window in self.limits)
                while self._calls and now - self._calls[0] > longest:
                    self._calls.popleft()
                wait = 0.0
                for count, window in self.limits:
                    in_window = [t for t in self._calls if now - t < window]
                    if len(in_window) >= count:
                        wait = max(wait, window - (now - in_window[-count]))
                if wait <= 0:
                    self._calls.append(now)
                    return True
            if time.monotonic() + wait > deadline:
                return False
            time.sleep(min(wait, 1.0))


class RiotAPIClient:
    """
    Cliente para la API Oficial de Riot Games (en la nube).
    Requiere una API Key obtenida en https://developer.riotgames.com/
    """
    # Mapeo de servidores de plataforma a clusters regionales (para Account-v1 y Match-v5)
    REGIONAL_ROUTING = {
        "na1": "americas", "br1": "americas", "la1": "americas", "la2": "americas",
        "euw1": "europe", "eun1": "europe", "tr1": "europe", "ru": "europe", "me1": "europe",
        "kr": "asia", "jp1": "asia",
        "oc1": "sea", "ph2": "sea", "sg2": "sea", "th2": "sea", "tw2": "sea", "vn2": "sea",
    }
    MAX_RETRIES_429 = 1

    def __init__(self, api_key: Optional[str] = None, platform: str = "la2"):
        """
        api_key: Tu clave de Riot (RGAPI-...)
        platform: Servidor principal (ej: 'la1' para LAN, 'la2' para LAS, 'na1' para NA, 'euw1' para EUW).
                  Normalmente se ajusta solo con set_platform() según la región del cliente de LoL.
        """
        self.api_key = api_key or os.environ.get("RIOT_API_KEY", "")
        self.set_platform(platform)

        self.session = requests.Session()
        self.session.headers.update({
            "X-Riot-Token": self.api_key,
            "Accept": "application/json"
        })
        self._limiters: Dict[str, RateLimiter] = {}
        # True tras un 401/403: la key es inválida o caducó (las de desarrollo duran 24 h)
        self.key_invalid = False
        self._limiters_lock = threading.Lock()
        # Las partidas terminadas no cambian: se cachean en memoria para no gastar cuota
        self._match_cache = TTLCache(ttl_seconds=6 * 3600, max_entries=300)

    def set_platform(self, platform: str):
        self.platform = (platform or "la2").lower()
        self.region = self.REGIONAL_ROUTING.get(self.platform, "americas")

    def _limiter(self, host: str) -> RateLimiter:
        with self._limiters_lock:
            if host not in self._limiters:
                self._limiters[host] = RateLimiter()
            return self._limiters[host]

    def _get(self, base_url: str, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Optional[Any]:
        if not self.api_key:
            log.warning("No has configurado tu RIOT_API_KEY.")
            return None

        url = f"https://{base_url}.api.riotgames.com{endpoint}"
        for attempt in range(self.MAX_RETRIES_429 + 1):
            if not self._limiter(base_url).acquire():
                log.warning("Riot API: cuota local agotada, se omite %s", endpoint)
                return None
            try:
                res = self.session.get(url, params=params, timeout=10)
            except requests.exceptions.RequestException as e:
                log.error("Error de conexión con Riot API: %s", e)
                return None

            if res.status_code == 200:
                self.key_invalid = False
                try:
                    return res.json()
                except ValueError as e:
                    log.warning("Respuesta JSON inválida de Riot API en %s: %s", endpoint, e)
                    return None
            if res.status_code == 404:
                return None
            if res.status_code in (401, 403):
                log.error("Error %s: la API Key de Riot es inválida o expiró (las de desarrollo duran 24 h).",
                          res.status_code)
                self.key_invalid = True
                return None
            if res.status_code == 429 and attempt < self.MAX_RETRIES_429:
                try:
                    retry_after = float(res.headers.get("Retry-After", "1") or 1)
                except (TypeError, ValueError):
                    retry_after = 1.0
                if retry_after > 10:
                    log.warning("Riot API 429: Retry-After de %ss, se omite %s", retry_after, endpoint)
                    return None
                log.info("Riot API 429: reintentando en %ss", retry_after)
                time.sleep(retry_after)
                continue
            log.warning("Error Riot API (%s) en %s", res.status_code, endpoint)
            return None
        return None

    def validate(self) -> Optional[bool]:
        """
        Comprueba la key con un endpoint barato (estado del servidor).
        True: válida; False: rechazada (401/403); None: no se pudo comprobar (sin red, timeout o 5xx).
        """
        prev_invalid = self.key_invalid
        self.key_invalid = False
        data = self._get(self.platform, "/lol/status/v4/platform-data")
        if data is not None:
            return True
        if self.key_invalid:
            return False
        # Error transitorio (sin red, 5xx, 429): no borrar un rechazo previo ni afirmar que es válida
        self.key_invalid = prev_invalid
        return None

    def get_account_by_riot_id(self, game_name: str, tag_line: str) -> Optional[Dict[str, Any]]:
        """
        Obtiene el PUUID de una cuenta usando Riot ID (Nombre#TAG).
        Usa el cluster regional (americas, europe, etc.).
        """
        endpoint = (f"/riot/account/v1/accounts/by-riot-id/"
                    f"{urllib.parse.quote(game_name, safe='')}/{urllib.parse.quote(tag_line, safe='')}")
        return self._get(self.region, endpoint)

    def get_league_entries_by_puuid(self, puuid: str) -> Optional[List[Dict[str, Any]]]:
        """Obtiene las entradas de clasificatoria (SoloQ, Flex) para un PUUID en la plataforma actual."""
        return self._get(self.platform, f"/lol/league/v4/entries/by-puuid/{puuid}")

    def get_recent_matches(self, puuid: str, count: int = 10) -> Optional[List[str]]:
        """Obtiene los IDs de las ultimas partidas de Ranked Solo/Duo (cola 420)."""
        endpoint = f"/lol/match/v5/matches/by-puuid/{puuid}/ids"
        return self._get(self.region, endpoint, params={"count": count, "queue": 420})

    def get_match_details(self, match_id: str) -> Optional[Dict[str, Any]]:
        """Obtiene el detalle completo de una partida para analizar KDA, racha, etc."""
        cached = self._match_cache.get(match_id)
        if cached is not None:
            return cached
        data = self._get(self.region, f"/lol/match/v5/matches/{match_id}")
        if data:
            self._match_cache.set(match_id, data)
        return data

    def get_active_game_by_puuid(self, puuid: str) -> Optional[Dict[str, Any]]:
        """Partida activa en tiempo real (Spectator-v5) usando el PUUID del invocador."""
        return self._get(self.platform, f"/lol/spectator/v5/active-games/by-summoner/{puuid}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if os.environ.get("RIOT_API_KEY"):
        print("[+] API Key detectada en variables de entorno.")
    else:
        print("[i] Para probar este modulo, asigna tu variable de entorno RIOT_API_KEY.")
