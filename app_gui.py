import os
import sys
import time
import ctypes
from ctypes import wintypes
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List, Optional, Tuple

import webview

from ai_history import AIHistory
from companion import CompanionViews, favorite_build, patch_delta
from app_logging import setup_logging
from cache import TTLCache
from config import get_setting, set_setting
from ddragon import get_ddragon
from game_plan import GamePlanService
import match_advice as tactics
from build_advice import enrich_build
from hotkey_manager import GlobalHotkeyManager
from lcu_connector import LCUConnector, EVENT_CHAMP_SELECT, EVENT_GAMEFLOW_PHASE
from lolalytics import LolalyticsClient
from pick_advisor import PickAdvisor
from draft_verdict import analyze_draft, parse_final_draft, verdict_summary
from live_build import live_alerts, next_purchase, parse_game
from postgame_service import PostGameService
from profile_service import ProfileService
from roles import normalize_lane
from scout import ScoutService, IN_GAME_PHASES
from snapshots import SnapshotStore

log = logging.getLogger("app")

WINDOW_TITLE = "LoL Companion - Lolalytics & LCU"
POLL_INTERVAL = 3.0
SINGLE_INSTANCE_MUTEX = "Local\\LoLCompanion_SingleInstance"

# Constantes Win32 (64-bit safe)
SW_MINIMIZE, SW_RESTORE = 6, 9
HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE, SWP_NOMOVE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0040
ERROR_ALREADY_EXISTS = 183

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.FindWindowW.restype = wintypes.HWND
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
_user32.SetWindowPos.restype = wintypes.BOOL
_user32.BringWindowToTop.argtypes = [wintypes.HWND]
_user32.BringWindowToTop.restype = wintypes.BOOL
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL
_user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32.AttachThreadInput.restype = wintypes.BOOL
_user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
_user32.SwitchToThisWindow.restype = None
_user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
_user32.keybd_event.restype = None

_kernel32.GetCurrentThreadId.argtypes = []
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def _acquire_single_instance_mutex(name: str = SINGLE_INSTANCE_MUTEX) -> Tuple[Optional[int], bool]:
    """Intenta adquirir el mutex de instancia única. Devuelve (handle, already_running)."""
    ctypes.set_last_error(0)
    handle = _kernel32.CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if not handle:
        return None, False
    if err == ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return None, True
    return handle, False


def _release_single_instance_mutex(handle: Optional[int]) -> None:
    if handle:
        try:
            _kernel32.CloseHandle(handle)
        except Exception:
            pass


