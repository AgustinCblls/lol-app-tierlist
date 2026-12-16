import os
import re
import json
import time
import atexit
import weakref
import logging
import threading
import requests
from bs4 import BeautifulSoup
from typing import Dict, List, Any, Optional
from cache import TTLCache
from config import user_data_dir
from ddragon import get_ddragon
from matchup_patches import combine_patches
from roles import LANES, normalize_lane

log = logging.getLogger(__name__)

# Las estadísticas de Lolalytics cambian como mucho unas pocas veces al día
CACHE_TTL_SECONDS = 6 * 3600
# Matchups: el parche actual se combina con estos parches anteriores (ver matchup_patches.py)
HISTORY_PATCHES = 2
# Las páginas de un parche ya cerrado no cambian: se guardan semanas (las vacías, un día por si fue un fallo)
HISTORY_TTL_SECONDS = 21 * 86400
HISTORY_EMPTY_TTL_SECONDS = 86400
# Si falta un parche (sin datos aún o Lolalytics falló), la mezcla se rehace al cabo de unos minutos
HISTORY_RETRY_SECONDS = 600
DDRAGON_VERSIONS_URL = "https://ddragon.leagueoflegends.com/api/versions.json"
COUNTER_LANES = ("top", "jungle", "middle", "bottom", "support")
# Un rol es viable para un campeón si al menos este % de los jugadores de esa línea lo eligen
VIABLE_ROLE_MIN_PICKRATE = 1.0
MAX_VIABLE_ROLES = 3


class LolalyticsUnavailable(RuntimeError):
    """Lolalytics no respondió o cambió el formato de su página y no se pudieron leer datos."""


def matchup_difficulty(wr: float, delta: float = 0.0):
    """(dificultad, nivel, consejo) de un enfrentamiento por su winrate y su Δ normalizado de Lolalytics."""
    if wr >= 52.5 or delta >= 1.5:
        return ("Favorable (Tienes Ventaja)", "easy",
                f"Tienes ventaja natural en este enfrentamiento ({wr}% WR). Juega proactivo, presiona desde los "
                "primeros niveles y castiga sus enfriamientos.")
    if wr <= 48.5 or delta <= -1.5:
        return ("Desfavorable (Counter / En Desventaja)", "hard",
                f"El rival tiene ventaja estadística en este matchup ({wr}% WR). Prioriza el control de oleadas "
                "bajo tu torre, evita duelos 1v1 extendidos y coordina emboscadas con tu jungla.")
    return ("Skill Matchup (Duelo Equilibrado)", "skill",
            f"Enfrentamiento de pura habilidad ({wr}% WR). Quien cometa el primer error o consiga el pico de "
            "nivel 2 / 6 tomará la iniciativa.")

# Mapeo de estilos principales de runas en League of Legends
STYLE_NAMES = {
    8000: "Precision",
    8100: "Domination",
    8200: "Sorcery",
    8300: "Inspiration",
    8400: "Resolve"
}

# Respaldo si Data Dragon no está disponible (las runas nuevas se resuelven con ddragon.py)
RUNE_TO_STYLE = {
    # Precision (8000)
    8005: 8000, 8008: 8000, 8021: 8000, 8010: 8000,
    9101: 8000, 9111: 8000, 8009: 8000, 9104: 8000, 9105: 8000, 9103: 8000,
    8014: 8000, 8017: 8000, 8299: 8000,
    # Domination (8100)
    8112: 8100, 8128: 8100, 9923: 8100,
    8126: 8100, 8139: 8100, 8143: 8100,
    8136: 8100, 8120: 8100, 8138: 8100,
    8135: 8100, 8105: 8100, 8106: 8100,
    8137: 8100, 8140: 8100, 8141: 8100,
    # Sorcery (8200)
    8214: 8200, 8229: 8200, 8230: 8200, 8992: 8200,
    8224: 8200, 8226: 8200, 8275: 8200,
    8210: 8200, 8234: 8200, 8233: 8200,
    8237: 8200, 8232: 8200, 8236: 8200,
    # Inspiration (8300)
    8351: 8300, 8360: 8300, 8369: 8300,
    8306: 8300, 8304: 8300, 8313: 8300,
    8321: 8300, 8316: 8300, 8352: 8300,
    8410: 8300, 8347: 8300, 8345: 8300,
    # Resolve (8400)
    8437: 8400, 8439: 8400, 8465: 8400,
    8446: 8400, 8463: 8400, 8401: 8400,
    8429: 8400, 8444: 8400, 8473: 8400,
    8451: 8400, 8453: 8400, 8242: 8400,
}

# Shards / Mods nombres
STAT_SHARD_NAMES = {
    5001: "Health Scaling",
    5002: "Armor",
    5003: "Magic Resist",
    5005: "Attack Speed",
    5007: "Ability Haste",
    5008: "Adaptive Force",
    5010: "Move Speed",
    5011: "Health",
    5012: "Resist Scaling",
    5013: "Tenacity and Slow Resist"
}

# Excepciones comunes de slugs de campeones en Lolalytics
CHAMPION_SLUG_OVERRIDES = {
    "wukong": "wukong",
    "monkeyking": "wukong",
    "nunu & willump": "nunu",
    "nunu and willump": "nunu",
    "renata glasc": "renata",
}


def slugify_champion(name: str) -> str:
    """Convierte un nombre de campeón ('Nunu & Willump', 'Renata Glasc', 'Kai\'Sa') al slug de Lolalytics."""
    clean = str(name or "").strip().lower()
    if clean in CHAMPION_SLUG_OVERRIDES:
        return CHAMPION_SLUG_OVERRIDES[clean]
    return re.sub(r"[^a-z0-9]", "", clean)

