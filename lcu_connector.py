import os
import json
import base64
import ssl
import time
import logging
import threading
import requests
import urllib3
from typing import Optional, Dict, Any, List, Callable, Tuple, Iterable
from cache import TTLCache
from ddragon import get_ddragon
from roles import normalize_lane

log = logging.getLogger(__name__)

try:
    import websocket
except ImportError:
    websocket = None
    log.warning("Módulo 'websocket-client' no disponible; se mantendrá polling HTTP.")

try:
    import psutil
except ImportError:
    psutil = None

# Eventos del LCU que escucha la app (solo estos: suscribirse a todo el bus genera cientos de mensajes por minuto)
EVENT_CHAMP_SELECT = "OnJsonApiEvent_lol-champ-select_v1_session"
EVENT_GAMEFLOW_PHASE = "OnJsonApiEvent_lol-gameflow_v1_gameflow-phase"
DEFAULT_EVENTS = (EVENT_CHAMP_SELECT, EVENT_GAMEFLOW_PHASE)

# Región del cliente (/riotclient/region-locale) -> plataforma de la Riot API
REGION_TO_PLATFORM = {
    "NA": "na1", "NA1": "na1", "EUW": "euw1", "EUW1": "euw1", "EUNE": "eun1", "EUN1": "eun1",
    "LA1": "la1", "LAN": "la1", "LA2": "la2", "LAS": "la2", "BR": "br1", "BR1": "br1",
    "KR": "kr", "JP": "jp1", "JP1": "jp1", "OC1": "oc1", "OCE": "oc1", "TR": "tr1", "TR1": "tr1",
    "RU": "ru", "ME1": "me1", "PH2": "ph2", "SG2": "sg2", "TH2": "th2", "TW2": "tw2", "VN2": "vn2",
}


def parse_champ_select_status(session: Dict[str, Any], champion_name: Callable[[int], Optional[str]]) -> Optional[Dict[str, Any]]:
    """
    Estado del jugador local a partir de una sesión de /lol-champ-select/v1/session.
    Retorna None si el jugador local no aparece en la sesión.
    """
    local_cell_id = session.get("localPlayerCellId")
    me = next((p for p in session.get("myTeam", []) if p.get("cellId") == local_cell_id), None)
    if not me:
        return None

    champ_id = me.get("championId", 0) or 0
    pick_intent = me.get("championPickIntent", 0) or 0
    role = (me.get("assignedPosition") or "").lower()
    role = normalize_lane(role) or role or "all"

    # En draft (con acciones de pick propias): solo está fijado cuando la acción de pick está completed.
    # Un hover durante tu turno rellena me["championId"] pero mantiene completed=False.
    # Tras un intercambio de campeón (trade), me["championId"] refleja el campeón recibido mientras la
    # acción histórica conserva el que cediste: siempre priorizamos me["championId"] si > 0.
    my_pick_actions = [
        action
        for action_group in session.get("actions") or []
        for action in action_group
        if action.get("actorCellId") == local_cell_id and action.get("type") == "pick"
    ]
    if my_pick_actions:
        completed_pick = next((a for a in my_pick_actions if a.get("completed")), None)
        is_locked = completed_pick is not None
        if is_locked and not champ_id:
            champ_id = completed_pick.get("championId", 0) or 0
    else:
        # Sin acciones de pick propias (ARAM / Blind): championId > 0 ya es el campeón fijado
        is_locked = champ_id > 0

    target_id = champ_id if champ_id else pick_intent
    return {
        "in_champ_select": True,
        "cell_id": local_cell_id,
        "role": role,
        "champion_id": champ_id,
        "pick_intent_id": pick_intent,
        "champion_name": champion_name(target_id) if target_id else None,
        "is_locked_in": is_locked,
    }

# Desactivar advertencias de certificados autofirmados del cliente local de LoL
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