class AppAPI(CompanionViews):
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
        # Cada consejo de la IA queda guardado con su modelo; al terminar la partida se le suma el resultado
        self._ai_history = AIHistory()
        self._ai_history_checked = 0.0
        # La IA parte de la build de Lolalytics de tu campeón para recomendar objetos según los rivales
        self._game_plan = GamePlanService(
            build_provider=lambda champ, role: self._lolalytics.get_champion_build(champ, lane=normalize_lane(role)),
            aram_build_provider=lambda champ: self._lolalytics.get_aram_build(champ),
            history=self._ai_history)
        # Último resultado del scouting: la estrategia se genera a partir de él sin volver a escanear
        self._last_scout: Optional[Dict[str, Any]] = None
        self._last_plan: Optional[Dict[str, Any]] = None
        # Asesor de picks: listas locales al instante; la IA se pide en segundo plano por estado del draft
        self._pick_advisor = PickAdvisor(self._lcu, self._lolalytics)
        self._pick_ai: Dict[str, Dict[str, Any]] = {}   # draft_key -> respuesta de la IA
        self._pick_ai_pending: set = set()
        self._pick_ai_errors: Dict[str, Dict[str, Any]] = {}  # draft_key -> último error (el botón reintenta)
        self._pick_lock = threading.Lock()
        self._pick_session = None        # gameId de la selección de campeones actual
        self._pick_auto_done = False     # la IA automática ya se pidió en tu turno de esta selección
        # Veredicto del draft (10 campeones fijados): local + una consulta a la IA por selección
        self._verdict_lock = threading.Lock()
        self._verdict_local: Dict[str, Dict[str, Any]] = {}   # draft_key -> veredicto local
        self._verdict_ai: Dict[str, Dict[str, Any]] = {}      # draft_key -> respuesta (o error) de la IA
        self._verdict_pending: set = set()
        self._verdict_bg_keys: set = set()
        self._verdict_session = None
        self._verdict_auto_done = False
        self._verdict_auto_my_pick = None
        self._last_verdict: Optional[Dict[str, Any]] = None   # para la estrategia de la pantalla de carga
        # Lo último que se mostró del draft (picks y veredicto): se guarda con la partida para seguir viéndolo
        self._draft_memory: Dict[str, Any] = {}
        # Últimas vistas guardadas en disco: se muestran con el cliente cerrado o al terminar la partida
        self._profile_snapshot = SnapshotStore("last_profile")
        self._postgame_snapshot = SnapshotStore("last_postgame")
        self._game_snapshot = SnapshotStore("last_game")
        self._showing_last_game = False
        self._auto_runes_enabled = bool(get_setting("auto_runes", True))
        self._apply_notice = None
        self._last_applied_key: Optional[tuple] = None
        self._apply_state_lock = threading.Lock()
        self._window = None
        self._ws_client = None
        # Fase del cliente que mantienen los eventos del WebSocket (None = desconocida)
        self._phase: Optional[str] = None
        # Nombre y rango del invocador: cambian muy poco, no hace falta pedirlos cada 3 s
        self._summoner_cache = TTLCache(ttl_seconds=60, max_entries=4)
        # Un solo hilo para inyectar runas: los eventos del WebSocket no se bloquean y no hay inyecciones simultáneas
        self._apply_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="auto-runes")
        self._apply_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._shutdown_done = False

        self._hotkey_mgr = GlobalHotkeyManager(on_hotkey_callback=self._on_hotkey_pressed)
        self._start_background_watcher()
        # Las tier lists por línea alimentan los roles viables de cada campeón
        threading.Thread(target=self._lolalytics.prefetch_lane_tierlists, daemon=True).start()

    # ------------------------------------------------------------- ventana

    def _on_hotkey_pressed(self):
        log.info("Atajo global %s: alternando ventana", self._hotkey_mgr.get_current_hotkey().upper())
        self.toggle_main_window()

    @staticmethod
    def _window_pid(hwnd: int) -> int:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    @classmethod
    def _find_main_hwnd(cls, own_process_only: bool = True) -> int:
        my_pid = os.getpid()
        hwnd = _user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd and (not own_process_only or cls._window_pid(hwnd) == my_pid):
            return int(hwnd)
        found: List[int] = []

        def enum_wnd(h, _):
            if own_process_only and cls._window_pid(h) != my_pid:
                return True
            if not _user32.IsWindowVisible(h):
                return True
            length = _user32.GetWindowTextLengthW(h)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                _user32.GetWindowTextW(h, buf, length + 1)
                if "LoL Companion" in buf.value:
                    found.append(int(h))
                    return False
            return True

        _user32.EnumWindows(WNDENUMPROC(enum_wnd), 0)
        return found[0] if found else 0

    def _on_ui_thread(self, fn) -> bool:
        """Ejecuta fn en el hilo de la interfaz (WinForms). False si no se pudo."""
        try:
            from webview.platforms import winforms
            form = winforms.BrowserView.instances.get(self._window.uid) if self._window else None
            if form is None:
                return False
            form.Invoke(winforms.Func[winforms.Type](lambda: fn(form, winforms)))
            return True
        except Exception as e:
            log.debug("No se pudo ejecutar en el hilo de la interfaz: %s", e)
            return False

    @staticmethod
    def _restore_and_repaint(form, winforms):
        """
        Restaura el formulario desde su propio hilo y fuerza el repintado del WebView2: al restaurar
        una ventana minimizada, el WebView2 se quedaba en negro hasta recibir un clic.
        """
        if form.WindowState == winforms.WinForms.FormWindowState.Minimized:
            form.WindowState = winforms.WinForms.FormWindowState.Normal
        form.Activate()
        control = getattr(getattr(form, "browser", None), "webview", None)
        if control is not None:
            control.Visible = False
            control.Visible = True
            control.Focus()

    @staticmethod
    def _minimize(form, winforms):
        form.WindowState = winforms.WinForms.FormWindowState.Minimized

    @staticmethod
    def _force_foreground(hwnd: int) -> str:
        """
        Pone la ventana en primer plano aunque otra aplicación (el juego) tenga el foco.
        Windows bloquea que un proceso le quite el foco a otro, así que se escalan tres métodos
        (los mismos que usa AutoHotkey) y se devuelve el que funcionó, para el log:
        1. SetForegroundWindow enganchado a la cola de entrada de la ventana activa (AttachThreadInput).
        2. SwitchToThisWindow, la función que usa el propio Alt+Tab.
        3. Una pulsación de Alt sintética, que desbloquea el cambio de foco.
        """
        def is_front() -> bool:
            return _user32.GetForegroundWindow() == hwnd

        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, SW_RESTORE)
        # TOPMOST solo un instante para pasar por encima del juego sin quedar "siempre encima"
        _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW)
        try:
            foreground = _user32.GetForegroundWindow()
            fg_thread = _user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
            my_thread = _kernel32.GetCurrentThreadId()
            attached = bool(fg_thread and fg_thread != my_thread and _user32.AttachThreadInput(my_thread, fg_thread, True))
            try:
                _user32.BringWindowToTop(hwnd)
                _user32.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    _user32.AttachThreadInput(my_thread, fg_thread, False)
            if is_front():
                return "AttachThreadInput"

            _user32.SwitchToThisWindow(hwnd, True)
            time.sleep(0.05)
            if is_front():
                return "SwitchToThisWindow"

            VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x0002
            _user32.keybd_event(VK_MENU, 0, 0, 0)
            _user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            _user32.SetForegroundWindow(hwnd)
            time.sleep(0.05)
            return "Alt" if is_front() else "ninguno"
        finally:
            _user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW)

    def toggle_main_window(self):
        """Trae la ventana al frente por encima del juego o la minimiza si ya está activa."""
        hwnd = self._find_main_hwnd()
        if not hwnd:
            log.warning("Ventana principal de LoL Companion no encontrada.")
            return

        if _user32.GetForegroundWindow() == hwnd and not _user32.IsIconic(hwnd):
            if not self._on_ui_thread(self._minimize):
                _user32.ShowWindow(hwnd, SW_MINIMIZE)
            log.info("Minimizando LoL Companion (volviendo al juego)")
            return

        method = self._force_foreground(hwnd)
        self._on_ui_thread(self._restore_and_repaint)
        log.info("LoL Companion traído al frente (método: %s, en primer plano: %s)",
                 method, _user32.GetForegroundWindow() == hwnd)

    def get_configured_hotkey(self) -> str:
        """Devuelve la tecla de acceso rápido configurada actualmente."""
        return self._hotkey_mgr.get_current_hotkey()

    def set_hotkey_config(self, combo_str: str) -> bool:
        """Actualiza la tecla de acceso rápido global para abrir la app."""
        return self._hotkey_mgr.set_hotkey(combo_str)

    # --------------------------------------------------------- Lolalytics

    def get_tierlist(self, lane: str = "all") -> Dict[str, Any]:
        """Obtiene la Tier List de Lolalytics."""
        data = self._lolalytics.get_tierlist(lane=lane)
        return patch_delta(data) if lane == "all" else data

    def get_champion_build(self, champion_name: str, lane: str = "") -> Dict[str, Any]:
        """Obtiene la build completa (runas e items) de un campeón para un rol opcional."""
        build = (self._lolalytics.get_aram_build(champion_name) if lane == "aram" else
                 self._lolalytics.get_champion_build(champion_name, lane=normalize_lane(lane)))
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

    COUNTER_EXPLORER_SIZE = 5        # rivales en cada lista del explorador de counters (pestaña Matchups)

    def get_champion_counters(self, champion_name: str, lane: str = "") -> Dict[str, Any]:
        """
        Explorador de counters de la pestaña Matchups: los rivales que más le ganan (worst) y a los que más les
        gana (best), con el winrate combinando parches y lo de cada parche. Sin línea, la de Lolalytics por
        defecto, igual que la comparación 1v1 (así las dos usan las mismas páginas descargadas).
        """
        profile = self._counter_profile(champion_name, normalize_lane(lane))
        if profile["status"] != "ok":
            raise RuntimeError(profile["message"])

        def entry(r):
            return {"name": r["name"], "avatar_url": r["avatar_url"], "winrate": r["combined"],
                    "games": r["total_games"], "current_winrate": r["winrate"], "patches": r["patches"]}
        size = self.COUNTER_EXPLORER_SIZE
        return {"champion": champion_name, "patch": profile["patch"], "patches": profile["patches"],
                "worst": [entry(r) for r in profile["worst"][:size]],
                "best": [entry(r) for r in profile["best"][:size]]}

    COUNTER_PROFILE_SIZE = 8         # rivales en «le gana» y «le cuesta»
    COUNTER_PROFILE_MIN_GAMES = 100  # partidas (efectivas, combinando parches) mínimas para esas listas...
    COUNTER_PROFILE_MIN_SHARE = 0.003  # ...y al menos el 0,3% de las partidas de la línea en esos parches (deja
                                       # fuera los picks rarísimos, como Ziggs support, que tienen pocas partidas)

    def get_champion_counter_profile(self, champion_name: str, lane: str = "") -> Dict[str, Any]:
        """
        Perfil de counters para la pestaña de builds: los rivales de la línea contra los que más gana y más
        pierde (winrate combinando el parche actual con los anteriores, con partidas suficientes) y la tabla
        completa: el combinado, lo de cada parche y las columnas de Lolalytics del actual (WR vs, WR de todos
        contra ese rival, Δ1, Δ2 y partidas). Sin línea concreta se usa la principal del campeón.
        """
        lane = normalize_lane(lane)
        if not lane:
            try:
                roles = self._lolalytics.get_champion_viable_roles(champion_name) or []
            except Exception:
                log.exception("Sin roles viables de %s", champion_name)
                roles = []
            lane = normalize_lane(roles[0]) if roles else None
        return self._counter_profile(champion_name, lane)

    def _counter_profile(self, champion_name: str, lane: Optional[str]) -> Dict[str, Any]:
        """get_champion_counter_profile con la línea ya decidida (None: la de Lolalytics por defecto)."""
        try:
            data = self._lolalytics.get_champion_matchups(champion_name, lane)
        except Exception:
            log.exception("Error obteniendo los counters de %s", champion_name)
            return {"status": "error", "message": f"No se pudieron cargar los counters de {champion_name}."}
        try:   # la página del parche actual (ya en caché): Δ1, Δ2 y WR de todos solo existen ahí
            current = {r["name"]: r for r in self._lolalytics.get_champion_counters(champion_name, lane).get("rows") or []
                       if r.get("name")}
        except Exception:
            current = {}   # parche recién salido: aún sin datos del actual

        matchups = data.get("matchups") or {}
        # Los picks rarísimos (como Ziggs support) se dejan fuera de las listas por su parte de las partidas
        total = sum(m.get("total_games") or 0 for m in matchups.values())
        min_share_games = round(total * self.COUNTER_PROFILE_MIN_SHARE)
        rows = []
        for name, m in matchups.items():
            cur = current.get(name) or {}
            slug = cur.get("slug") or m.get("slug") or "".join(ch for ch in name.lower() if ch.isalnum())
            rows.append({
                "name": name, "slug": slug, "avatar_url": f"https://cdn5.lolalytics.com/champx46/{slug}.webp",
                "combined": m["winrate"], "combined_games": m["games"], "total_games": m.get("total_games") or 0,
                "patches": m.get("patches") or [], "change": m.get("change"),
                "winrate": cur.get("winrate"), "all_winrate": cur.get("all_winrate"), "delta1": cur.get("delta1"),
                "delta2": cur.get("delta2"), "games": cur.get("games") or 0,
                "reliable": m["games"] >= self.COUNTER_PROFILE_MIN_GAMES and (m.get("total_games") or 0) >= min_share_games,
            })
        reliable = [r for r in rows if r["reliable"]] or rows
        size = self.COUNTER_PROFILE_SIZE
        return {"status": "ok", "champion": champion_name, "lane": lane, "patch": data.get("patch"),
                "patches": data.get("patches") or [], "min_games": self.COUNTER_PROFILE_MIN_GAMES,
                "best": sorted(reliable, key=lambda r: -r["combined"])[:size],
                "worst": sorted(reliable, key=lambda r: r["combined"])[:size],
                "rows": sorted(rows, key=lambda r: -r["total_games"])}

    # ------------------------------------------------- runas e Item Sets

    def _apply_build_for(self, champion_name, champion_id, role, inject_all_roles=True, aram=False):
        result = self._install_build(champion_name, champion_id, role, inject_all_roles, aram)
        self._apply_notice = {**result, "at": time.time()}
        # Evitar repetir una operación parcial en cada evento de selección.
        return result["runes"] or result["items"]

    def _install_build(self, champion_name, champion_id, role, multi, aram, choice=None):
        from build_install import install_build
        with self._apply_lock:
            return install_build(self._lcu, self._lolalytics, champion_name, champion_id,
                                 normalize_lane(role), multi, aram, choice)

    def apply_runes_and_items(self, champion_name: str, lane: str = "", inject_all_roles: bool = True, choice=None) -> Dict[str, Any]:
        return self._install_build(champion_name, None, lane, inject_all_roles, lane == "aram", choice)

    def apply_runes(self, page_name: str, primary_style_id: int, sub_style_id: int, selected_perk_ids: List[int]) -> bool:
        """Inyecta una página de runas directamente en el cliente de LoL."""
        return self._lcu.apply_rune_page(page_name, primary_style_id, sub_style_id, selected_perk_ids)

    def get_auto_runes(self) -> bool:
        """Devuelve si el inyector automático de runas está activado."""
        return bool(self._auto_runes_enabled)

    def set_auto_runes(self, enabled: bool) -> bool:
        """Activa o desactiva el inyector automático de runas (persistido en config.json)."""
        self._auto_runes_enabled = bool(enabled)
        set_setting("auto_runes", self._auto_runes_enabled)
        log.info("Auto-Runas: %s", "ACTIVADO" if self._auto_runes_enabled else "DESACTIVADO")
        return self._auto_runes_enabled

    def _apply_rune_page_locked(self, payload: Dict[str, Any]) -> bool:
        """Aplica una página de runas serializada con _apply_lock para no pisarse con auto-runas."""
        lock = getattr(self, "_apply_lock", None)
        if lock is not None:
            with lock:
                return bool(self._lcu.apply_rune_page(
                    payload["name"], payload["primaryStyleId"], payload["subStyleId"], payload["selectedPerkIds"]))
        return bool(self._lcu.apply_rune_page(
            payload["name"], payload["primaryStyleId"], payload["subStyleId"], payload["selectedPerkIds"]))

    def _is_aram_champ_select(self, session: Dict[str, Any]) -> bool:
        """Si la selección es de ARAM (o ARAM: Mayhem): banquillo de ARAM o el Abismo según el cliente."""
        if session.get("benchEnabled"):
            return True
        try:
            return ScoutService._mode_from_gameflow(self._lcu.request("GET", "/lol-gameflow/v1/session")) == "ARAM"
        except Exception as e:
            log.warning("No se pudo leer el modo de juego de la selección: %s", e)
            return False

    def _handle_champ_select(self, session: Optional[Dict[str, Any]]):
        """
        Reacciona a un cambio de la selección de campeones (llega por WebSocket o por polling):
        - Al fijarse los 10 campeones, dispara el veredicto/runas de IA en segundo plano aunque el
          usuario esté en otra pestaña (Tier List, Builds...).
        - Al fijar tu campeón (o cambiar de campeón/rol por trade), inyecta runas e Item Sets una vez.
        """
        state_lock = getattr(self, "_apply_state_lock", None)
        if not session:
            if state_lock is not None:
                with state_lock:
                    self._last_applied_key = None
            else:
                self._last_applied_key = None
            return

        self._maybe_start_background_verdict(session)

        if not self._auto_runes_enabled:
            return
        status = self._lcu.get_my_champ_select_status(session)
        if not status or not status.get("is_locked_in"):
            return
        champ_id, champ_name = status.get("champion_id"), status.get("champion_name")
        role = status.get("role") or "all"
        if not champ_id or not champ_name:
            return
        apply_key = (champ_id, role)
        if state_lock is not None:
            with state_lock:
                if apply_key == self._last_applied_key:
                    return
                self._last_applied_key = apply_key
        else:
            if apply_key == getattr(self, "_last_applied_key", None):
                return
            self._last_applied_key = apply_key

        log.info("Lock-in: %s (%s). Inyectando runas e Item Sets...", champ_name, role)

        def job():
            ok = False
            try:
                if self._is_aram_champ_select(session):
                    log.info("Selección de ARAM: runas e Item Set de la build de ARAM de %s", champ_name)
                    ok = bool(self._apply_build_for(champ_name, champ_id, role, aram=True))
                else:
                    ok = bool(self._apply_build_for(champ_name, champ_id, role))
            except Exception:
                log.exception("Error inyectando la build de %s", champ_name)
            if not ok:
                # Permitir reintentar en el siguiente evento si el cliente falló al aplicar las runas
                if state_lock is not None:
                    with state_lock:
                        if self._last_applied_key == apply_key:
                            self._last_applied_key = None
                elif self._last_applied_key == apply_key:
                    self._last_applied_key = None

        self._apply_executor.submit(job)

    def _maybe_start_background_verdict(self, session: Dict[str, Any]) -> None:
        """
        Lanza el veredicto del draft (y las auto-runas de la IA) en segundo plano al cerrarse los
        10 picks, sin esperar a que el usuario abra la pestaña de Scouting.
        """
        if not getattr(self, "_game_plan", None) or not self._game_plan.is_configured():
            return
        try:
            draft = parse_final_draft(session, get_ddragon().champion_name)
        except Exception:
            return
        if not draft.get("ready"):
            return
        session_id = session.get("gameId") or "-"
        key = draft["draft_key"]
        my_pick = self._my_draft_identity(draft)
        bg_keys = getattr(self, "_verdict_bg_keys", None)
        with self._verdict_lock:
            same_session = session_id == self._verdict_session
            traded = bool(same_session and self._verdict_auto_done and my_pick
                          and getattr(self, "_verdict_auto_my_pick", None) not in (None, my_pick))
            need_auto = (not same_session) or (not self._verdict_auto_done) or traded
            if not need_auto or key in self._verdict_pending or key in self._verdict_ai:
                return
            if bg_keys is not None:
                if key in bg_keys:
                    return
                bg_keys.add(key)

        def run():
            try:
                self.get_draft_verdict(force_ai=False, session=session)
            except Exception:
                log.exception("Error calculando el veredicto en segundo plano")
            finally:
                if bg_keys is not None:
                    with self._verdict_lock:
                        bg_keys.discard(key)

        threading.Thread(target=run, daemon=True, name="bg-verdict").start()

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
            "apply_notice": getattr(self, "_apply_notice", None),
            "game_phase": phase,
            "in_champ_select": phase == "ChampSelect",
            "in_game": in_game,
        }

    # -------------------------------------------------- scouting y perfil

    def get_lobby_scout(self, force: bool = False) -> Dict[str, Any]:
        """Scoutea a los jugadores de la partida activa (Champ Select o Pantalla de Carga / In-Game)."""
        result = self._scout.scout_active_match(force=force)
        status = result.get("status")

        if status == "in_game":
            # Se guarda la partida (y su estrategia, si ya la había) para seguir viéndola al terminar
            previous = self._game_snapshot.load()
            prev = previous["data"] if previous else {}
            same_game = bool(previous) and self._matches_scout(prev, result)
            draft = self._merge_drafts(self._draft_for_game(self._game_key(result), result.get("game_id")),
                                       prev.get("draft") if same_game else None)
            if draft and (self._player_count(result) < 10 or any(not p.get("champion_name")
                          for side in ("allies", "enemies") for p in result.get(side) or [])):
                result = tactics.recover_roster(result, draft.get("verdict"), get_ddragon())
            if same_game and self._player_count(result) < self._player_count(prev):
                # Lista parcial (p. ej. al terminar la partida): se conserva la completa que ya estaba guardada
                result = {**{k: v for k, v in prev.items() if k not in ("game_plan", "draft", "game_key")},
                          "status": "in_game"}
            plan = prev.get("game_plan") if same_game else None
            self._game_snapshot.save({**result, "game_key": self._game_key(result), "game_plan": plan, "draft": draft})
        elif status in ("idle", "disconnected"):
            snapshot = self._game_snapshot.load()
            if snapshot:
                last = snapshot["data"]
                draft = dict(last.get("draft") or {})
                verdict = draft.get("verdict")
                if verdict:
                    last = tactics.recover_roster(last, verdict, get_ddragon())
                    draft["verdict"] = {**verdict, **{field: tactics.safe_verdict(verdict.get(field), verdict.get("lanes") or [])
                                                        for field in ("ai", "ai_previous")}}
                    last = {**last, "draft": draft}
                plan = last.get("game_plan") or {}
                if plan:
                    items = (GamePlanService.display_items(plan["items"], last.get("game_mode") or "")
                             if plan.get("items") else None)
                    context = GamePlanService.build_context({**last, "status": "in_game"})
                    if context:
                        dd = get_ddragon()
                        names = [p["champion"] for p in [context["me"], *context["allies"]]]
                        context["kits"] = dd.champion_kits(names + [p["champion"] for p in context["enemies"]], fetch=False)
                        items = enrich_build(items, dd, context["enemies"], names)
                        plan = tactics.review_plan({**plan, "items": items,
                                                    "priorities": plan.get("priorities") or tactics.priorities(context),
                                                    "combo": plan.get("combo") or tactics.combo(context)}, context)
                        plan = tactics.with_matchups(plan, context, draft.get("verdict"))
                    elif items:
                        plan = {**plan, "items": items}
                    last = {**last, "game_plan": plan}
                self._last_scout = {**last, "status": "in_game"}
                self._showing_last_game = True
                return {**last, "status": "last_game", "live_status": status, "saved_at": snapshot["saved_at"]}

        self._showing_last_game = False
        self._last_scout = result
        return result

    @staticmethod
    def _game_key(result: Dict[str, Any]) -> str:
        """Identifica una partida por sus campeones (el ID de partida no siempre está disponible)."""
        champs = sorted(str(p.get("champion_id") or p.get("champion_name")) for p in
                        (result.get("allies") or []) + (result.get("enemies") or []))
        return ",".join(champs)

    @staticmethod
    def _same_game(a: Optional[str], b: Optional[str]) -> bool:
        """
        Si dos claves de partida son la misma partida. En la pantalla de carga a veces falta algún jugador
        (p. ej. 5 aliados y 4 rivales), así que basta con que compartan al menos 8 de los campeones.
        """
        if not a or not b:
            return False
        if a == b:
            return True
        sa, sb = set(a.split(",")) - {"None", ""}, set(b.split(",")) - {"None", ""}
        small, big = sorted((sa, sb), key=len)
        return len(sa & sb) >= 8 or (len(small) >= 5 and small <= big)

    @staticmethod
    def _player_count(result: Dict[str, Any]) -> int:
        return len(result.get("allies") or []) + len(result.get("enemies") or [])

    @staticmethod
    def _merge_drafts(*drafts: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Junta picks y veredicto de varias fuentes, prefiriendo la vista que tenga análisis de la IA."""
        merged = {}
        for kind in ("picks", "verdict"):
            views = [d[kind] for d in drafts if d and d.get(kind)]
            with_ai = [v for v in views if v.get("ai") or v.get("ai_previous")]
            if views:
                merged[kind] = (with_ai or views)[0]
        return merged or None

    @classmethod
    def _matches_scout(cls, saved, current):
        if saved.get("account_key") and current.get("account_key") and saved["account_key"] != current["account_key"]:
            return False
        if saved.get("game_id") and current.get("game_id"):
            return str(saved["game_id"]) == str(current["game_id"])
        return cls._same_game(saved.get("game_key"), cls._game_key(current))

    def clear_last_game(self) -> bool:
        """Descarta la última partida guardada en Scouting."""
        if not self._showing_last_game:
            return False
        self._game_snapshot.clear()
        self._showing_last_game = False
        self._last_scout = None
        return True

    def get_riot_api_status(self, validate: bool = False) -> Dict[str, Any]:
        """Estado de la API key de Riot (configurada / válida / plataforma)."""
        try:
            return self._scout.riot_status(validate=validate)
        except Exception:
            log.exception("Error comprobando la API key de Riot")
            return {"configured": bool(self._scout.riot_api), "valid": False, "platform": None}

    def set_riot_api_key(self, api_key: str) -> Dict[str, Any]:
        """Guarda la API key de Riot en la configuración de usuario (APPDATA), la aplica y la valida. Vacía = quitarla."""
        api_key = (api_key or "").strip()
        if api_key and (not api_key.startswith("RGAPI-") or any(c.isspace() for c in api_key)):
            return {"configured": False, "valid": False, "platform": None,
                    "message": "La key de Riot debe empezar por RGAPI-."}
        if not set_setting("riot_api_key", api_key):
            return {"configured": bool(self._scout.riot_api), "valid": None, "platform": None,
                    "message": "No se pudo guardar la clave de Riot."}
        self._scout.set_api_key(api_key)
        log.info("API key de Riot %s", "actualizada" if api_key else "eliminada")
        return self.get_riot_api_status(validate=bool(api_key))

    def get_game_plan(self, force: bool = False) -> Dict[str, Any]:
        """Estrategia de partida (Gemini o Claude) para la partida que se acaba de scoutear."""
        try:
            if self._showing_last_game:
                # Partida terminada: se muestra la estrategia que tenía, sin pedir una nueva por su cuenta
                snapshot = self._game_snapshot.load()
                plan = snapshot["data"].get("game_plan") if snapshot else None
                if plan:
                    return {**plan, "cached": True}
                return {"status": "waiting",
                        "message": "Esta partida se guardó sin un plan de IA."}

            scout = self._last_scout or {}
            in_game = scout.get("status") == "in_game"
            if in_game and not force:
                waiting = self._auto_plan_gate(scout)
                if waiting:
                    return waiting

            profile_store = getattr(self, "_profile_snapshot", None)
            profile = (profile_store.load() or {}).get("data", {}) if profile_store else {}
            plan_scout = {**scout, "personal_context": tactics.personal_context(profile, scout)}
            if in_game:
                plan_scout["draft_verdict"] = self._verdict_for(scout)
            plan_scout["draft_data"] = self._matching_verdict(scout)
            result = self._game_plan.get_plan(plan_scout, force=force)
            # Un resultado tardío no debe sobrescribir el análisis de la siguiente partida.
            current = self._last_scout or {}
            if current is not scout and (current.get("status") != scout.get("status") or not self._matches_scout(
                    {"game_key": self._game_key(scout), "game_id": scout.get("game_id"),
                     "account_key": scout.get("account_key")}, current)):
                return {"status": "waiting", "message": "La partida cambió. Actualizando el plan…"}
            if result.get("status") == "ok":
                if result.get("cached") and result.get("timeline"):
                    ctx = GamePlanService.build_context(scout)
                    if ctx:
                        result = tactics.with_matchups(result, ctx, plan_scout["draft_data"])
                self._last_plan = result
            if in_game and result.get("status") in ("ok", "error"):
                self._plan_state(scout)["result"] = result
            if result.get("status") == "ok" and in_game:
                self._game_snapshot.update(game_plan={**{k: v for k, v in result.items() if k != "cached"},
                                                      "roles": self._roles_signature(scout)})
            return result
        except Exception:
            log.exception("Error generando la estrategia de partida")
            return {"status": "error", "message": "Error inesperado al generar la estrategia."}

    # Una sola consulta automática de estrategia por partida (cuota gratuita de Gemini). Si hay posiciones
    # deducidas, se espera un poco a que el juego confirme las reales antes de gastarla.
    POSITION_WAIT_SECONDS = 90

    @staticmethod
    def _roles_signature(scout: Dict[str, Any]) -> str:
        return ",".join(sorted(f"{p.get('champion_name')}:{p.get('assigned_position') or p.get('position') or ''}"
                               for p in (scout.get("allies") or []) + (scout.get("enemies") or [])))

    def _plan_state(self, scout: Dict[str, Any]) -> Dict[str, Any]:
        key = self._game_key(scout)
        state = getattr(self, "_auto_plan", None)
        if not state or not self._matches_scout(state, scout):
            state = self._auto_plan = {"game_key": key, "game_id": scout.get("game_id"),
                                      "account_key": scout.get("account_key"), "seen": time.time(), "result": None}
        return state

    def _auto_plan_gate(self, scout: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Para los refrescos automáticos en partida: devuelve lo ya generado (o el error) sin volver a llamar
        a la IA, o un "waiting" mientras se esperan las posiciones. None = se puede hacer la consulta.
        """
        state = self._plan_state(scout)
        snapshot = self._game_snapshot.load()
        stored = (snapshot["data"].get("game_plan")
                  if snapshot and self._matches_scout(snapshot["data"], scout) else None)
        if stored:
            roles_changed = bool(stored.get("roles")) and stored["roles"] != self._roles_signature(scout)
            if stored.get("timeline"):
                ctx = GamePlanService.build_context(scout)
                if ctx:
                    stored = tactics.with_matchups(stored, ctx, (snapshot["data"].get("draft") or {}).get("verdict"))
            return {**stored, "cached": True, "roles_changed": roles_changed or bool(stored.get("roles_changed"))}
        if state["result"] is not None:
            return {**state["result"], "cached": True}  # error de la consulta de esta partida: se reintenta con el botón
        players = (scout.get("allies") or []) + (scout.get("enemies") or [])
        if scout.get("game_mode") == "CLASSIC" and (len(players) < 10 or any(not p.get("champion_name") for p in players)):
            return {"status": "waiting", "message": "Esperando los diez campeones para evitar un plan incompleto. "
                    "Podés generarlo manualmente con los jugadores visibles."}
        if any(p.get("position_inferred") and not p.get("from_draft") for p in players) and time.time() - state["seen"] < self.POSITION_WAIT_SECONDS:
            return {"status": "waiting",
                    "message": "Esperando a que el juego confirme las posiciones de los rivales para generar la "
                               "estrategia (una sola consulta por partida). Pulsa «Generar ahora» si no quieres esperar."}
        return None

    def get_live_build(self) -> Dict[str, Any]:
        """
        Build en vivo durante la partida (sin IA): la próxima compra del orden de la build, qué objetos del orden
        ya tienes y avisos para adelantar un situacional. Usa la build de la IA de esta partida o, si no hay,
        la más jugada en Lolalytics. Fuera de una partida en curso devuelve "idle".
        """
        if self._showing_last_game:
            return {"status": "idle"}
        try:
            game = parse_game(self._scout.live_game_data())
            if not game:
                return {"status": "idle"}
            dd = get_ddragon()
            me = game["me"]
            scout = self._last_scout or {}
            user = next((p for p in scout.get("allies", []) if p.get("is_me")), {})
            if user.get("champion_name") and tactics.norm(user["champion_name"]) != tactics.norm(me["champion"]):
                return {"status": "idle"}
            mode = scout.get("game_mode") or ""
            plan = self._plan_for_current_game() or {}
            items = plan.get("items") or {}
            guidance = tactics.live_coaching(game, user.get("assigned_position"), plan, mode)
            order = [i["id"] for i in items.get("core") or []]
            if items.get("boots"):
                at = items.get("boots_after")
                order.insert(len(order) if at is None else min(at, len(order)), items["boots"]["id"])
            candidates = [i["id"] for i in items.get("situational") or []]
            source = "ia" if order else None
            base = self._live_base_build(me["champion"])
            if base:
                ids = lambda names: [i for i in (dd.item_id_by_name(n, (self._last_scout or {}).get("game_mode")) for n in names or []) if i]
                if not order:
                    order, source = ids(base.get("core")), "lolalytics"
                candidates += ids(base.get("situational"))
            order, candidates, changes = GamePlanService.adapt_inventory(order, candidates, items, me, user, mode)
            purchase = next_purchase(order, me["items"], game["gold"])
            alerts = live_alerts(game, candidates, dd.damage_type(me["champion_id"]), mode)
            for alert in alerts:
                if alert.get("item") and alert["item"] != purchase.get("target"):
                    alternative = next_purchase([alert["item"]], me["items"], game["gold"])
                    alert["missing"] = alternative.get("missing")
        except Exception:
            log.exception("Error calculando la build en vivo")
            return {"status": "idle"}

        def view(item_id: Optional[int]) -> Optional[Dict[str, Any]]:
            if not item_id:
                return None
            return {"id": item_id, "name": dd.item_name(item_id), "icon": dd.item_icon_url(item_id),
                    "gold": dd.item_gold(item_id)}
        return {
            "status": "ok", "source": source, "champion": me["champion"], "gold": game["gold"],
            "game_time": game["game_time"], "guidance": guidance, "changes": changes,
            "next": {**purchase, "target": view(purchase.get("target")),
                     "buy": [view(i) for i in purchase.get("buy") or []],
                     "progress": [{**p, **(view(p["id"]) or {})} for p in purchase["progress"]]},
            "alerts": [{**a, "item": view(a.get("item"))} for a in alerts],
        }

    def _plan_for_current_game(self) -> Optional[Dict[str, Any]]:
        """La estrategia (con su build) de la partida en curso; nunca la de una partida anterior."""
        scout = self._last_scout or {}
        snapshot = self._game_snapshot.load()
        if snapshot and scout.get("status") == "in_game" \
                and self._matches_scout(snapshot["data"], scout):
            return snapshot["data"].get("game_plan")
        return None

    def _live_base_build(self, champion: str) -> Optional[Dict[str, Any]]:
        """Core y situacionales más jugados de tu campeón en tu rol, o en ARAM (Lolalytics, cacheado)."""
        scout = self._last_scout or {}
        me = next((p for p in scout.get("allies") or [] if p.get("is_me")), {})
        role = me.get("assigned_position") or me.get("position") or None
        try:
            if (scout.get("game_mode") or "").upper() == "ARAM":
                build = self._lolalytics.get_aram_build(champion)
            else:
                build = self._lolalytics.get_champion_build(champion, lane=role)
        except Exception as e:
            log.warning("Sin build de Lolalytics para la build en vivo de %s: %s", champion, e)
            return None
        items = (build.get("most_popular") or {}).get("items") or {}
        names = lambda key: [i.get("name") for i in items.get(key) or [] if i.get("name")]
        return {"core": names("core"), "situational": names("situational")}

    def _current_plan(self) -> Optional[Dict[str, Any]]:
        """Última estrategia mostrada: la de la partida actual o, si terminó, la guardada."""
        if self._showing_last_game:
            snapshot = self._game_snapshot.load()
            return snapshot["data"].get("game_plan") if snapshot else None
        return getattr(self, "_last_plan", None)

    def _base_runes_for(self, verdict: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Página de runas de Lolalytics de tu campeón en tu línea (punto de partida de las runas de la IA)."""
        me = next((l for l in verdict.get("lanes") or [] if l.get("is_me")), None)
        if not me:
            return None
        try:
            build = self._lolalytics.get_champion_build(me["ally"], lane=me["lane"])
            build = favorite_build(build, me["ally"], me["lane"])
            return self._game_plan.base_rune_page((build.get("most_popular") or {}).get("runes"), me["ally"], me["lane_name"])
        except Exception as e:
            log.warning("Sin página base de runas para %s: %s", me.get("ally"), e)
            return None

    def apply_ai_runes(self) -> Dict[str, Any]:
        """Aplica en el cliente la página de runas que propuso la IA en el veredicto del draft actual."""
        session = self._lcu.get_champ_select_session()
        if not session:
            return {"ok": False, "message": "Las runas solo se pueden cambiar durante la selección de campeones."}
        session_id = session.get("gameId") or "-"
        verdict_lock = getattr(self, "_verdict_lock", None)
        if verdict_lock is not None:
            with verdict_lock:
                verdict = dict(getattr(self, "_last_verdict", None) or {})
                verdict_session = getattr(self, "_verdict_session", None)
        else:
            verdict = dict(getattr(self, "_last_verdict", None) or {})
            verdict_session = getattr(self, "_verdict_session", None)
        if verdict_session is not None and verdict_session != session_id:
            return {"ok": False, "message": "Espera al análisis de este draft antes de aplicar las runas de la IA."}
        runes = (verdict.get("ai") or {}).get("runes")
        if not runes:
            return {"ok": False, "message": "La IA todavía no propuso runas para este draft."}
        ok = self._apply_rune_page_locked(runes["lcu_payload"])
        if ok and verdict_lock is not None:
            draft_key = verdict.get("draft_key")
            updated_runes = {**runes, "applied": True, "applied_mode": "manual"}
            with verdict_lock:
                if self._last_verdict and self._last_verdict.get("draft_key") == draft_key and self._last_verdict.get("ai"):
                    self._last_verdict["ai"] = {**self._last_verdict["ai"], "runes": updated_runes}
                if draft_key and (self._verdict_ai.get(draft_key) or {}).get("status") == "ok":
                    self._verdict_ai[draft_key] = {**self._verdict_ai[draft_key], "runes": updated_runes}
                memory = getattr(self, "_draft_memory", None) or {}
                view = memory.get("verdict")
                if view and view.get("draft_key") == draft_key and view.get("ai"):
                    memory["verdict"] = {**view, "ai": {**view["ai"], "runes": updated_runes}}
        return {"ok": bool(ok), "message": "Runas de la IA aplicadas." if ok
                else "No se pudieron aplicar las runas: ¿está abierto el cliente de LoL?"}

    def inject_ai_item_set(self) -> Dict[str, Any]:
        """Inyecta en la tienda del juego la build que recomendó la IA (inicio, orden de compra y situacionales)."""
        if self._showing_last_game:
            return {"ok": False, "message": "La partida guardada es de solo lectura."}
        plan = self._current_plan()
        items = (plan or {}).get("items")
        scout = self._last_scout or {}
        me = next((p for p in scout.get("allies") or [] if p.get("is_me")), None)
        if not items or not me or not me.get("champion_name"):
            return {"ok": False, "message": "No hay una build de la IA para inyectar."}

        champ = me["champion_name"]
        enemies = ", ".join(e.get("champion_name") for e in scout.get("enemies") or [] if e.get("champion_name"))
        entry = lambda item: {"id": str(item["id"]), "count": int(item.get("count") or 1)}
        blocks = []
        skills = (items.get("skills") or {}).get("order")
        if items.get("starting"):
            title = "Inicio (IA)" + (f" · Habilidades {skills}" if skills else "")
            blocks.append({"type": title[:120], "items": [entry(i) for i in items["starting"]]})
        order = list(items.get("core") or [])
        boots = items.get("boots")
        if boots and items.get("boots_after") is None:
            # Builds guardadas con versiones anteriores: las botas van en su propio bloque
            blocks.append({"type": f"Botas (IA): {boots.get('reason', '')}"[:120], "items": [entry(boots)]})
        elif boots:
            order.insert(min(items["boots_after"], len(order)), boots)
        order = [i for i in order if not i.get("quest")]
        if order:
            ordered = items.get("boots_after") is not None
            blocks.append({"type": "Orden de compra (IA)" if ordered else "Core (IA)", "items": [entry(i) for i in order]})
        alternatives = [entry(i) for i in items.get("situational") or [] if not i.get("quest")]
        if alternatives:
            blocks.append({"type": f"Situacionales vs {enemies}"[:120], "items": alternatives})
        if items.get("options"):
            blocks.append({"type": "Otras opciones habituales (Lolalytics)", "items": [entry(i) for i in items["options"]]})
        title_prefix = f"IA - {champ}"
        ok = self._lcu.inject_custom_item_set(champ, self._lcu.get_champion_id(champ) or 0,
                                              title_prefix, f"{title_prefix} vs {enemies}"[:75], blocks,
                                              *(["ARAM"] if scout.get("game_mode") == "ARAM" else []))
        return {"ok": ok, "message": "Build de la IA añadida a la tienda (tecla P)." if ok
                else "No se pudo inyectar: ¿está abierto el cliente de LoL?"}

    def get_pick_advice(self, force_ai: bool = False) -> Dict[str, Any]:
        """
        Recomendaciones de pick para la selección de campeones actual: dos listas locales (meta y tu pool)
        y, si ya está, el análisis de la IA para este estado del draft. La IA se pide sola una vez, al llegar
        tu turno (o con force_ai, el botón) y llega en segundo plano: la interfaz consulta cada pocos segundos.
        Mientras se genera un análisis nuevo se sigue mostrando el último (ai_previous).
        """
        session = self._lcu.get_champ_select_session()
        if not session:
            return self._saved_draft_view("picks")
        try:
            advice = self._pick_advisor.analyze(session)
        except Exception:
            log.exception("Error calculando las recomendaciones de pick")
            return {"status": "error", "message": "No se pudieron calcular las recomendaciones."}
        if advice.get("status") != "ok":
            return advice

        key = advice["draft_key"]
        session_id = session.get("gameId") or "-"
        with self._pick_lock:
            if session_id != self._pick_session:
                # Nueva selección de campeones: nada de análisis de drafts anteriores
                self._pick_session, self._pick_auto_done = session_id, False
                self._pick_ai, self._pick_ai_errors = {}, {}
            auto = bool(advice.get("auto_ai")) and not self._pick_auto_done
            want_ai = (force_ai or auto) and self._game_plan.is_configured()
            if want_ai and auto:
                self._pick_auto_done = True
            if force_ai:
                self._pick_ai_errors.pop(key, None)
            if want_ai and key not in self._pick_ai and key not in self._pick_ai_pending and key not in self._pick_ai_errors:
                self._pick_ai_pending.add(key)
                threading.Thread(target=self._run_pick_ai, args=(key, advice, session_id), daemon=True,
                                 name="pick-ai").start()
            advice["ai"] = self._pick_ai.get(key)
            advice["ai_pending"] = key in self._pick_ai_pending
            advice["ai_error"] = self._pick_ai_errors.get(key)
            if advice["ai"] is None and self._pick_ai:
                # Mientras llega la del estado nuevo, se muestra la anterior marcada como desactualizada
                latest = max(self._pick_ai.values(), key=lambda r: r.get("generated_at", 0))
                advice["ai_previous"] = latest
        advice["ai_configured"] = self._game_plan.is_configured()
        self._remember_draft("picks", advice, session_id)
        return advice

    def hover_pick(self, champion: str) -> Dict[str, Any]:
        """
        Marca un campeón en tu pick pendiente (hover) para que lo vean tus aliados. Nunca lo fija:
        el cliente solo lo bloquea si tú pulsas «Fijar».
        """
        session = self._lcu.get_champ_select_session()
        if not session:
            return {"ok": False, "message": "Solo se puede durante la selección de campeones."}
        champion_id = get_ddragon().champion_id(champion or "")
        my_cell = session.get("localPlayerCellId")
        action = next((a for group in session.get("actions") or [] for a in group
                       if a.get("actorCellId") == my_cell and a.get("type") == "pick" and not a.get("completed")), None)
        if not champion_id:
            return {"ok": False, "message": f"No reconozco a {champion}."}
        if not action or action.get("id") is None:
            return {"ok": False, "message": "Ya fijaste tu campeón (o no tienes pick en esta selección)."}
        ok = self._lcu.request("PATCH", f"/lol-champ-select/v1/session/actions/{action['id']}",
                               json={"championId": champion_id})
        if ok is None:
            log.warning("No se pudo marcar a %s en la selección", champion)
            return {"ok": False, "message": f"El cliente no dejó marcar a {champion} (¿lo tienes disponible?)."}
        log.info("Hover en la selección: %s", champion)
        return {"ok": True, "message": f"👀 {champion} marcado para tu equipo (no está fijado)."}

    def _run_pick_ai(self, key: str, advice: Dict[str, Any], session_id: Any = None):
        try:
            result = self._game_plan.suggest_picks(advice)
        except Exception:
            log.exception("Error pidiendo los picks a la IA")
            result = {"status": "error", "message": "Error inesperado al analizar los picks."}
        with self._pick_lock:
            self._pick_ai_pending.discard(key)
            if session_id is not None and session_id != self._pick_session:
                return  # respuesta de una selección de campeones que ya terminó
            if result.get("status") == "ok":
                if len(self._pick_ai) > 30:
                    self._pick_ai.clear()
                self._pick_ai[key] = result
            else:
                if len(self._pick_ai_errors) > 30:
                    self._pick_ai_errors.clear()
                self._pick_ai_errors[key] = result

    @staticmethod
    def _my_draft_identity(draft: Dict[str, Any]) -> Optional[tuple]:
        me = next((p for p in draft.get("allies") or [] if p.get("is_me")), None)
        if not me or not me.get("champion_id"):
            return None
        return (me["champion_id"], me.get("position") or "")

    def get_draft_verdict(self, force_ai: bool = False, session: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Veredicto del draft cuando los 10 campeones están fijados: matchups línea por línea, composición
        y nota global (local, al instante) más la explicación de la IA, que se pide sola una vez por
        selección de campeones (o de nuevo si intercambias tu campeón/rol en FINALIZATION, o con force_ai).
        """
        session = session if session is not None else self._lcu.get_champ_select_session()
        if not session:
            return self._saved_draft_view("verdict")
        try:
            draft = parse_final_draft(session, get_ddragon().champion_name)
        except Exception:
            log.exception("Error leyendo el draft para el veredicto")
            return {"status": "error", "message": "No se pudo leer el draft."}
        if not draft["ready"]:
            return {"status": "waiting",
                    "message": "El veredicto del draft aparece cuando los 10 campeones estén fijados."}

        key = draft["draft_key"]
        session_id = session.get("gameId") or "-"
        my_pick = self._my_draft_identity(draft)
        with self._verdict_lock:
            if session_id != self._verdict_session:
                self._verdict_session, self._verdict_auto_done = session_id, False
                self._verdict_auto_my_pick = None
                self._verdict_local, self._verdict_ai = {}, {}
            verdict = self._verdict_local.get(key)
        if verdict is None:
            # Las habilidades de los 10 (para la IA) se descargan mientras se calcula el veredicto local
            champions = [p.get("champion_name") for p in draft["allies"] + draft["enemies"] if p.get("champion_name")]
            threading.Thread(target=self._prefetch_kits, args=(champions,), daemon=True, name="kits").start()
            try:
                verdict = analyze_draft(
                    draft,
                    lambda champ, lane: self._lolalytics.get_champion_matchups(champ, lane).get("matchups") or {},
                    self._scout._lane_pickrate)
            except Exception:
                log.exception("Error calculando el veredicto del draft")
                return {"status": "error", "message": "No se pudo calcular el veredicto del draft."}
            with self._verdict_lock:
                verdict["game_id"] = session.get("gameId")
                self._verdict_local[key] = verdict

        configured = self._game_plan.is_configured()
        with self._verdict_lock:
            traded_my_pick = bool(
                self._verdict_auto_done
                and my_pick
                and getattr(self, "_verdict_auto_my_pick", None) not in (None, my_pick)
            )
            auto = (not self._verdict_auto_done) or traded_my_pick
            if configured and (force_ai or auto) and key not in self._verdict_pending and (
                    force_ai or key not in self._verdict_ai):
                if auto:
                    self._verdict_auto_done = True
                    self._verdict_auto_my_pick = my_pick
                self._verdict_pending.add(key)
                threading.Thread(target=self._run_verdict_ai, args=(key, verdict, session_id), daemon=True,
                                 name="draft-ai").start()
            ai = self._verdict_ai.get(key)
            result = {**verdict, "ai_configured": configured, "ai_pending": key in self._verdict_pending,
                      "ai": ai if ai and ai.get("status") == "ok" else None,
                      "ai_error": ai if ai and ai.get("status") != "ok" else None}
            if result["ai"] is None:
                done = [r for r in self._verdict_ai.values() if r.get("status") == "ok"]
                if done:
                    result["ai_previous"] = max(done, key=lambda r: r.get("generated_at", 0))
            self._last_verdict = {**verdict, "ai": result["ai"] or result.get("ai_previous")}
        self._remember_draft("verdict", result, session_id, verdict["game_key"])
        return result

    @staticmethod
    def _prefetch_kits(champions: List[str]) -> None:
        """Adelanta la descarga de habilidades para la IA; si falla, la consulta las pide igual (o va sin ellas)."""
        try:
            get_ddragon().champion_kits(champions)
        except Exception as e:
            log.debug("No se pudieron adelantar las habilidades: %s", e)

    # ------------------------------------------- draft guardado con la partida

    DRAFT_MEMORY_SECONDS = 600  # sin veredicto (sin game_key), los picks valen para la partida que empiece pronto

    def _remember_draft(self, kind: str, view: Dict[str, Any], session_id: Any, game_key: Optional[str] = None):
        memory = getattr(self, "_draft_memory", None)
        if memory is None or memory.get("session") != session_id:
            memory = self._draft_memory = {"session": session_id}
        memory[kind] = view
        memory["updated"] = time.time()
        if game_key:
            memory["game_key"] = game_key

    def _draft_for_game(self, game_key: str, game_id=None) -> Optional[Dict[str, Any]]:
        """Picks y veredicto del draft que corresponde a esta partida (o None)."""
        memory = getattr(self, "_draft_memory", None) or {}
        if game_id and memory.get("session") not in (None, "-", 0) and str(memory["session"]) != str(game_id):
            return None
        if not (memory.get("picks") or memory.get("verdict")):
            return None
        # La selección de campeones va justo antes de la partida: el draft reciente es el de esta partida,
        # aunque la lista de jugadores llegue incompleta. Uno antiguo solo vale si coinciden los campeones.
        recent = time.time() - memory.get("updated", 0) <= self.DRAFT_MEMORY_SECONDS
        if not recent and not (memory.get("game_key") and self._same_game(memory["game_key"], game_key)):
            return None
        return {k: memory[k] for k in ("picks", "verdict") if memory.get(k)}

    def _saved_draft_view(self, kind: str) -> Dict[str, Any]:
        """Fuera de la selección: lo que se vio en el draft de la partida actual o de la última (solo lectura)."""
        scout = getattr(self, "_last_scout", None) or {}
        if scout.get("status") != "in_game":
            return {"status": "idle"}
        draft = None
        snapshot = self._game_snapshot.load()
        if snapshot and self._matches_scout(snapshot["data"], scout):
            draft = snapshot["data"].get("draft")
        draft = self._merge_drafts(draft, self._draft_for_game(self._game_key(scout), scout.get("game_id"))) or {}
        view = draft.get(kind)
        if not view or view.get("status") != "ok":
            return {"status": "idle"}
        return {**view, "frozen": True, "ai_pending": False,
                "earlier_analysis": bool(view.get("ai_previous") and not view.get("ai")),
                "ai": view.get("ai") or view.get("ai_previous"),
                "ai_previous": None, "ai_error": None}

    def _run_verdict_ai(self, key: str, verdict: Dict[str, Any], session_id: Any):
        try:
            result = self._game_plan.analyze_draft(verdict, self._base_runes_for(verdict))
        except Exception:
            log.exception("Error pidiendo el veredicto del draft a la IA")
            result = {"status": "error", "message": "Error inesperado al analizar el draft."}
        # Con «Auto-runas» activado, la página de la IA reemplaza a la de Lolalytics (aún en la selección)
        runes = result.get("runes") if result.get("status") == "ok" else None
        with self._verdict_lock:
            still_current = session_id == self._verdict_session
        in_champ_select = getattr(self, "_phase", None) in (None, "ChampSelect")
        if runes and getattr(self, "_auto_runes_enabled", False) and still_current and in_champ_select:
            ok = self._apply_rune_page_locked(runes["lcu_payload"])
            result["runes"] = {**runes, "applied": bool(ok), "applied_mode": "auto" if ok else None}
            log.info("Runas de la IA %s automáticamente", "aplicadas" if ok else "NO aplicadas")
        with self._verdict_lock:
            self._verdict_pending.discard(key)
            if session_id != self._verdict_session:
                return
            if result.get("status") != "ok" and (self._verdict_ai.get(key) or {}).get("status") == "ok":
                return  # un reintento fallido no borra el análisis que ya había
            self._verdict_ai[key] = result
            if result.get("status") == "ok" and self._last_verdict and self._last_verdict.get("draft_key") == key:
                self._last_verdict["ai"] = result
            memory = getattr(self, "_draft_memory", None) or {}
            view = memory.get("verdict")
            if result.get("status") == "ok" and view and view.get("draft_key") == key and memory.get("session") == session_id:
                # Si la respuesta llega con la selección ya cerrada, también queda guardada con la partida
                memory["verdict"] = {**view, "ai": result, "ai_pending": False, "ai_error": None}

    def _matching_verdict(self, scout: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        verdict = getattr(self, "_last_verdict", None)
        if not verdict:
            store = getattr(self, "_game_snapshot", None)
            saved = (store.load() or {}).get("data", {}) if store else {}
            if self._matches_scout(saved, scout):
                verdict = (saved.get("draft") or {}).get("verdict")
        if verdict and self._matches_scout(verdict, scout):
            sides = [({tactics.norm(p.get("champion_name") or get_ddragon().champion_name(p.get("champion_id")))
                       for p in scout.get(side, [])},
                      {tactics.norm(l.get(key)) for l in verdict.get("lanes", [])})
                     for side, key in (("allies", "ally"), ("enemies", "enemy"))]
            if all(live == draft for live, draft in sides):
                return verdict
        return None

    def _verdict_for(self, scout: Dict[str, Any]) -> Optional[str]:
        """Excluir el resumen de selección si el juego corrigió alguno de sus cruces."""
        verdict = self._matching_verdict(scout)
        if (not verdict or not isinstance(verdict.get("score"), (int, float))
                or any(not l.get("lane_name") or not l.get("label") or "winrate" not in l
                       for l in verdict.get("lanes") or [])):
            return None
        ctx = GamePlanService.build_context(scout)
        if ctx and any(pair.get("changed") for pair in tactics.lane_pairs(ctx, verdict).values()):
            return None
        return verdict_summary(verdict)

    def get_ai_status(self, validate: bool = False) -> Dict[str, Any]:
        """Estado de la IA (proveedor, modelo, si la key funciona, qué keys hay y los modelos para elegir)."""
        try:
            return self._game_plan.status(validate=validate)
        except Exception:
            log.exception("Error comprobando la API key de IA")
            return {"configured": self._game_plan.is_configured(), "provider": None, "model": None, "valid": None}

    def set_ai_model(self, model_id: str) -> Dict[str, Any]:
        """Cambia el modelo de IA (y con él el proveedor) desde el panel «🧠 IA»."""
        try:
            res = self._game_plan.select_model(str(model_id or ""))
            if res.get("ok"):
                # Al cambiar de modelo, permitir reintentar errores previos de picks y veredicto
                with self._pick_lock:
                    self._pick_ai_errors.clear()
                with self._verdict_lock:
                    for k, v in list(self._verdict_ai.items()):
                        if (v or {}).get("status") != "ok":
                            del self._verdict_ai[k]
            return res
        except Exception:
            log.exception("Error cambiando el modelo de IA")
            return {**self.get_ai_status(), "ok": False, "message": "No se pudo cambiar el modelo."}

    # Como mucho una lectura del historial de partidas por minuto para cerrar consultas de la IA
    AI_HISTORY_CHECK_SECONDS = 60

    def get_ai_history(self) -> Dict[str, Any]:
        """Resumen del historial de la IA: partidas con sus consejos, victorias y por modelo."""
        try:
            self._resolve_ai_history(force=True)
            summary = self._ai_history.summary()
            for stats in summary["by_model"]:
                stats["name"] = GamePlanService.model_name(stats["model"])
            return {"status": "ok", **summary}
        except Exception:
            log.exception("Error leyendo el historial de la IA")
            return {"status": "error"}

    def _resolve_ai_history_safe(self) -> None:
        try:
            self._resolve_ai_history()
        except Exception:
            log.exception("Error actualizando el historial de la IA")

    def _resolve_ai_history(self, force: bool = False) -> None:
        """Busca en el historial del cliente cómo terminaron las partidas de las consultas pendientes."""
        if not force and time.time() - self._ai_history_checked < self.AI_HISTORY_CHECK_SECONDS:
            return
        self._ai_history_checked = time.time()
        if not self._ai_history.pending():
            return
        games = self._recent_games()
        if games:
            resolved = self._ai_history.resolve(games)
            if resolved:
                log.info("Historial de la IA: %s consultas con resultado", resolved)

    def _recent_games(self, count: int = 20) -> Optional[List[Dict[str, Any]]]:
        """Últimas partidas del historial del cliente (para el historial de la IA); None si no se pudo leer."""
        if not (self._lcu.session and self._lcu.port) and not self._lcu.connect():
            return None
        me = self._lcu.get_current_summoner() or {}
        puuid = me.get("puuid")
        if not puuid:
            return None
        data = self._lcu.request("GET", f"/lol-match-history/v1/products/lol/{puuid}/matches"
                                        f"?begIndex=0&endIndex={count}")
        if not isinstance(data, dict):
            return None
        dd = get_ddragon()
        games = []
        for g in (data.get("games") or {}).get("games") or []:
            participants = g.get("participants") or []
            identity = next((i for i in g.get("participantIdentities") or []
                             if (i.get("player") or {}).get("puuid") == puuid), None)
            # El historial del cliente suele traer solo al jugador consultado (participants[0])
            local = next((p for p in participants if identity and p.get("participantId") == identity.get("participantId")),
                         participants[0] if participants else None)
            if not local or not g.get("gameCreation"):
                continue
            games.append({"game_id": g.get("gameId"), "created": g["gameCreation"] / 1000,
                          "duration": g.get("gameDuration") or 0, "queue": g.get("queueId"),
                          "champion": dd.champion_name(local.get("championId")),
                          "win": bool((local.get("stats") or {}).get("win"))})
        return games

    def set_ai_api_key(self, api_key: str) -> Dict[str, Any]:
        """
        Guarda una API key de IA en la configuración de usuario (APPDATA; persiste al recompilar). Se reconoce
        de qué proveedor es y se comprueba antes de guardarla: {"ok", "provider"} o {"ok": False, "message"}.
        """
        try:
            return self._game_plan.save_key(api_key)
        except Exception:
            log.exception("Error guardando la API key de IA")
            return {"ok": False, "message": "No se pudo guardar la key."}

    def get_user_profile(self) -> Dict[str, Any]:
        """
        Perfil completo del invocador e historial estilo OP.GG. Cada carga correcta se guarda en disco;
        con el cliente cerrado se devuelve la última guardada (from_cache=True y la hora en saved_at).
        """
        result = self._profile_service.get_full_profile()
        if result.get("status") == "connected":
            from progress import record_profile
            try:
                record_profile(result)
            except Exception:
                log.exception("No se pudo actualizar el historial de progreso")
            saved_at = self._profile_snapshot.save(result)
            return {**result, "from_cache": False, "saved_at": saved_at}
        snapshot = self._profile_snapshot.load()
        if snapshot:
            return {**snapshot["data"], "from_cache": True, "saved_at": snapshot["saved_at"],
                    "offline_message": result.get("message", "")}
        return result

    def get_postgame_autopsy(self, force: bool = False) -> Dict[str, Any]:
        """Autopsia táctica de la última partida; con el cliente cerrado, la última guardada."""
        result = self._postgame_service.analyze_last_game(force=force)
        if result.get("status") == "ready":
            store = getattr(self, "_game_snapshot", None)
            saved = (store.load() or {}).get("data", {}) if store else {}
            result = {**result, "comparison": tactics.compare_plan(saved, result)}
            self._postgame_snapshot.save(result)
            # La partida ya está en el historial: se le asigna el resultado a los consejos de la IA
            threading.Thread(target=self._resolve_ai_history_safe, daemon=True, name="ai-history").start()
            return result
        snapshot = self._postgame_snapshot.load()
        if snapshot and result.get("status") == "disconnected":
            return {**snapshot["data"], "from_cache": True, "saved_at": snapshot["saved_at"]}
        return result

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
        stop_event = self._stop_event

        def watcher_loop():
            while not stop_event.is_set():
                try:
                    if self._lcu.session or self._lcu.connect():
                        if not self._ws_client:
                            self._ws_client = self._lcu.start_websocket_listener(
                                self._on_lcu_event, events=(EVENT_CHAMP_SELECT, EVENT_GAMEFLOW_PHASE))
                        if not self._ws_connected():
                            self._phase = None
                            self._handle_champ_select(self._lcu.get_champ_select_session())
                except Exception:
                    log.exception("Error en el vigilante del cliente LoL")
                stop_event.wait(POLL_INTERVAL)

        threading.Thread(target=watcher_loop, daemon=True, name="lcu-watcher").start()

    def shutdown(self) -> None:
        """Detiene hilos, hooks y WebSocket y guarda en disco las cachés pendientes."""
        if getattr(self, "_shutdown_done", False):
            return
        self._shutdown_done = True
        stop_event = getattr(self, "_stop_event", None)
        if stop_event is not None:
            stop_event.set()
        hotkey_mgr = getattr(self, "_hotkey_mgr", None)
        if hotkey_mgr is not None:
            try:
                hotkey_mgr.stop()
            except Exception:
                log.debug("Error deteniendo atajo global", exc_info=True)
        ws_client = getattr(self, "_ws_client", None)
        if ws_client is not None:
            try:
                ws_client.stop()
            except Exception:
                log.debug("Error deteniendo WebSocket del LCU", exc_info=True)
        executor = getattr(self, "_apply_executor", None)
        if executor is not None:
            try:
                executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
        lolalytics = getattr(self, "_lolalytics", None)
        if lolalytics is not None and hasattr(lolalytics, "flush"):
            try:
                lolalytics.flush()
            except Exception:
                log.debug("Error guardando caché de Lolalytics al cerrar", exc_info=True)


def get_base_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.dirname(os.path.abspath(__file__))


def main():
    log_path = setup_logging()
    mutex, already_running = _acquire_single_instance_mutex()
    if already_running:
        log.info("LoL Companion ya está en ejecución; enfocando la ventana existente.")
        hwnd = AppAPI._find_main_hwnd(own_process_only=False)
        if hwnd:
            AppAPI._force_foreground(hwnd)
        return

    log.info("Iniciando LoL Companion (log: %s)", log_path)
    from config import migrate_secrets
    migrate_secrets()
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
    try:
        window.events.closed += api.shutdown
    except Exception:
        pass
    try:
        webview.start(debug=False)
    finally:
        api.shutdown()
        _release_single_instance_mutex(mutex)


if __name__ == "__main__":
    main()