# Respaldo sin conexión: los roles viables se calculan con las tier lists por línea (get_champion_viable_roles)
FALLBACK_CHAMPION_ROLES = {
    "lux": ["middle", "support"],
    "karma": ["support", "middle", "top"],
    "swain": ["middle", "support", "bottom"],
    "nautilus": ["support", "jungle", "top"],
    "brand": ["support", "jungle", "middle"],
    "malphite": ["top", "middle", "support"],
    "yasuo": ["middle", "top"],
    "yone": ["middle", "top"],
    "gragas": ["top", "jungle", "middle"],
    "karthus": ["jungle", "bottom", "middle"],
    "seraphine": ["support", "bottom", "middle"],
    "morgana": ["support", "jungle", "middle"],
    "pantheon": ["support", "middle", "top"],
    "sett": ["top", "middle", "support"],
    "chogath": ["top", "middle"],
    "galio": ["middle", "support"],
    "tahmkench": ["top", "support"],
    "heimerdinger": ["middle", "top", "support"],
    "lucian": ["bottom", "middle"],
    "tristana": ["bottom", "middle"],
    "corki": ["middle", "bottom"],
    "quinn": ["top", "middle"],
    "teemo": ["top", "support", "jungle"],
    "shaco": ["jungle", "support"],
    "maokai": ["support", "jungle", "top"],
    "poppy": ["top", "jungle", "support"],
    "shen": ["top", "support"],
    "sion": ["top", "middle"],
    "zac": ["jungle", "top", "support"],
    "volibear": ["top", "jungle"],
    "warwick": ["jungle", "top"],
    "vayne": ["bottom", "top"],
    "smolder": ["bottom", "middle"],
    "twistedfate": ["middle", "top"],
    "jayce": ["top", "middle"],
    "kayle": ["top", "middle"],
    "kennen": ["top", "middle"],
    "rumble": ["top", "middle"],
    "olaf": ["top", "jungle"],
    "trundle": ["top", "jungle"],
    "wukong": ["jungle", "top"],
    "rengar": ["jungle", "top"],
    "diana": ["jungle", "middle"],
    "ekko": ["jungle", "middle"],
    "taliyah": ["jungle", "middle"],
    "sylas": ["middle", "top", "jungle"],
    "neeko": ["middle", "support"],
    "hwei": ["middle", "support"],
    "velkoz": ["support", "middle"],
    "xerath": ["support", "middle"],
    "zyra": ["support", "jungle", "middle"],
    "senna": ["support", "bottom"],
    "pyke": ["support", "middle"],
    "kaisa": ["bottom", "middle"]
}