class LCUWebSocketClient:
    """
    Cliente WebSocket nativo para el bus de eventos WAMP de League of Legends.
    Recibe notificaciones push en tiempo real (0 ms de retraso, 0% CPU en reposo).
    """
    def __init__(self, credentials_provider: Callable[[], Optional[Tuple[int, str]]],
                 on_event_callback: Callable[[str, Any, str], None],
                 events: Iterable[str] = DEFAULT_EVENTS):
        self.credentials_provider = credentials_provider
        self.on_event_callback = on_event_callback
        self.events = tuple(events)
        self.ws = None
        self.running = False
        self.thread = None
        # True solo mientras el socket está abierto y suscrito: si se cae, la app vuelve al polling HTTP
        self.connected = False

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        def on_open(ws):
            try:
                for event in self.events:
                    ws.send(json.dumps([5, event]))
                self.connected = True
                log.info("Conectado al bus de eventos WebSocket del cliente LoL (%d eventos)", len(self.events))
            except Exception as e:
                log.error("Error suscribiendo a eventos WebSocket: %s", e)

        def on_close(ws, *_):
            if self.connected:
                log.info("WebSocket del cliente LoL desconectado; se usa polling HTTP hasta reconectar")
            self.connected = False

        def on_message(ws, message):
            if not message:
                return
            try:
                payload = json.loads(message)
            except ValueError:
                return
            if isinstance(payload, list) and len(payload) >= 3 and payload[1] in self.events:
                ev = payload[2] or {}
                try:
                    self.on_event_callback(ev.get("uri", ""), ev.get("data"), ev.get("eventType", ""))
                except Exception:
                    log.exception("Error procesando evento %s", ev.get("uri"))

        while self.running:
            # Las credenciales se releen en cada intento: si el cliente de LoL se reinicia,
            # el lockfile trae un puerto y una contraseña nuevos
            creds = self.credentials_provider()
            if creds:
                port, auth_token = creds
                try:
                    self.ws = websocket.WebSocketApp(
                        f"wss://127.0.0.1:{port}/",
                        header=["Authorization: Basic " + auth_token],
                        on_open=on_open,
                        on_message=on_message,
                        on_close=on_close,
                        on_error=lambda ws, err: log.debug("Error de WebSocket: %s", err),
                    )
                    self.ws.run_forever(sslopt={"cert_reqs": ssl.CERT_NONE})
                except Exception as e:
                    log.debug("WebSocket terminó con error: %s", e)
                self.connected = False
            time.sleep(3)

    def stop(self):
        self.running = False
        self.connected = False
        if self.ws:
            try:
                self.ws.close()
            except Exception:
                pass

