import os
import sys
import time
import ctypes
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List, Optional

import webview

from app_logging import setup_logging
from cache import TTLCache
from ddragon import get_ddragon
from hotkey_manager import GlobalHotkeyManager
from lcu_connector import LCUConnector, EVENT_CHAMP_SELECT, EVENT_GAMEFLOW_PHASE
from lolalytics import LolalyticsClient
from postgame_service import PostGameService
from profile_service import ProfileService
from roles import normalize_lane
from scout import ScoutService, IN_GAME_PHASES

log = logging.getLogger("app")

WINDOW_TITLE = "LoL Companion - Lolalytics & LCU"
POLL_INTERVAL = 3.0

# Constantes Win32
SW_MINIMIZE, SW_RESTORE = 6, 9
HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOSIZE, SWP_NOMOVE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0040


class AppAPI:
    """
    API puente entre el Frontend HTML/CSS/JS y los módulos de Python.
    Todos los atributos internos llevan guion bajo '_' para que PyWebView
    no intente serializarlos y evitar recursión infinita.
    """
    def __init__(self):
        self._lolalytics = LolalyticsClient()
        self._lcu = LCUConnector()
        self._scout = ScoutService(lcu=self._lcu, lolalytics=self._lolalytics)
        self._profile_service = ProfileService(self._lcu)
        self._postgame_service = PostGameService(self._lcu)
        self._auto_runes_enabled = True
        self._last_applied_champ_id: Optional[int] = None
        self._window = None
        self._ws_client = None
        # Fase del cliente que mantienen los eventos del WebSocket (None = desconocida)
        self._phase: Optional[str] = None
        # Nombre y rango del invocador: cambian muy poco, no hace falta pedirlos cada 3 s
        self._summoner_cache = TTLCache(ttl_seconds=60, max_entries=4)
        # Un solo hilo para inyectar runas: los eventos del WebSocket no se bloquean y no hay inyecciones simultáneas
        self._apply_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="auto-runes")
        self._apply_lock = threading.Lock()

        self._hotkey_mgr = GlobalHotkeyManager(on_hotkey_callback=self._on_hotkey_pressed)
        self._start_background_watcher()
        # Las tier lists por línea alimentan los roles viables de cada campeón
        threading.Thread(target=self._lolalytics.prefetch_lane_tierlists, daemon=True).start()

    # ------------------------------------------------------------- ventana

    def _on_hotkey_pressed(self):
        log.info("Atajo global %s: alternando ventana", self._hotkey_mgr.get_current_hotkey().upper())
        self.toggle_main_window()

    @staticmethod
    def _find_main_hwnd() -> int:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            return hwnd
        found: List[int] = []

        def enum_wnd(h, _):
            length = user32.GetWindowTextLengthW(h)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(h, buf, length + 1)
                if "LoL Companion" in buf.value:
                    found.append(h)
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.EnumWindows(WNDENUMPROC(enum_wnd), 0)
        return found[0] if found else 0

    def toggle_main_window(self):
        """
        Trae la ventana al frente por encima del juego o la minimiza si ya está activa.
        Se pone TOPMOST solo un instante para pasar por encima del juego en modo sin bordes y
        luego se quita: así la ventana no queda "siempre encima" de todo lo demás.
        """
        user32 = ctypes.windll.user32
        hwnd = self._find_main_hwnd()
        if not hwnd:
            log.warning("Ventana principal de LoL Companion no encontrada.")
            return

        if user32.GetForegroundWindow() == hwnd and not user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_MINIMIZE)
            log.info("Minimizando LoL Companion (volviendo al juego)")
            return

        user32.AllowSetForegroundWindow(-1)
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW)
        user32.SetForegroundWindow(hwnd)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW)
        log.info("LoL Companion traído al frente")

    def get_configured_hotkey(self) -> str:
        """Devuelve la tecla de acceso rápido configurada actualmente."""
        return self._hotkey_mgr.get_current_hotkey()

    def set_hotkey_config(self, combo_str: str) -> bool:
        """Actualiza la tecla de acceso rápido global para abrir la app."""
        return self._hotkey_mgr.set_hotkey(combo_str)

    # --------------------------------------------------------- Lolalytics

    def get_tierlist(self, lane: str = "all") -> Dict[str, Any]:
        """Obtiene la Tier List de Lolalytics."""
        return self._lolalytics.get_tierlist(lane=lane)

    def get_champion_build(self, champion_name: str, lane: str = "") -> Dict[str, Any]:
        """Obtiene la build completa (runas e items) de un campeón para un rol opcional."""
        build = self._lolalytics.get_champion_build(champion_name, lane=normalize_lane(lane))
        # Versión e iconos de Data Dragon (copia: la build cacheada no se modifica)
        return {**build, "ddragon_version": get_ddragon().version, "icons": self._build_icons(build)}

    @staticmethod
    def _build_icons(build: Dict[str, Any]) -> Dict[str, Dict[str, Optional[str]]]:
        """URLs de iconos, por ID, de las runas, fragmentos, ramas y hechizos de una build."""
        dd = get_ddragon()
        icons: Dict[str, Dict[str, Optional[str]]] = {"perks": {}, "styles": {}, "spells": {}}
        for variant in ("most_popular", "highest_winrate"):
            data = build.get(variant) or {}
            runes = data.get("runes", {})
            for perk in runes.get("primary_runes", []) + runes.get("secondary_runes", []) + runes.get("shards", []):
                icons["perks"][str(perk["id"])] = dd.perk_icon_url(perk["id"])
            for style_id in (runes.get("primary_style_id"), runes.get("sub_style_id")):
                icons["styles"][str(style_id)] = dd.style_icon_url(style_id)
            for spell in data.get("summoner_spells", []):
                icons["spells"][str(spell["id"])] = dd.spell_icon_url(spell["id"])
        return icons

    def get_champion_roles(self, champion_name: str) -> List[str]:
        """Roles viables del campeón según las tier lists por línea (ej: Lux -> ['support', 'middle'])."""
        return self._lolalytics.get_champion_viable_roles(champion_name)

    def get_matchup(self, my_champion: str, enemy_champion: str, lane: str = "") -> Dict[str, Any]:
        """Obtiene el análisis de enfrentamiento directo entre dos campeones."""
        return self._lolalytics.get_matchup_analysis(my_champion, enemy_champion, lane or None)

    def get_champion_counters(self, champion_name: str, lane: str = "") -> Dict[str, Any]:
        """Obtiene la lista de los mejores y peores enfrentamientos (counters) de un campeón."""
        return self._lolalytics.get_champion_counters(champion_name, lane or None)

    # ------------------------------------------------- runas e Item Sets

    def _apply_build_for(self, champion_name: str, champion_id: Optional[int], role: Optional[str],
                         inject_all_roles: bool = True) -> bool:
        """Inyecta la página de runas del rol y los Item Sets (de ese rol o de todos los viables)."""
        lane = normalize_lane(role)
        champion_id = champion_id or self._lcu.get_champion_id(champion_name) or 0
        with self._apply_lock:
            build = self._lolalytics.get_champion_build(champion_name, lane=lane)
            payload = build["most_popular"]["runes"]["lcu_payload"]
            rune_ok = self._lcu.apply_rune_page(payload["name"], payload["primaryStyleId"],
                                                payload["subStyleId"], payload["selectedPerkIds"])
            if inject_all_roles:
                multi = self._lolalytics.get_champion_multi_builds(champion_name, requested_lane=lane)
                self._lcu.inject_multi_build_item_sets(champion_name, champion_id, multi, active_role=lane or "")
            else:
                self._lcu.inject_item_set_for_champion(champion_name, champion_id, build, role_name=lane or "")
        return rune_ok

    def apply_runes_and_items(self, champion_name: str, lane: str = "", inject_all_roles: bool = True) -> bool:
        """Inyecta tanto la página de runas del rol actual como los Item Sets multi-rol en la tienda de LoL."""
        try:
            return self._apply_build_for(champion_name, None, lane, inject_all_roles)
        except Exception:
            log.exception("Error al aplicar runas e items de %s", champion_name)
            return False

    def apply_runes(self, page_name: str, primary_style_id: int, sub_style_id: int, selected_perk_ids: List[int]) -> bool:
        """Inyecta una página de runas directamente en el cliente de LoL."""
        return self._lcu.apply_rune_page(page_name, primary_style_id, sub_style_id, selected_perk_ids)

    def set_auto_runes(self, enabled: bool):
        """Activa o desactiva el inyector automático de runas."""
        self._auto_runes_enabled = bool(enabled)
        log.info("Auto-Runas: %s", "ACTIVADO" if enabled else "DESACTIVADO")

    def _handle_champ_select(self, session: Optional[Dict[str, Any]]):
        """
        Reacciona a un cambio de la selección de campeones (llega por WebSocket o por polling):
        al fijar campeón, inyecta sus runas e Item Sets una sola vez.
        """
        if not session:
            self._last_applied_champ_id = None
            return
        if not self._auto_runes_enabled:
            return
        status = self._lcu.get_my_champ_select_status(session)
        if not status or not status.get("is_locked_in"):
            return
        champ_id, champ_name = status.get("champion_id"), status.get("champion_name")
        if not champ_id or not champ_name or champ_id == self._last_applied_champ_id:
            return

        self._last_applied_champ_id = champ_id
        log.info("Lock-in: %s (%s). Inyectando runas e Item Sets...", champ_name, status.get("role"))

        def job():
            try:
                self._apply_build_for(champ_name, champ_id, status.get("role"))
            except Exception:
                log.exception("Error inyectando la build de %s", champ_name)
                self._last_applied_champ_id = None  # permitir reintentar en el siguiente evento

        self._apply_executor.submit(job)

    # ------------------------------------------------------ estado cliente

    def _ws_connected(self) -> bool:
        return bool(self._ws_client and self._ws_client.connected)

    def _current_phase(self) -> Optional[str]:
        """Fase del cliente: la que mantienen los eventos del WebSocket o, si no hay WebSocket, por HTTP."""
        if self._ws_connected() and self._phase is not None:
            return self._phase
        phase = self._lcu.request("GET", "/lol-gameflow/v1/gameflow-phase")
        self._phase = phase if isinstance(phase, str) else None
        return self._phase

    def _summoner_summary(self) -> Optional[Dict[str, str]]:
        cached = self._summoner_cache.get("me")
        if cached is not None:
            return cached
        summoner = self._lcu.get_current_summoner()
        if not summoner:
            return None
        name = summoner.get("gameName") or summoner.get("displayName", "Invocador")
        tag = summoner.get("tagLine", "")
        rank_str = "Unranked"
        if summoner.get("puuid"):
            ranked = self._lcu.request("GET", f"/lol-ranked/v1/ranked-stats/{summoner['puuid']}") or {}
            soloq = (ranked.get("queueMap") or {}).get("RANKED_SOLO_5x5") or {}
            if soloq.get("tier") and soloq["tier"] != "UNRANKED":
                rank_str = f"{soloq['tier']} {soloq.get('division', '')} ({soloq.get('leaguePoints', 0)} LP)"
        summary = {"summoner_name": f"{name}#{tag}" if tag else name, "soloq_rank": rank_str}
        self._summoner_cache.set("me", summary)
        return summary

    def get_client_status(self) -> Dict[str, Any]:
        """Estado de la conexión con el cliente de LoL (la interfaz lo consulta cada pocos segundos)."""
        if not self._lcu.session and not self._lcu.connect():
            self._summoner_cache.clear()
            return {"connected": False}

        summary = self._summoner_summary()
        if not summary:
            self._summoner_cache.clear()
            return {"connected": False}

        phase = self._current_phase()
        in_game = phase in IN_GAME_PHASES
        if not in_game and phase not in ("ChampSelect", "Lobby", "Matchmaking", "ReadyCheck"):
            in_game = self._scout.is_in_game_live()

        return {
            "connected": True,
            **summary,
            "game_phase": phase,
            "in_champ_select": phase == "ChampSelect",
            "in_game": in_game,
        }

    # -------------------------------------------------- scouting y perfil

    def get_lobby_scout(self, force: bool = False) -> Dict[str, Any]:
        """Scoutea a los jugadores de la partida activa (Champ Select o Pantalla de Carga / In-Game)."""
        return self._scout.scout_active_match(force=force)

    def get_user_profile(self) -> Dict[str, Any]:
        """Obtiene el perfil completo del invocador e historial de partidas estilo OP.GG."""
        return self._profile_service.get_full_profile()

    def get_postgame_autopsy(self, force: bool = False) -> Dict[str, Any]:
        """Obtiene la autopsia táctica y medallas de rendimiento de la última partida."""
        return self._postgame_service.analyze_last_game(force=force)

    # ------------------------------------------------------- vigilancia

    def _on_lcu_event(self, uri: str, data: Any, event_type: str):
        """Eventos del WebSocket del LCU (ya filtrados a champ select y fase del cliente)."""
        if uri.startswith("/lol-gameflow/v1/gameflow-phase"):
            self._phase = data if isinstance(data, str) else None
        elif uri.startswith("/lol-champ-select/v1/session"):
            self._handle_champ_select(None if event_type == "Delete" else data)

    def _start_background_watcher(self):
        """
        Escucha el WebSocket del LCU (eventos push). Mientras el WebSocket no esté conectado
        (cliente cerrado, reinicio, websocket-client no instalado) se hace polling HTTP cada 3 s.
        """
        def watcher_loop():
            while True:
                try:
                    if self._lcu.session or self._lcu.connect():
                        if not self._ws_client:
                            self._ws_client = self._lcu.start_websocket_listener(
                                self._on_lcu_event, events=(EVENT_CHAMP_SELECT, EVENT_GAMEFLOW_PHASE))
                        if not self._ws_connected():
                            self._phase = None
                            if self._auto_runes_enabled:
                                self._handle_champ_select(self._lcu.get_champ_select_session())
                except Exception:
                    log.exception("Error en el vigilante del cliente LoL")
                time.sleep(POLL_INTERVAL)

        threading.Thread(target=watcher_loop, daemon=True, name="lcu-watcher").start()


def get_base_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.dirname(os.path.abspath(__file__))


def main():
    log_path = setup_logging()
    log.info("Iniciando LoL Companion (log: %s)", log_path)
    api = AppAPI()
    html_file = os.path.join(get_base_dir(), "gui", "index.html")

    window = webview.create_window(
        title=WINDOW_TITLE,
        url=html_file,
        js_api=api,
        width=1340,
        height=820,
        min_size=(1080, 640),
        background_color="#0b0e14"
    )
    api._window = window
    webview.start(debug=False)


if __name__ == "__main__":
    main()