class LolalyticsClient:
    BASE_URL = "https://lolalytics.com/lol"

    def __init__(self, headers: Optional[Dict[str, str]] = None):
        self.session = requests.Session()
        self.session.headers.update(headers or {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
        })
        self._cache = TTLCache(ttl_seconds=CACHE_TTL_SECONDS, max_entries=400,
                               path=os.path.join(user_data_dir("cache"), "lolalytics.json"),
                               save_delay=5.0)
        # Páginas de counters de parches anteriores (compactas y de larga duración, en su propio archivo)
        self._backup = TTLCache(ttl_seconds=7 * 86400, max_entries=150,
                                path=os.path.join(user_data_dir("cache"), "last_good.json"), save_delay=5.0)
        self._history = TTLCache(ttl_seconds=HISTORY_TTL_SECONDS, max_entries=800,
                                 path=os.path.join(user_data_dir("cache"), "lolalytics_patches.json"),
                                 save_delay=5.0)
        self_ref = weakref.ref(self)
        atexit.register(lambda: (obj := self_ref()) and obj.flush())
        # Matchups combinados entre parches: se recalculan al momento a partir de las páginas guardadas
        self._combined = TTLCache(ttl_seconds=CACHE_TTL_SECONDS, max_entries=300)
        self._history_failed: Dict[str, float] = {}
        self._patch_order_cache: Optional[List[str]] = None
        self._patch_lock = threading.Lock()
        # Deduplicación de peticiones simultáneas por clave (singleflight)
        self._inflight_lock = threading.Lock()
        self._inflight: Dict[str, threading.Event] = {}

    def flush(self) -> None:
        """Persiste en disco las cachés diferidas pendientes."""
        self._cache.flush()
        self._history.flush()
        self._backup.flush()

    def _cached(self, key: str, loader):
        """
        Devuelve el valor cacheado o lo calcula con loader() y lo guarda (solo si no falla).
        Si varios hilos piden a la vez la misma clave ausente, solo uno hace la petición HTTP
        y el resto espera a que termine y lee el resultado de la caché (singleflight).
        """
        value = self._cache.get(key)
        if value is not None:
            return value

        with self._inflight_lock:
            value = self._cache.get(key)
            if value is not None:
                return value
            ev = self._inflight.get(key)
            if ev is None:
                ev = threading.Event()
                self._inflight[key] = ev
                owner = True
            else:
                owner = False

        if owner:
            try:
                try:
                    value = loader()
                except (LolalyticsUnavailable, requests.RequestException, ValueError, KeyError, IndexError, TypeError):
                    previous = self._backup.get(key)
                    if not previous:
                        raise
                    value = {**previous["data"], "stale_at": previous["at"]}
                    self._cache.set(key, value, ttl=60)
                    return value
                if isinstance(value, dict) and (value.get("champions") or value.get("most_popular")):
                    self._backup.set(key, {"data": value, "at": time.time()})
                self._cache.set(key, value)
                return value
            finally:
                with self._inflight_lock:
                    self._inflight.pop(key, None)
                    ev.set()

        if ev.wait(timeout=30.0):
            value = self._cache.get(key)
            if value is not None:
                return value

        # Si el propietario falló o excedió el tiempo de espera, este hilo hace su propio intento
        value = loader()
        self._cache.set(key, value)
        return value

    def _slugify_champion(self, name: str) -> str:
        return slugify_champion(name)

    def _get_champion_name_by_id(self, champion_id: int) -> str:
        return get_ddragon().champion_name(champion_id) or f"Champ {champion_id}"

    def get_tierlist(self, lane: str = "all", tier: str = "emerald_plus") -> Dict[str, Any]:
        lane = normalize_lane(lane) or "all"
        return self._cached(f"tierlist:{lane}:{tier}", lambda: self._fetch_tierlist(lane, tier))

    def _fetch_tierlist(self, lane: str, tier: str) -> Dict[str, Any]:
        """
        Obtiene la Tier List de Lolalytics para una linea y tier especificos.
        lane: 'all', 'top', 'jungle', 'middle', 'bottom', 'support'
        tier: 'emerald_plus', 'diamond_plus', 'all', etc.
        """
        params = {}
        if lane != "all":
            params["lane"] = lane
        if tier != "emerald_plus":
            params["tier"] = tier

        url = f"{self.BASE_URL}/tierlist/"
        log.info(f"Consultando Lolalytics (lane={lane}, tier={tier})...")
        response = self.session.get(url, params=params, timeout=15)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "lxml")

        # 1. Extraer el promedio de winrate del tier
        avg_winrate = 50.0
        text_content = soup.get_text()
        avg_match = re.search(r"Average\s+([A-Za-z+]+)\s+Win\s+Rate:\s*([0-9.]+)", text_content)
        if avg_match:
            avg_winrate = float(avg_match.group(2))

        # 2. Extraer el parche
        patch = "Unknown"
        patch_match = re.search(r"Patch\s+([0-9.]+)", text_content, re.IGNORECASE)
        if patch_match:
            patch = patch_match.group(1)

        log.info(f"Parche detectado: {patch} | Average Tier Winrate: {avg_winrate}%")

        # 3. Extraer el catálogo completo de campeones desde el estado JSON de Qwik
        TIER_MAP = {
            1: "S+", 2: "S", 3: "S-", 4: "A+", 5: "A", 6: "A-",
            7: "B+", 8: "B", 9: "B-", 10: "C+", 11: "C", 12: "C-",
            13: "D+", 14: "D", 15: "D-"
        }

        champions: List[Dict[str, Any]] = []
        qwik_tag = soup.find("script", type="qwik/json")

        if qwik_tag and qwik_tag.string:
            try:
                qwik_data = json.loads(qwik_tag.string)
                objs = qwik_data.get("objs", [])

                def get_ref(val):
                    if isinstance(val, str):
                        try:
                            ref = int(val, 36)
                            if 0 <= ref < len(objs):
                                return objs[ref]
                        except Exception:
                            pass
                    return val

                champ_stats_dict = None
                for o in objs:
                    if isinstance(o, dict) and len(o) >= 50 and any(k.isdigit() for k in o.keys()):
                        k0 = next(k for k in o.keys() if k.isdigit())
                        ref = get_ref(o[k0])
                        if isinstance(ref, dict) and "wr" in ref:
                            champ_stats_dict = o
                            break

                if champ_stats_dict:
                    for cid_str, ref_str in champ_stats_dict.items():
                        stats = get_ref(ref_str)
                        if not isinstance(stats, dict):
                            continue
                        cid = int(cid_str)
                        c_name = self._get_champion_name_by_id(cid)
                        rank_val = get_ref(stats.get("rank"))
                        tier_num = get_ref(stats.get("tier"))
                        tier_str = TIER_MAP.get(tier_num, "B")
                        lane_val = get_ref(stats.get("lane")) or get_ref(stats.get("defaultLane")) or lane
                        wr_val = float(get_ref(stats.get("wr")) or 50.0)
                        delta_val = float(get_ref(stats.get("avgWrDelta")) or 0.0)
                        pr_val = float(get_ref(stats.get("pr")) or 0.0)
                        br_val = float(get_ref(stats.get("br")) or 0.0)

                        # Si se filtró por línea específica, omitir picks que no pertenecen a esa línea (rank <= 0)
                        if lane != "all" and isinstance(rank_val, int) and rank_val <= 0:
                            continue

                        champions.append({
                            "name": c_name,
                            "rank": rank_val if isinstance(rank_val, int) and rank_val > 0 else None,
                            "tier": tier_str,
                            "lane": lane_val,
                            "winrate": wr_val,
                            "delta": delta_val,
                            "pickrate": pr_val,
                            "banrate": br_val
                        })

                    champions.sort(key=lambda x: (x["rank"] is None, x["rank"] if x["rank"] is not None else 999))
                    log.info(f"Total de campeones cargados para '{lane}': {len(champions)}")
            except Exception as e:
                log.warning(f"Error procesando Qwik tierlist: {e}")

        # 4. Fallback a filas HTML tradicionales si Qwik no arrojó resultados
        if not champions:
            rows = soup.find_all("div", class_=lambda c: c and "flex" in c and "h-[52px]" in c)
            seen_champs = set()

            for row in rows:
                cols = row.find_all("div", recursive=False)
                if len(cols) < 8:
                    continue

                name_col = cols[2]
                champ_link = name_col.find("a")
                if not champ_link:
                    continue

                champ_name = champ_link.get_text().strip()
                champ_name = re.sub(r"\s+", " ", champ_name)

                lane_img = cols[4].find("img")
                lane_detected = lane_img.get("alt", "").replace(" lane", "") if lane_img else lane
                
                champ_key = f"{champ_name}_{lane_detected}"
                if champ_key in seen_champs:
                    continue
                seen_champs.add(champ_key)

                try:
                    rank_str = cols[0].get_text().strip()
                    tier_str = cols[3].get_text().strip()
                    
                    winrate_span = cols[5].find("span")
                    winrate_val = float(winrate_span.get_text().strip()) if winrate_span else 0.0

                    pick_val = float(cols[6].get_text().strip()) if cols[6].get_text().strip() else 0.0
                    ban_val = float(cols[7].get_text().strip()) if cols[7].get_text().strip() else 0.0

                    delta = round(winrate_val - avg_winrate, 2)

                    champions.append({
                        "name": champ_name,
                        "rank": int(rank_str) if rank_str.isdigit() else None,
                        "tier": tier_str,
                        "lane": lane_detected,
                        "winrate": winrate_val,
                        "delta": delta,
                        "pickrate": pick_val,
                        "banrate": ban_val
                    })
                except Exception:
                    continue

        if not champions:
            raise LolalyticsUnavailable(
                "Lolalytics no devolvió campeones: puede que la web haya cambiado su formato o no esté disponible.")

        return {
            "patch": patch,
            "lane": lane,
            "tier_filter": tier,
            "average_winrate": avg_winrate,
            "total_champions": len(champions),
            "champions": champions
        }

    def get_champion_viable_roles(self, champion_name: str) -> List[str]:
        """
        Devuelve la lista de roles viables/populares para un campeón (ej: Lux -> ['middle', 'support']).
        """
        champ_id = get_ddragon().champion_id(champion_name)
        name = get_ddragon().champion_name(champ_id) or champion_name
        candidates = []
        try:
            for lane in LANES:
                for c in self.get_tierlist(lane)["champions"]:
                    if c["name"] == name and c.get("rank") and c["pickrate"] >= VIABLE_ROLE_MIN_PICKRATE:
                        candidates.append((c["pickrate"], lane))
        except Exception as e:
            log.warning("No se pudieron calcular los roles viables de %s: %s", champion_name, e)
            return FALLBACK_CHAMPION_ROLES.get(self._slugify_champion(champion_name), ["default"])

        roles = [lane for _, lane in sorted(candidates, reverse=True)[:MAX_VIABLE_ROLES]]
        return roles or ["default"]

    def prefetch_lane_tierlists(self):
        """Descarga en segundo plano las tier lists por línea (las usa get_champion_viable_roles)."""
        for lane in LANES:
            try:
                self.get_tierlist(lane)
            except Exception as e:
                log.warning("No se pudo precargar la tier list de %s: %s", lane, e)

    def get_champion_build(self, champion_name: str, lane: Optional[str] = None, tier: str = "emerald_plus") -> Dict[str, Any]:
        """
        Extrae la build completa (Runas con IDs, Items, Orden de Habilidades y Hechizos)
        para un campeon especifico desde Lolalytics.
        """
        slug = self._slugify_champion(champion_name)
        norm_lane = normalize_lane(lane)
        return self._cached(f"build2:{slug}:{norm_lane or 'default'}:{tier}",
                            lambda: self._fetch_champion_build(champion_name, slug, norm_lane, tier))

    def get_aram_build(self, champion_name: str) -> Dict[str, Any]:
        """
        La build del campeón en ARAM (página /aram/build/ de Lolalytics, con la misma estructura que la de la
        Grieta): inicio para los 1400 de oro, objetos, runas y habilidades de ARAM. Sin ella, en ARAM se usaría
        la build de la línea principal del campeón en la Grieta (la de support, por ejemplo, con World Atlas).
        """
        slug = self._slugify_champion(champion_name)
        return self._cached(f"build3:{slug}:aram",
                            lambda: self._fetch_champion_build(champion_name, slug, None, "emerald_plus", aram=True))

    def _fetch_champion_build(self, champion_name: str, slug: str, norm_lane: Optional[str], tier: str,
                              aram: bool = False) -> Dict[str, Any]:

        url = f"{self.BASE_URL}/{slug}/aram/build/" if aram else f"{self.BASE_URL}/{slug}/build/"
        params = {}
        if norm_lane:
            params["lane"] = norm_lane
        if tier != "emerald_plus":
            params["tier"] = tier

        log.info(f"Obteniendo build de {champion_name} ({slug}) "
                 f"[{'ARAM' if aram else 'Rol: ' + (norm_lane or 'Default')}] en Lolalytics...")
        response = self.session.get(url, params=params, timeout=15)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "lxml")
        qwik_tag = soup.find("script", type="qwik/json")
        if not qwik_tag or not qwik_tag.string:
            raise LolalyticsUnavailable(f"No se pudo leer la página de build de {champion_name} en Lolalytics "
                                        "(¿cambió el formato de la web?).")

        qwik_data = json.loads(qwik_tag.string)
        objs = qwik_data.get("objs", [])

        # Resuelve referencias base36 del pool Qwik sin reinterpretar strings literales ya resueltos (ej. "Vi", "Q", "-1")
        def resolve_val(val, depth=0):
            if depth > 10:
                return val
            if isinstance(val, dict):
                return {k: resolve(v, depth + 1) for k, v in val.items()}
            if isinstance(val, list):
                return [resolve(v, depth + 1) for v in val]
            return val

        def resolve(val, depth=0):
            if depth > 10:
                return val
            if isinstance(val, str) and val:
                try:
                    idx = int(val, 36)
                    if 0 <= idx < len(objs):
                        return resolve_val(objs[idx], depth + 1)
                except ValueError:
                    pass
                return val
            return resolve_val(val, depth)

        # 1. Obtener mapas de nombres (Items, Runas, Hechizos)
        meta_obj = next((o for o in objs if isinstance(o, dict) and 'items' in o and 'runes' in o and 'spells' in o and 'champions' in o), None)
        item_names = resolve(meta_obj['items']) if meta_obj else {}
        rune_names = resolve(meta_obj['runes']) if meta_obj else {}
        spell_names = resolve(meta_obj['spells']) if meta_obj else {}

        # 2. Localizar objetos de resumen de build (Mas popular y Mayor Winrate)
        build_summaries = [o for o in objs if isinstance(o, dict) and 'skillpriority' in o and 'runes' in o and 'items' in o]
        if not build_summaries:
            raise ValueError("No se encontraron esquemas de build en el estado Qwik.")

        def format_build(summary_raw: dict, label: str) -> Dict[str, Any]:
            b = resolve(summary_raw)

            # Hechizos de Invocador (Flash, Ignite, Barrier, etc.)
            raw_sums = b.get("sums", {}).get("ids", [])
            spells = []
            for s_id in raw_sums:
                if isinstance(s_id, int) or (isinstance(s_id, str) and s_id.isdigit()):
                    s_id_int = int(s_id)
                    spells.append({
                        "id": s_id_int,
                        "name": spell_names.get(str(s_id_int), f"Spell {s_id_int}")
                    })

            # Runas
            raw_runes = b.get("runes", {})
            pri_runes_ids = [int(x) for x in raw_runes.get("set", {}).get("pri", []) if str(x).isdigit()]
            sec_runes_ids = [int(x) for x in raw_runes.get("set", {}).get("sec", []) if str(x).isdigit()]
            mod_ids = [int(x) for x in raw_runes.get("set", {}).get("mod", []) if str(x).isdigit()]

            # Determinar estilo primario y secundario (Data Dragon conoce las runas nuevas; el mapa fijo es el respaldo)
            dd = get_ddragon()
            pri_style_id = (dd.rune_style(pri_runes_ids[0]) or RUNE_TO_STYLE.get(pri_runes_ids[0], 8000)) if pri_runes_ids else 8000
            sec_style_id = (dd.rune_style(sec_runes_ids[0]) or RUNE_TO_STYLE.get(sec_runes_ids[0], 8400)) if sec_runes_ids else 8400

            # Lista plana de 9 perks para el cliente de LoL
            selected_perks = pri_runes_ids + sec_runes_ids + mod_ids

            pri_runes_formatted = [{"id": r, "name": rune_names.get(str(r), f"Perk {r}")} for r in pri_runes_ids]
            sec_runes_formatted = [{"id": r, "name": rune_names.get(str(r), f"Perk {r}")} for r in sec_runes_ids]
            mods_formatted = [{"id": m, "name": dd.shard_name(m) or STAT_SHARD_NAMES.get(m, f"Shard {m}")} for m in mod_ids]

            # Items
            items_raw = b.get("items", {})
            start_ids = [int(x) for x in items_raw.get("start", {}).get("set", []) if str(x).isdigit()]
            core_ids = [int(x) for x in items_raw.get("core", {}).get("set", []) if str(x).isdigit()]

            start_items = [{"id": i, "name": item_names.get(str(i), f"Item {i}")} for i in start_ids]
            core_items = [{"id": i, "name": item_names.get(str(i), f"Item {i}")} for i in core_ids]

            # Opciones de Late Game / Situacionales
            situational_ids = []
            seen_sit = set(core_ids + start_ids)
            for k in ["item4", "item5", "item6"]:
                for opt in items_raw.get(k, []):
                    if isinstance(opt, dict) and "id" in opt:
                        val = opt["id"]
                        if isinstance(val, int) or (isinstance(val, str) and val.isdigit()):
                            val_int = int(val)
                            if val_int not in seen_sit:
                                seen_sit.add(val_int)
                                situational_ids.append(val_int)

            situational_items = [{"id": i, "name": item_names.get(str(i), f"Item {i}")} for i in situational_ids]

            # Habilidades
            skills = {
                "priority": b.get("skillpriority", {}).get("id", "Unknown"),
                "winrate": b.get("skillpriority", {}).get("wr", 0.0),
                "games": b.get("skillpriority", {}).get("n", 0)
            }

            return {
                "type": label,
                "winrate": raw_runes.get("wr", 0.0),
                "games": raw_runes.get("n", 0),
                "summoner_spells": spells,
                "skills": skills,
                "runes": {
                    "primary_style_id": pri_style_id,
                    "primary_style_name": dd.style_name(pri_style_id) or STYLE_NAMES.get(pri_style_id, "Unknown"),
                    "sub_style_id": sec_style_id,
                    "sub_style_name": dd.style_name(sec_style_id) or STYLE_NAMES.get(sec_style_id, "Unknown"),
                    "selected_perk_ids": selected_perks,
                    "primary_runes": pri_runes_formatted,
                    "secondary_runes": sec_runes_formatted,
                    "shards": mods_formatted,
                    # Payload listo para inyectar en LCU /lol-perks/v1/pages
                    "lcu_payload": {
                        "name": f"Lolalytics - {champion_name}" + (" (ARAM)" if aram else ""),
                        "primaryStyleId": pri_style_id,
                        "subStyleId": sec_style_id,
                        "selectedPerkIds": selected_perks,
                        "current": True
                    }
                },
                "items": {
                    "starting": start_items,
                    "core": core_items,
                    "situational": situational_items
                }
            }

        popular = format_build(build_summaries[0], "Most Popular")
        highest_wr = format_build(build_summaries[1], "Highest Win Rate") if len(build_summaries) > 1 else popular

        # Todos los objetos que construye el campeón en esta línea y las botas, con su popularidad y winrate:
        # de ahí salen las alternativas de la build (la build resumida solo trae 1-3 opciones por hueco)
        page = next((o for o in objs if isinstance(o, dict) and "popularItem" in o), None) or {}
        result = {
            "champion": champion_name,
            "slug": slug,
            "lane": norm_lane,
            "aram": aram,
            "most_popular": popular,
            "highest_winrate": highest_wr,
            "item_pool": self._item_table(resolve(page.get("popularItem")), item_names, "ARAM" if aram else ""),
            "boots_pool": self._item_table(resolve(page.get("boots")), item_names, "ARAM" if aram else ""),
        }
        return result

    @staticmethod
    def _item_table(rows: Any, item_names: Dict[str, Any], mode: str = "") -> List[Dict[str, Any]]:
        """
        Filas de Lolalytics [id, winrate, % de partidas, partidas, ...] como objetos de Data Dragon que existen en
        el parche, ordenados por popularidad. Las filas mal formadas o de objetos que no existen se ignoran.
        """
        dd = get_ddragon()
        out = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, list) or len(row) < 4:
                continue
            try:
                item_id, wr, pick, games = int(row[0]), float(row[1]), float(row[2]), int(row[3])
            except (TypeError, ValueError):
                continue
            name = dd.item_name(item_id) or item_names.get(str(item_id))
            if not name or not dd.item_available(item_id, mode):
                continue
            out.append({"id": item_id, "name": name, "wr": round(wr, 1), "pick": round(pick, 1), "games": games})
        return sorted(out, key=lambda i: i["pick"], reverse=True)

    def get_champion_multi_builds(self, champion_name: str, requested_lane: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """
        Obtiene las builds para todos los roles viables del campeón (ej: Lux Mid y Lux Support).
        Retorna un diccionario mapeando el rol ('middle', 'support') a su build completa.
        """
        roles = list(self.get_champion_viable_roles(champion_name))
        if requested_lane and requested_lane not in roles:
            roles = [requested_lane] + roles

        builds: Dict[str, Dict[str, Any]] = {}
        for r in roles:
            lane_param = None if r == "default" else r
            try:
                b = self.get_champion_build(champion_name, lane=lane_param)
                role_key = r if r != "default" else "primary"
                builds[role_key] = b
            except Exception as e:
                log.warning(f"No se pudo obtener build de {champion_name} para {r}: {e}")

        if not builds:
            builds["primary"] = self.get_champion_build(champion_name)

        return builds

    def get_matchup_analysis(self, my_champion: str, enemy_champion: str, lane: Optional[str] = None) -> Dict[str, Any]:
        """
        Analiza el enfrentamiento directo entre dos campeones (Matchup / Counters)
        obteniendo el winrate relativo, la dificultad, objetos recomendados de counter y consejos de línea.
        """
        lane = normalize_lane(lane)
        analysis = self._cached(f"matchup:{my_champion.lower()}:{enemy_champion.lower()}:{lane or 'all'}",
                                lambda: self._fetch_matchup_analysis(my_champion, enemy_champion, lane))
        # El winrate (y con él la dificultad) combinando el parche actual con los anteriores
        combined = self.combined_matchup(my_champion, enemy_champion, lane)
        if not combined or len(combined.get("patches") or []) < 2:
            return analysis
        wr = round(combined["winrate"], 2)   # dos decimales, como el winrate de la página del matchup
        difficulty, diff_level, tip = matchup_difficulty(wr)
        return {**analysis, "winrate": wr, "games": combined.get("total_games") or analysis["games"],
                "difficulty": difficulty, "diff_level": diff_level, "tip": tip,
                "patches": combined["patches"], "current_winrate": analysis["winrate"]}

    def combined_matchup(self, champion: str, rival: str, lane: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """El matchup de champion contra rival combinando parches (get_champion_matchups), o None sin datos."""
        try:
            matchups = self.get_champion_matchups(champion, lane).get("matchups") or {}
        except Exception as e:
            log.warning("Sin matchups combinados de %s: %s", champion, e)
            return None
        entry = matchups.get(rival)
        if entry is None:   # nombres distintos en el cliente y en Lolalytics (Wukong, Nunu...): por el slug
            slug = self._slugify_champion(rival)
            entry = next((m for m in matchups.values() if m.get("slug") == slug), None)
        return entry

    def _fetch_matchup_analysis(self, my_champion: str, enemy_champion: str, lane: Optional[str]) -> Dict[str, Any]:
        my_slug = self._slugify_champion(my_champion)
        enemy_slug = self._slugify_champion(enemy_champion)

        url = f"{self.BASE_URL}/{my_slug}/vs/{enemy_slug}/build/"
        params = {}
        if lane and lane in ["top", "jungle", "middle", "bottom", "support"]:
            params["lane"] = lane
            params["vslane"] = lane

        log.info(f"Consultando enfrentamiento {my_champion} vs {enemy_champion} en Lolalytics...")
        res = self.session.get(url, params=params, timeout=12)
        if res.status_code != 200:
            raise ValueError(f"No se pudo cargar el matchup de {my_champion} vs {enemy_champion}")

        text = BeautifulSoup(res.text, "lxml").get_text()

        wr = 50.0
        delta = 0.0
        games = 0

        match_wr = re.search(r"wins against [^0-9]+ ([0-9.]+)% of the time", text, re.IGNORECASE)
        if match_wr:
            wr = float(match_wr.group(1))

        match_delta = re.search(r"wins against [^0-9]+ ([+-]?[0-9.]+)% different than would be expected", text, re.IGNORECASE)
        if match_delta:
            delta = float(match_delta.group(1))

        match_games = re.search(r"([0-9.]+)%\s*Win\s*Rate\s*([0-9,]+)\s*Games", text)
        if match_games:
            games = int(match_games.group(2).replace(",", ""))

        difficulty, diff_level, tip = matchup_difficulty(wr, delta)

        # Identificación de arquetipos y objetos counter
        HEAVY_HEALERS = {"aatrox", "vladimir", "warwick", "fiora", "sylas", "drmundo", "briar", "swain", "illaoi", "soraka", "yuumi", "nasus", "kayn", "olaf", "trundle"}
        HEAVY_AD_BURST = {"zed", "talon", "qiyana", "rengar", "khazix", "naafiri", "pyke", "pantheon", "draven", "kayn", "jayce"}
        HEAVY_AP_BURST = {"syndra", "lux", "zoe", "veigar", "leblanc", "vex", "xerath", "ahri", "viktor", "anivia", "kassadin"}
        HARD_CC = {"malzahar", "skarner", "mordekaiser", "warwick", "morgana", "leona", "nautilus", "lissandra", "amumu"}
        TANKS = {"chogath", "sion", "ornn", "malphite", "tahmkench", "ksante", "sejuani", "maokai", "zac", "rammus"}
        ATTACK_SPEED = {"masteryi", "belveth", "yasuo", "yone", "jax", "irelia", "vayne", "kogmaw", "kalista"}
        STEALTH = {"akali", "shaco", "evelynn", "teemo", "twitch"}

        counter_items = []
        counter_notes = []

        if enemy_slug in HEAVY_HEALERS:
            counter_items.append("Heridas Graves (Chaleco de Zarzas / Verdugo / Orbe del Olvido)")
            counter_notes.append("Anti-Curación: Corta su sustento temprano para ganar intercambios.")
        if enemy_slug in HEAVY_AD_BURST:
            counter_items.append("Punteras de Acero (Tabis) / Reloj de Arena de Zhonya")
            counter_notes.append("Defensa AD: Mitiga su daño explosivo físico y no te expongas a nivel 6.")
        if enemy_slug in HEAVY_AP_BURST:
            counter_items.append("Botas de Mercurio / Fauces de Malmortius / Velo de Banshee")
            counter_notes.append("Defensa Mágica: Absorbe sus rotaciones de hechizos y esquiva su pokeo.")
        if enemy_slug in HARD_CC:
            counter_items.append("Fajín de Mercurio (QSS) / Runa de Tenacidad")
            counter_notes.append("Anti-Supresión: Quita su control crítico con QSS para salvarte de ganks.")
        if enemy_slug in TANKS:
            counter_items.append("Rey Arruinado (Bork) / Lord Dominik / Tormento de Liandry")
            counter_notes.append("Anti-Tanque: Necesitas daño por porcentaje de vida máxima y penetración.")
        if enemy_slug in ATTACK_SPEED:
            counter_items.append("Corazón de Hielo / Presagio de Randuin")
            counter_notes.append("Reducción de AS: Neutraliza su daño por segundo y críticos.")
        if enemy_slug in STEALTH:
            counter_items.append("Lente del Oráculo (Lente Rojo) / Guardianes de Control")
            counter_notes.append("Visión: Revela su posición en humo o sigilo durante el intercambio.")

        result = {
            "my_champion": my_champion,
            "enemy_champion": enemy_champion,
            "winrate": wr,
            "normalized_delta": delta,
            "games": games,
            "difficulty": difficulty,
            "diff_level": diff_level,
            "tip": tip,
            "counter_items": counter_items,
            "counter_notes": counter_notes
        }
        return result

    def cached_champion_counters(self, champion_name: str, lane: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Los counters si ya están en caché, sin descargarlos (None si hay que pedirlos)."""
        return self._cache.get(f"counters4:{champion_name.lower()}:{normalize_lane(lane) or 'all'}")

    def get_champion_counters(self, champion_name: str, lane: Optional[str] = None) -> Dict[str, Any]:
        """
        Página de counters de un campeón en el parche actual de Lolalytics:
        - worst: Los 5 campeones que más le ganan (Peores Matchups / Counters rivales)
        - best: Los 5 campeones a los que más destroza (Mejores Matchups / Presas Fáciles)
        - patch: el parche de los datos (ej. "16.24")
        Para elegir campeón conviene get_champion_matchups, que la combina con los parches anteriores.
        """
        lane = normalize_lane(lane)
        # "counters4": todos los matchups con WR vs, WR de todos contra ese rival, Δ1, Δ2, partidas y el parche
        return self._cached(f"counters4:{champion_name.lower()}:{lane or 'all'}",
                            lambda: self._fetch_champion_counters(champion_name, lane))

    # ------------------------------------------------------------ matchups de varios parches

    def get_champion_matchups(self, champion_name: str, lane: Optional[str] = None) -> Dict[str, Any]:
        """
        Matchups de un campeón en una línea combinando el parche actual con los HISTORY_PATCHES anteriores
        (matchup_patches.combine_patches): {"patch", "patches", "matchups": {rival: {"winrate" combinado,
        "games" efectivas, "total_games", "patches": lo de cada parche, "change"}}}.
        Así, al salir un parche, unos pocos cientos de partidas no deciden solos un matchup.
        """
        lane = normalize_lane(lane)
        key = f"matchups:{champion_name.lower()}:{lane or 'all'}"
        cached = self._combined.get(key)
        if cached is not None:
            return cached

        complete, missing = True, None
        try:
            current = self.get_champion_counters(champion_name, lane)
        except LolalyticsUnavailable as e:
            # Parche recién salido: puede que aún no haya datos de este campeón en esta línea
            current, complete, missing = None, False, e
        patch = (current or {}).get("patch") or self.latest_patch()
        history = []
        for old in self.previous_patches(patch):
            page = self.get_patch_counters(champion_name, lane, old)
            if page is None:
                complete = False
            history.append(page or {"patch": old, "rows": []})
        if current is None and not any(page["rows"] for page in history):
            raise missing or LolalyticsUnavailable(f"Sin matchups de {champion_name} en Lolalytics.")

        result = combine_patches({"patch": patch, "rows": (current or {}).get("rows") or []}, history)
        self._combined.set(key, result, ttl=None if complete else HISTORY_RETRY_SECONDS)
        return result

    def cached_champion_matchups(self, champion_name: str, lane: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Los matchups combinados si ya están calculados, sin descargar nada (None si hay que pedirlos)."""
        return self._combined.get(f"matchups:{champion_name.lower()}:{normalize_lane(lane) or 'all'}")

    def get_patch_counters(self, champion_name: str, lane: Optional[str], patch: str) -> Optional[Dict[str, Any]]:
        """
        Página de counters de un parche anterior:
        {"patch", "rows": [{"name", "slug", "winrate", "all_winrate", "games"}]}.
        Se guarda semanas (ya no cambia). None si Lolalytics falló (no se reintenta en unos minutos).
        """
        lane = normalize_lane(lane)
        key = f"patch-counters:{champion_name.lower()}:{lane or 'all'}:{patch}"
        cached = self._history.get(key)
        if cached is not None:
            return cached
        if time.time() - self._history_failed.get(key, 0) < HISTORY_RETRY_SECONDS:
            return None
        log.info(f"Obteniendo counters de {champion_name} ({lane or 'general'}) del parche {patch} en Lolalytics...")
        try:
            page = self._fetch_counters_page(champion_name, lane, patch)
        except Exception as e:
            self._history_failed[key] = time.time()
            log.warning("Sin counters de %s (%s) del parche %s: %s", champion_name, lane or "general", patch, e)
            return None
        rows = [{"name": r["name"], "slug": r["slug"], "winrate": r["winrate"], "all_winrate": r["all_winrate"],
                 "delta2": r.get("delta2"), "games": r["games"]} for r in page["rows"]]
        if page.get("patch") and page["patch"] != patch:
            # Lolalytics devolvió otro parche (no tiene ese): mejor nada que contar dos veces el actual
            log.warning("Lolalytics devolvió el parche %s al pedir el %s de %s", page["patch"], patch, champion_name)
            rows = []
        value = {"patch": patch, "rows": rows}
        self._history.set(key, value, ttl=None if rows else HISTORY_EMPTY_TTL_SECONDS)
        return value

    def _patch_order(self) -> List[str]:
        """Parches del más nuevo al más viejo ("16.24", "16.23"...) según Data Dragon ([] sin conexión)."""
        with self._patch_lock:
            if self._patch_order_cache is None:
                order = self._history.get("ddragon:patches")
                if order is None:
                    order = []
                    try:
                        for version in requests.get(DDRAGON_VERSIONS_URL, timeout=5).json():
                            m = re.match(r"^(\d+)\.(\d+)\.\d+$", str(version))
                            if m and int(m.group(1)) >= 10:
                                patch = f"{int(m.group(1))}.{int(m.group(2))}"
                                if patch not in order:
                                    order.append(patch)
                        self._history.set("ddragon:patches", order, ttl=86400)
                    except Exception as e:
                        log.warning("No se pudo leer la lista de parches de Data Dragon: %s", e)
                self._patch_order_cache = order
            return self._patch_order_cache

    def latest_patch(self) -> Optional[str]:
        order = self._patch_order()
        return order[0] if order else None

    def previous_patches(self, patch: Optional[str], count: int = HISTORY_PATCHES) -> List[str]:
        """Los count parches anteriores a patch, del más reciente al más viejo."""
        if not patch:
            return []
        order = self._patch_order()
        if patch in order:
            i = order.index(patch)
            return order[i + 1:i + 1 + count]
        # Sin Data Dragon (o parche que aún no figura): el número anterior; los años tienen 24 parches
        try:
            major, minor = (int(part) for part in patch.split(".")[:2])
        except ValueError:
            return []
        out = []
        for _ in range(count):
            major, minor = (major, minor - 1) if minor > 1 else (major - 1, 24)
            out.append(f"{major}.{minor}")
        return out

    # ------------------------------------------------------------------ páginas de counters

    def _fetch_counters_page(self, champion_name: str, lane: Optional[str], patch: Optional[str] = None) -> Dict[str, Any]:
        """
        Una página de counters de Lolalytics (la del parche actual, o la de patch):
        {"patch": el parche que muestra la página, "rows": una fila por rival}. rows vacío si no tiene datos.
        """
        slug = self._slugify_champion(champion_name)
        url = f"{self.BASE_URL}/{slug}/counters/"
        params = {}
        if lane and lane in COUNTER_LANES:
            params["lane"] = lane
        if patch:
            params["patch"] = patch

        res = self.session.get(url, params=params, timeout=12)
        if res.status_code != 200:
            raise ValueError(f"No se pudieron cargar los counters de {champion_name}")

        soup = BeautifulSoup(res.text, "lxml")
        shown = re.search(r"Patch\s+([0-9]+\.[0-9]+)", soup.get_text(" ", strip=True))
        cards = soup.find_all("div", class_=re.compile(r"h-\[254px\]"))

        parsed = []
        for c in cards:
            a = c.find("a", href=re.compile(r"/vs/([a-z0-9]+)/build/"))
            if not a:
                continue
            enemy_slug = re.search(r"/vs/([a-z0-9]+)/build/", a.get("href")).group(1)
            name_el = c.find("div", class_=re.compile(r"border-b-\[1px\]"))
            name = name_el.get_text(strip=True) if name_el else enemy_slug.capitalize()

            full_text = c.get_text(separator=" ", strip=True)
            # "46.32 % VS Δ 1 -3.46 • Δ 2 -7.98 49.78 % VS 326 Games": tu WR contra él, Δ1, Δ2 y el WR
            # que consiguen todos los campeones contra él
            percents = re.findall(r"([0-9.]+) ?%", full_text)
            wr = float(percents[0]) if percents else 50.0
            all_wr = float(percents[1]) if len(percents) > 1 else None
            d1 = re.search(r"Δ ?1 ?(-?[0-9.]+)", full_text)
            d2 = re.search(r"Δ ?2 ?(-?[0-9.]+)", full_text)

            games_match = re.search(r"([0-9,]+) Games", full_text)
            games = int(games_match.group(1).replace(",", "")) if games_match else 0

            avatar_url = f"https://cdn5.lolalytics.com/champx46/{enemy_slug}.webp"
            parsed.append({
                "name": name,
                "slug": enemy_slug,
                "winrate": wr,
                "all_winrate": all_wr,
                "delta1": float(d1.group(1)) if d1 else None,
                "delta2": float(d2.group(1)) if d2 else None,
                "games": games,
                "avatar_url": avatar_url
            })
        return {"patch": shown.group(1) if shown else patch, "rows": parsed}

    def _fetch_champion_counters(self, champion_name: str, lane: Optional[str]) -> Dict[str, Any]:
        log.info(f"Obteniendo lista de counters de {champion_name} ({lane or 'general'}) en Lolalytics...")
        page = self._fetch_counters_page(champion_name, lane)
        parsed = page["rows"]
        if not parsed:
            raise LolalyticsUnavailable(f"No se encontraron counters de {champion_name} en Lolalytics "
                                        "(¿cambió el formato de la web o el parche aún no tiene datos?).")

        # Filtrar muestras confiables (mínimo 100 partidas si existen)
        valid = [p for p in parsed if p["games"] >= 100] or parsed
        worst = sorted(valid, key=lambda x: x["winrate"])[:5]
        best = sorted(valid, key=lambda x: x["winrate"], reverse=True)[:5]

        result = {
            "champion": champion_name,
            "lane": lane or "all",
            "patch": page["patch"],
            "worst": worst,
            "best": best,
            # Winrate de champion_name contra cada rival en este parche (nombre -> datos)
            "matchups": {p["name"]: {"winrate": p["winrate"], "games": p["games"]} for p in parsed},
            # Todos los matchups de la línea, para la tabla completa de la pestaña de builds
            "rows": parsed,
        }
        return result

if __name__ == "__main__":
    client = LolalyticsClient()
    
    # Prueba con un campeon
    champ = "Jinx"
    build_data = client.get_champion_build(champ)
    
    pop = build_data["most_popular"]
    print(f"\n==========================================")
    print(f" BUILD RECOMENDADA DE LOLALYTICS: {champ.upper()}")
    print(f"==========================================")
    print(f"Winrate: {pop['winrate']}% ({pop['games']:,} partidas)")
    print(f"Hechizos: {' + '.join(s['name'] for s in pop['summoner_spells'])}")
    print(f"Maxeo Habilidades: {pop['skills']['priority']}")
    
    r = pop["runes"]
    print(f"\n[RUNAS]")
    print(f"Rama Principal ({r['primary_style_name']}):")
    for perk in r["primary_runes"]:
        print(f"  • {perk['name']} (ID: {perk['id']})")
    print(f"Rama Secundaria ({r['sub_style_name']}):")
    for perk in r["secondary_runes"]:
        print(f"  • {perk['name']} (ID: {perk['id']})")
    print(f"Estadisticas (Shards):")
    for s in r["shards"]:
        print(f"  • {s['name']} (ID: {s['id']})")

    print(f"\n[ITEMS RECOMENDADOS]")
    print(f"Iniciales: {', '.join(i['name'] for i in pop['items']['starting'])}")
    print(f"Core Build: {' -> '.join(i['name'] for i in pop['items']['core'])}")

    print("\nPayload LCU listo para auto-importar:")
    print(json.dumps(r["lcu_payload"], indent=2))