class LCUConnector:
    """
    Conector local con el cliente de League of Legends en ejecucion.
    Lee el archivo 'lockfile' para autenticacion y gestiona Champ Select y Runas.
    """
    DEFAULT_PATHS = [
        r"C:\Riot Games\League of Legends",
        r"D:\Riot Games\League of Legends",
        r"E:\Riot Games\League of Legends",
    ]
    # Tiempo mínimo entre escaneos completos de procesos del SO cuando el cliente está cerrado
    PROCESS_SCAN_COOLDOWN = 15.0

    def __init__(self, custom_path: Optional[str] = None):
        self.client_path = custom_path
        self._platform_id: Optional[str] = None
        self.port: Optional[int] = None
        self.password: Optional[str] = None
        self.protocol: str = "https"
        self.session: Optional[requests.Session] = None
        # Serializa los ciclos GET -> PUT de Item Sets para evitar que dos inyecciones se pisen
        self._item_sets_lock = threading.Lock()
        # Evita escanear todos los procesos de Windows cada pocos segundos si el cliente está cerrado
        self._process_scan_lock = threading.Lock()
        self._last_process_scan: float = 0.0
        # Las partidas terminadas (/lol-match-history/v1/games/{id}) no cambian: se cachean en memoria
        self._match_details_cache = TTLCache(ttl_seconds=6 * 3600, max_entries=100)
        # Catálogo de campeones de Data Dragon (se actualiza solo cuando sale un parche)
        self._ddragon = get_ddragon()

    def get_champion_name(self, champion_id: int) -> Optional[str]:
        """Obtiene el nombre en texto de un campeon a partir de su ID numerico."""
        return self._ddragon.champion_name(champion_id)

    def get_champion_folder_name(self, champion_id: int) -> Optional[str]:
        """Obtiene el nombre de carpeta para el campeon (ej. AurelionSol, MonkeyKing)."""
        return self._ddragon.champion_folder(champion_id)

    def get_champion_id(self, champion_name: str) -> Optional[int]:
        """Obtiene el ID numerico de un campeon a partir de su nombre (ej. 'Wukong' -> 62)."""
        return self._ddragon.champion_id(champion_name)

    @staticmethod
    def find_install_dir_from_process() -> Optional[str]:
        """
        Carpeta de instalación del cliente leída de la línea de comandos de LeagueClientUx.exe
        (--install-directory=...). Funciona aunque LoL esté instalado en una ruta no estándar.
        """
        if psutil is None:
            return None
        # Pedir solo 'name' en la enumeración y leer cmdline únicamente del proceso del cliente
        # ahorra abrir handles y leer memoria PEB del resto de procesos de Windows.
        for proc in psutil.process_iter(["name"]):
            try:
                if (proc.info.get("name") or "").lower() != "leagueclientux.exe":
                    continue
                for arg in proc.cmdline() or []:
                    if arg.startswith("--install-directory="):
                        folder = arg.split("=", 1)[1].strip('"')
                        if os.path.isdir(folder):
                            return folder
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return None

    def find_lockfile(self) -> Optional[str]:
        """
        Busca el lockfile por orden de coste:
        1. Carpeta ya conocida (client_path)
        2. Rutas habituales en disco (comprobación instantánea)
        3. Escaneo de LeagueClientUx.exe (con cooldown para no saturar CPU con el cliente cerrado)
        """
        if self.client_path:
            lock_path = os.path.join(self.client_path, "lockfile")
            if os.path.isfile(lock_path):
                return lock_path

        for folder in self.DEFAULT_PATHS:
            lock_path = os.path.join(folder, "lockfile")
            if os.path.isfile(lock_path):
                self.client_path = folder
                return lock_path

        now = time.monotonic()
        with self._process_scan_lock:
            if self._last_process_scan and (now - self._last_process_scan) < self.PROCESS_SCAN_COOLDOWN:
                return None
            self._last_process_scan = now

        folder = self.find_install_dir_from_process()
        if folder:
            lock_path = os.path.join(folder, "lockfile")
            if os.path.isfile(lock_path):
                self.client_path = folder  # recordar la carpeta para no volver a escanear procesos
                return lock_path
        return None

    def connect(self) -> bool:
        """Intenta conectarse al cliente de LoL leyendo el lockfile."""
        lock_path = self.find_lockfile()
        if not lock_path:
            return False

        try:
            with open(lock_path, "r", encoding="utf-8") as f:
                content = f.read().strip()

            parts = content.split(":")
            if len(parts) < 5:
                return False

            port = int(parts[2])
            password = parts[3]
            protocol = parts[4]

            # Mismas credenciales que la sesión actual: no hace falta recrearla
            if self.session and port == self.port and password == self.password:
                return True

            session = requests.Session()
            session.verify = False
            # El scouting consulta a varios jugadores en paralelo: más conexiones que el valor por defecto (10)
            adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=20)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            auth_token = base64.b64encode(f"riot:{password}".encode()).decode()
            session.headers.update({
                "Authorization": f"Basic {auth_token}",
                "Accept": "application/json"
            })
            self.port, self.password, self.protocol, self.session = port, password, protocol, session
            return True
        except Exception:
            return False

    def _reset_session(self):
        """Descarta la sesión actual para que la próxima petición vuelva a leer el lockfile."""
        self.session = None
        self.port = None
        self.password = None

    def request(self, method: str, endpoint: str, **kwargs) -> Optional[Any]:
        """
        Realiza una peticion a la API del cliente local.
        Si el cliente se reinició (nuevo puerto/contraseña en el lockfile), la sesión vieja falla
        con error de conexión o 401: se descarta, se reconecta y se reintenta una vez.
        """
        for _ in range(2):
            if not self.session or not self.port:
                if not self.connect():
                    return None
            session, port = self.session, self.port
            if not session or not port:
                continue

            url = f"{self.protocol}://127.0.0.1:{port}{endpoint}"
            try:
                res = session.request(method, url, timeout=5, **kwargs)
                if res.status_code == 401:
                    self._reset_session()
                    continue
                if res.status_code in (200, 201):
                    if not res.content or not res.content.strip():
                        return True
                    return res.json()
                elif res.status_code == 204:
                    return True
                return None
            except requests.exceptions.ConnectionError:
                self._reset_session()
            except requests.exceptions.RequestException:
                return None
        return None

    def get_current_summoner(self) -> Optional[Dict[str, Any]]:
        """Obtiene la informacion del invocador conectado actualmente."""
        return self.request("GET", "/lol-summoner/v1/current-summoner")

    def get_champ_select_session(self) -> Optional[Dict[str, Any]]:
        """Obtiene los datos de la seleccion de campeon en curso."""
        return self.request("GET", "/lol-champ-select/v1/session")

    def get_match_details(self, game_id: Any) -> Optional[Dict[str, Any]]:
        """
        Detalle completo (los 10 jugadores) de una partida terminada desde el cliente local.
        El listado /matches solo trae al jugador consultado; este endpoint trae ambos equipos.
        """
        if not game_id:
            return None
        key = str(game_id)
        cached = self._match_details_cache.get(key)
        if cached is not None:
            return cached
        data = self.request("GET", f"/lol-match-history/v1/games/{game_id}")
        if isinstance(data, dict) and data.get("participants"):
            self._match_details_cache.set(key, data)
            return data
        return None

    def get_platform_id(self) -> Optional[str]:
        """Plataforma de la Riot API ('la2', 'euw1'...) según la región del cliente conectado."""
        if self._platform_id:
            return self._platform_id
        data = self.request("GET", "/riotclient/region-locale")
        region = str((data or {}).get("region", "")).upper()
        if region:
            self._platform_id = REGION_TO_PLATFORM.get(region, region.lower())
        return self._platform_id

    def get_my_champ_select_status(self, session: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """
        Estado del jugador local en la selección de campeones (rol, campeón, si está fijado).
        Si se pasa la sesión (por ejemplo, la que trae un evento del WebSocket) no se vuelve a pedir.
        """
        if session is None:
            session = self.get_champ_select_session()
        if not session:
            return None
        return parse_champ_select_status(session, self.get_champion_name)

    def apply_rune_page(self, page_name: str, primary_style_id: int, sub_style_id: int, selected_perk_ids: List[int]) -> bool:
        """
        Crea o actualiza una pagina de runas en el cliente local.
        Maneja inteligentemente las paginas existentes para no saturar el limite de paginas.
        """
        pages = self.request("GET", "/lol-perks/v1/pages")
        if not isinstance(pages, list):
            return False

        editable_pages = [p for p in pages if isinstance(p, dict) and p.get("isEditable")]

        payload = {
            "name": page_name,
            "primaryStyleId": primary_style_id,
            "subStyleId": sub_style_id,
            "selectedPerkIds": selected_perk_ids,
            "current": True
        }

        # Nunca usar una página personal como reserva, ni siquiera si se alcanzó el límite.
        reserved = "LoL Companion"
        owned = next((p for p in editable_pages if p.get("id") and p.get("name") == reserved), None)
        if not owned:
            # Solo nombres exactos generados por las versiones previas, no cualquier prefijo.
            for page in editable_pages:
                title = str(page.get("name", ""))
                if not page.get("id") or not title.startswith(("Lolalytics - ", "IA: ")):
                    continue
                champ = title.removeprefix("Lolalytics - ").removeprefix("IA: ").removesuffix(" (ARAM)")
                if self._ddragon.champion_name(self._ddragon.champion_id(champ)) == champ:
                    owned = page
                    break
        if not owned or owned.get("name") == reserved:
            payload["name"] = reserved
        if owned:
            return bool(self.request("PUT", f"/lol-perks/v1/pages/{owned['id']}", json=payload))
        return bool(self.request("POST", "/lol-perks/v1/pages", json=payload))

    # Bloques situacionales (IDs de Data Dragon). Los que ya no existan en el parche actual se descartan solos.
    SITUATIONAL_BLOCKS = [
        ("2. Opciones de Botas (Elige según el rival)", [3047, 3111, 3158, 3020, 3006, 3009]),
        ("4. Situacional: Anti-Curación (Heridas Graves)", [3123, 3033, 3076, 3075, 3916, 3165]),
        ("5. Situacional: Anti-Tanques & Penetración", [3036, 3135, 3137, 3153, 6694, 6653]),
        ("6. Situacional: Supervivencia & Anti-Burst", [3157, 3026, 3140, 3139, 3156, 3102, 3053]),
        ("7. Consumibles & Elixires de Late Game", [2055, 2031, 2138, 2139, 2140]),
    ]
    DEFAULT_START_ITEMS = [1055, 2003]
    TRINKET_ID = 3340

    def _item_entries(self, item_ids: Iterable[Any], mode: str = "") -> List[Dict[str, Any]]:
        counts = {}
        for item in item_ids:
            key = str(item.get("id") if isinstance(item, dict) else item)
            if self._ddragon.item_available(key, mode):
                count = int(item.get("count") or 1) if isinstance(item, dict) else 1
                counts[key] = counts.get(key, 0) + max(1, count)
        return [{"id": key, "count": count} for key, count in counts.items()]

    def create_item_set_blocks(self, build_data: Dict[str, Any], role_name: str = "") -> List[Dict[str, Any]]:
        """Crea los bloques tácticos (inicio, botas, core, situacionales, consumibles) para una build."""
        pop = build_data.get("most_popular", {})
        items_data = pop.get("items", {})
        skill_prio = pop.get("skills", {}).get("priority", "Q>W>E")
        role_tag = f" ({role_name})" if role_name else ""

        aram = role_name.lower() == "aram" or bool(build_data.get("aram"))
        mode = "ARAM" if aram else ""
        start = list(items_data.get("starting") or [])
        if not aram:
            start = (start or self.DEFAULT_START_ITEMS) + [self.TRINKET_ID]
        blocks = [
            {"type": f"1. Inicio recomendado{role_tag}", "items": self._item_entries(start, mode)},
            {"type": self.SITUATIONAL_BLOCKS[0][0], "items": self._item_entries(self.SITUATIONAL_BLOCKS[0][1], mode)},
            {"type": f"3. Objetos principales{role_tag} (Max: {skill_prio})",
             "items": self._item_entries(items_data.get("core") or [], mode)},
        ]
        blocks += [{"type": title, "items": self._item_entries(ids, mode)} for title, ids in self.SITUATIONAL_BLOCKS[1:]]
        return [b for b in blocks if b["items"]]

    def inject_multi_build_item_sets(self, champion_name: str, champion_id: int, multi_builds: Dict[str, Dict[str, Any]], active_role: str = "") -> bool:
        """
        Inyecta múltiples Item Sets para un campeón (ej: Lux Mid + Lux Support + Set Maestro Multi-Rol).
        Permite al jugador tener todas las variantes en el menú desplegable de la tienda de LoL.
        """
        try:
            role_display_map = {
                "middle": "Mid",
                "mid": "Mid",
                "support": "Support",
                "utility": "Support",
                "top": "Top",
                "jungle": "Jungle",
                "bottom": "ADC",
                "adc": "ADC",
                "aram": "ARAM",
                "primary": "Principal"
            }

            if not multi_builds:
                return False
            is_aram = set(multi_builds) == {"aram"}
            created_sets: List[Dict[str, Any]] = []

            # 1. Crear un Item Set dedicado para cada rol
            for r_key, b_data in multi_builds.items():
                r_name = role_display_map.get(r_key.lower(), r_key.capitalize())
                is_active = (r_key.lower() == active_role.lower() or r_name.lower() == active_role.lower())
                blocks = self.create_item_set_blocks(b_data, role_name=r_name)

                if not blocks:
                    return False
                created_sets.append({
                    "title": f"Lolalytics - {champion_name} ({r_name})",
                    "associatedChampions": [champion_id] if champion_id else [],
                    "associatedMaps": [12] if is_aram else [11],
                    "map": "any",
                    "mode": "any",
                    "preferredItemSlots": [],
                    "sortrank": 1 if is_active else 2,
                    "startedFrom": "blank",
                    "type": "custom",
                    "blocks": blocks
                })

            # 2. Si hay más de un rol, crear además un Item Set Maestro Combinado "Multi-Rol / Flex"
            if len(multi_builds) > 1:
                combined_blocks = []
                for r_key, b_data in multi_builds.items():
                    r_name = role_display_map.get(r_key.lower(), r_key.capitalize())
                    pop = b_data.get("most_popular", {})
                    items_data = pop.get("items", {})
                    skill_prio = pop.get("skills", {}).get("priority", "Q>W>E")
                    start_items = items_data.get("starting", [])
                    core_items = items_data.get("core", [])

                    start_ids = start_items or self.DEFAULT_START_ITEMS
                    combined_blocks.append({
                        "type": f"1. Inicio Recomendado ({r_name})",
                        "items": self._item_entries(start_ids + [self.TRINKET_ID])
                    })
                    core_entries = self._item_entries(i["id"] for i in core_items)
                    if core_entries:
                        combined_blocks.append({
                            "type": f"3. Core Build ({r_name} • Max: {skill_prio})",
                            "items": core_entries
                        })

                # Añadir los bloques situacionales universales
                first_build = next(iter(multi_builds.values()))
                shared_blocks = self.create_item_set_blocks(first_build)
                for sb in shared_blocks:
                    if "Botas" in sb["type"] or "Situacional" in sb["type"] or "Consumibles" in sb["type"]:
                        combined_blocks.append(sb)

                created_sets.append({
                    "title": f"Lolalytics - {champion_name} (Multi-Rol / Flex)",
                    "associatedChampions": [champion_id] if champion_id else [],
                    "associatedMaps": [12] if is_aram else [11],
                    "map": "any",
                    "mode": "any",
                    "preferredItemSlots": [],
                    "sortrank": 3,
                    "startedFrom": "blank",
                    "type": "custom",
                    "blocks": combined_blocks
                })

            # Sincronización vía API local del cliente (los archivos en Config/Champions ya no los lee el cliente)
            ok = False
            try:
                summoner = self.get_current_summoner()
                if summoner and summoner.get("summonerId"):
                    sum_id = summoner["summonerId"]
                    own_title = f"Lolalytics - {champion_name}"
                    ok = self._replace_item_sets(
                        sum_id,
                        lambda s: (s.get("title") == own_title + " (ARAM)") != is_aram or
                        (s.get("title", "") != own_title and not s.get("title", "").startswith(own_title + " (")),
                        created_sets,
                    )
            except Exception as e:
                log.error("Error sincronizando Item Sets vía LCU API: %s", e)

            if ok:
                log.info("%d Item Sets inyectados para %s", len(created_sets), champion_name)
            return ok
        except Exception as e:
            log.warning(f"Error al inyectar Item Sets: {e}")
            return False

    def _replace_item_sets(self, sum_id: Any, keep: Callable[[Dict[str, Any]], bool],
                           new_sets: List[Dict[str, Any]]) -> bool:
        """
        Reemplaza solo los sets filtrados por `keep` manteniendo intactos los del usuario.
        Si el GET falla (cliente ocupado, timeout, error 5xx), se aborta en vez de enviar
        una lista vacía que borraría los Item Sets personalizados del jugador.
        """
        endpoint = f"/lol-item-sets/v1/item-sets/{sum_id}/sets"
        with self._item_sets_lock:
            existing = self.request("GET", endpoint)
            if not isinstance(existing, dict):
                log.warning("No se pudieron leer los Item Sets existentes; se cancela para no borrar los del usuario.")
                return False
            current_sets = existing.get("itemSets")
            if not isinstance(current_sets, list) or not all(isinstance(s, dict) for s in current_sets):
                log.warning("Formato inesperado en Item Sets existentes; se cancela el guardado.")
                return False
            updated = {**existing, "itemSets": [s for s in current_sets if isinstance(s, dict) and keep(s)] + list(new_sets)}
            return bool(self.request("PUT", endpoint, json=updated))

    def inject_custom_item_set(self, champion_name: str, champion_id: int, title_prefix: str,
                               title: str, blocks: List[Dict[str, Any]], mode: str = "") -> bool:
        """
        Inyecta un Item Set propio (por ejemplo, la build de la IA). Reemplaza los sets anteriores
        de ese campeón que correspondan a title_prefix y no toca ningún otro.
        """
        blocks = [b for b in blocks if b.get("items")]
        if not blocks:
            return False
        item_set = {
            "title": title,
            "associatedChampions": [champion_id] if champion_id else [],
            "associatedMaps": [12] if mode == "ARAM" else [11],
            "map": "any",
            "mode": "any",
            "preferredItemSlots": [],
            "sortrank": 0,  # primero en el desplegable de la tienda
            "startedFrom": "blank",
            "type": "custom",
            "blocks": blocks,
        }
        try:
            summoner = self.get_current_summoner()
            if not summoner or not summoner.get("summonerId"):
                return False
            sum_id = summoner["summonerId"]
            # Límite de palabra tras el prefijo: "IA - Vi" no debe borrar "IA - Viego" ni "IA - Viktor"
            def keep_set(s: Dict[str, Any]) -> bool:
                if s.get("associatedMaps") and item_set["associatedMaps"][0] not in s["associatedMaps"]:
                    return True
                t = str(s.get("title", ""))
                return t != title_prefix and not t.startswith(title_prefix + " ")

            ok = self._replace_item_sets(sum_id, keep_set, [item_set])
            if ok:
                log.info("Item Set «%s» inyectado", title)
            return ok
        except Exception as e:
            log.error("Error inyectando el Item Set «%s»: %s", title, e)
            return False

    def inject_item_set_for_champion(self, champion_name: str, champion_id: int, build_data: Dict[str, Any], role_name: str = "") -> bool:
        """Compatibilidad hacia atrás: inyecta un set o redirige a multi-build."""
        role_key = role_name.lower() if role_name else "primary"
        return self.inject_multi_build_item_sets(champion_name, champion_id, {role_key: build_data}, active_role=role_name)

    def _websocket_credentials(self) -> Optional[Tuple[int, str]]:
        """Relee el lockfile y devuelve (puerto, token) vigentes para el WebSocket."""
        if not self.connect():
            return None
        port, password = self.port, self.password
        if not port or not password:
            return None
        auth_token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
        return port, auth_token

    def start_websocket_listener(self, on_event_callback: Callable[[str, Any, str], None],
                                 events: Iterable[str] = DEFAULT_EVENTS) -> Optional[LCUWebSocketClient]:
        """
        Inicia el cliente WebSocket WAMP para recibir notificaciones push en tiempo real.
        Devuelve None si 'websocket-client' no está instalado, para que se use el polling HTTP.
        """
        if websocket is None or not self.connect():
            return None

        ws_client = LCUWebSocketClient(self._websocket_credentials, on_event_callback, events)
        ws_client.start()
        return ws_client

if __name__ == "__main__":
    connector = LCUConnector()
    print("[*] Probando conector LCU...")
    if connector.connect():
        print(f"[+] Conectado al cliente en el puerto {connector.port}!")
        status = connector.get_my_champ_select_status()
        if status:
            print("[+] Estado de Seleccion de Campeones:")
            print(f"    Rol: {status['role']}")
            print(f"    Campeon: {status['champion_name']} (Fijado: {status['is_locked_in']})")
        else:
            print("[-] No estas en seleccion de campeones.")
    else:
        print("[-] Cliente de LoL no detectado.")
