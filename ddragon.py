"""
Datos estáticos del juego desde Data Dragon (y CommunityDragon para los fragmentos de runas):
catálogo de campeones con sus clases, ramas de runas, hechizos de invocador e iconos.

Se guardan en %APPDATA%\\LoLCompanion\\ddragon (un archivo por parche) y se actualizan en segundo
plano cuando sale un parche nuevo, así la app no depende de los datos con los que se compiló.
Sin conexión usa lo último guardado o, la primera vez, el catálogo de campeones empaquetado.
"""
import logging
import os
import re
import sys
import json
import threading
import requests
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Set, Tuple

log = logging.getLogger(__name__)

DDRAGON_URL = "https://ddragon.leagueoflegends.com"
CDRAGON_PERKS_URL = "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default/v1/perks.json"
CDRAGON_ASSETS_URL = "https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default/"
FALLBACK_VERSION = "14.21.1"
STARTING_GOLD = 500   # oro con el que empieza cada jugador en la Grieta del Invocador

# Campeones cuyas puntuaciones de Data Dragon (info.attack / info.magic) dan una clase de daño incorrecta
DAMAGE_TYPE_OVERRIDES = {"Belveth": "ad", "Gwen": "ap", "Qiyana": "ad"}

# Habilidades de los campeones para la IA (un archivo aparte: no se descargan todas, solo las de cada partida)
KITS_FILE = "kits.json"
KITS_FORMAT = 2        # súbelo si cambia lo que se guarda de cada campeón: el archivo se vuelve a generar
KIT_TEXT_CHARS = 170   # descripción corta: la primera frase o dos de cada habilidad


def _short_text(raw: Any, limit: int = KIT_TEXT_CHARS) -> str:
    """Descripción de Data Dragon sin etiquetas HTML ni marcadores (%i:OnHit%, {{ e1 }}), recortada a las primeras frases."""
    text = re.sub(r"<[^>]+>|%i:[^%\s]*%|\{\{[^}]*\}\}", " ", str(raw or ""))
    text = re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s+", " ", text)).strip()
    if len(text) <= limit:
        return text
    cut = text.rfind(". ", 0, limit)
    return text[:cut + 1] if cut >= 40 else text[:limit].rstrip() + "…"


def _cache_dir() -> str:
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "LoLCompanion", "ddragon")


def _bundled_dir() -> str:
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _version_key(version: str) -> Tuple[int, ...]:
    """'16.21.1' -> (16, 21, 1); () si no es una versión."""
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return ()


def _normalize(name: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class DataDragon:
    def __init__(self, cache_dir: Optional[str] = None):
        self.cache_dir = cache_dir or _cache_dir()
        self._refresh_lock = threading.Lock()
        self._kits_lock = threading.Lock()
        self._kits: Optional[Dict[str, Any]] = None
        self._set_data({})
        self._load_from_disk()

    # ------------------------------------------------------------------ carga

    def _set_data(self, data: Dict[str, Any]):
        """Reemplaza todos los datos de una vez: una lectura concurrente ve el conjunto viejo o el nuevo."""
        champions = {int(k): {**v, "key": int(k)} for k, v in data.get("champions", {}).items()}
        by_name = {}
        for key, champ in champions.items():
            for alias in (champ.get("name"), champ.get("id")):
                if _normalize(alias):
                    by_name[_normalize(alias)] = key
        self._data = {
            "version": data.get("version"),
            "champions": champions,
            "by_name": by_name,
            "styles": {int(k): v for k, v in data.get("styles", {}).items()},
            "runes": {int(k): v for k, v in data.get("runes", {}).items()},
            "spells": {int(k): v for k, v in data.get("spells", {}).items()},
            "shards": {int(k): v for k, v in data.get("shards", {}).items()},
            "items": {int(k): v for k, v in data.get("items", {}).items()},
        }

    def _load_from_disk(self):
        """Carga el último parche guardado; si no hay ninguno, el catálogo de campeones empaquetado."""
        versions = []
        if os.path.isdir(self.cache_dir):
            versions = [f[:-5] for f in os.listdir(self.cache_dir) if f.endswith(".json") and _version_key(f[:-5])]
        for version in sorted(versions, key=_version_key, reverse=True):
            try:
                with open(os.path.join(self.cache_dir, f"{version}.json"), "r", encoding="utf-8") as f:
                    self._set_data(json.load(f))
                return
            except (OSError, ValueError):
                continue

        try:
            with open(os.path.join(_bundled_dir(), "champions_cache.json"), "r", encoding="utf-8") as f:
                names = json.load(f)
            with open(os.path.join(_bundled_dir(), "champions_folder_cache.json"), "r", encoding="utf-8") as f:
                folders = json.load(f)
            self._set_data({"champions": {k: {"id": folders.get(k, ""), "name": v, "tags": [], "info": {}}
                                          for k, v in names.items()}})
        except (OSError, ValueError) as e:
            log.warning(f"No se pudo cargar el catálogo de campeones empaquetado: {e}")

    def refresh(self) -> bool:
        """Descarga los datos del último parche si cambió. Devuelve True si los datos quedan al día."""
        with self._refresh_lock:
            try:
                latest = requests.get(f"{DDRAGON_URL}/api/versions.json", timeout=5).json()[0]
                # Las cachés antiguas no traen objetos (o no los clasifican, o no traen precios ni recetas):
                # se vuelve a descargar el parche
                items_ok = self._data["items"] and "aram" in next(iter(self._data["items"].values()))
                runes_ok = self._data["runes"] and "slot" in next(iter(self._data["runes"].values()))
                if latest == self._data["version"] and items_ok and runes_ok:
                    return True
                cdn = f"{DDRAGON_URL}/cdn/{latest}/data/en_US"
                champions = requests.get(f"{cdn}/champion.json", timeout=10).json()["data"]
                styles = requests.get(f"{cdn}/runesReforged.json", timeout=10).json()
                spells = requests.get(f"{cdn}/summoner.json", timeout=10).json()["data"]
                items = requests.get(f"{cdn}/item.json", timeout=10).json()["data"]

                data = {
                    "version": latest,
                    "champions": {c["key"]: {"id": c["id"], "name": c["name"], "tags": c.get("tags", []), "info": c.get("info", {})}
                                  for c in champions.values()},
                    "styles": {},
                    "runes": {},
                    "spells": {s["key"]: {"id": s["id"], "name": s["name"]} for s in spells.values()},
                    "shards": self._fetch_shards(),
                    "items": {k: self._item_entry(i) for k, i in items.items() if k.isdigit()},
                }
                for style in styles:
                    data["styles"][style["id"]] = {"name": style["name"], "icon": style["icon"]}
                    for slot_index, slot in enumerate(style.get("slots", [])):
                        for rune in slot.get("runes", []):
                            # slot 0 = piedra angular; 1-3 = filas (la secundaria usa dos filas distintas de 1-3)
                            data["runes"][rune["id"]] = {"style": style["id"], "name": rune["name"], "icon": rune["icon"],
                                                         "slot": slot_index}
            except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as e:
                log.warning(f"No se pudieron actualizar los datos de Data Dragon: {e}")
                return False

            self._save(data)
            self._set_data(data)
            log.info(f"Datos de Data Dragon actualizados al parche {latest}")
            return True

    @staticmethod
    def _item_entry(item: Dict[str, Any]) -> Dict[str, Any]:
        """
        Datos de un objeto de item.json: nombre, disponibilidad, precio total, si es un objeto final o unas
        botas y si sirve para empezar la partida (cabe en el oro inicial).
        """
        tags = item.get("tags", [])
        gold = item.get("gold", {})
        total = int(gold.get("total", 0) or 0)
        purchasable = bool(gold.get("purchasable", False)) and item.get("inStore", True) is not False
        is_boots = "Boots" in tags and bool(item.get("from"))  # botas mejoradas (no las básicas)
        # Final: no se mejora en nada más. Caros, o con receta (las mejoras del objeto de support cuestan 400)
        is_final = (not item.get("into") and (total >= 1000 or bool(item.get("from")))
                    and not item.get("requiredChampion") and not item.get("requiredAlly")
                    and "Consumable" not in tags and "Trinket" not in tags)
        # Inicio: lo que se compra con el oro inicial (Doran's, objeto de support, mascota de jungla, pociones...).
        # Sin trinkets (son gratis), sin elixires (cuestan 500 pero no se pueden comprar a nivel 1) y sin nada con
        # receta (las mejoras del objeto de support se consiguen con su misión)
        is_starter = (purchasable and 0 < total <= STARTING_GOLD and "Trinket" not in tags and not item.get("from")
                      and not item.get("requiredChampion") and not ("Consumable" in tags and total >= 300))
        return {
            "name": item.get("name", ""),
            "purchasable": purchasable,
            "aram": bool(item.get("maps", {}).get("12", False)),
            "sr": bool(item.get("maps", {}).get("11", False)),
            "complete": bool(is_final or is_boots),
            "boots": is_boots,
            "gold": total,
            "starter": is_starter,
            # Para la build en vivo: de qué se arma, qué da (Armor, SpellBlock, SpellDamage, LifeSteal...)
            # y si aplica Heridas (anticuración: "Grievous Wounds" o "40% Wounds" en la descripción)
            "recipe": [int(c) for c in item.get("from") or [] if str(c).isdigit()],
            "tags": list(tags),
            "antiheal": bool(re.search(r"\bWounds\b", item.get("description", ""))),
        }

    @staticmethod
    def _fetch_shards() -> Dict[int, Dict[str, str]]:
        """Nombres e iconos de los fragmentos de estadísticas (Data Dragon no los incluye)."""
        try:
            perks = requests.get(CDRAGON_PERKS_URL, timeout=10).json()
            return {p["id"]: {"name": p["name"],
                              "icon": CDRAGON_ASSETS_URL + p["iconPath"].replace("/lol-game-data/assets/", "").lower()}
                    for p in perks if 5000 <= p.get("id", 0) < 6000 and p.get("iconPath")}
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
            log.warning(f"No se pudieron cargar los fragmentos de runas desde CommunityDragon: {e}")
            return {}

    def _save(self, data: Dict[str, Any]):
        """Guarda el parche descargado de forma atómica y borra los anteriores."""
        tmp = None
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            current = f"{data['version']}.json"
            target = os.path.join(self.cache_dir, current)
            tmp = target + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, target)
            tmp = None
            for name in os.listdir(self.cache_dir):
                if name != current and name.endswith(".json") and _version_key(name[:-5]):
                    os.remove(os.path.join(self.cache_dir, name))
        except OSError as e:
            log.warning(f"No se pudo guardar la caché de Data Dragon: {e}")
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ------------------------------------------------------------- consultas

    @property
    def version(self) -> str:
        return self._data["version"] or FALLBACK_VERSION

    def _champion(self, champion: Any) -> Optional[Dict[str, Any]]:
        """Busca por ID numérico, nombre ("Wukong") o identificador interno ("MonkeyKing")."""
        key = _to_int(champion)
        if key is None:
            key = self._data["by_name"].get(_normalize(champion))
        return self._data["champions"].get(key)

    def champion_id(self, champion: Any) -> Optional[int]:
        champ = self._champion(champion)
        return champ["key"] if champ else None

    def champion_name(self, champion: Any) -> Optional[str]:
        champ = self._champion(champion)
        return champ["name"] if champ else None

    def champion_folder(self, champion: Any) -> Optional[str]:
        """Identificador interno del campeón (ej. 'MonkeyKing'), usado en carpetas y URLs."""
        champ = self._champion(champion)
        return (champ.get("id") or None) if champ else None

    # Enchanters de utilidad: su daño no equivale al de un carry AP para decidir si el equipo es mono-daño
    ENCHANTERS = {"Soraka", "Lulu", "Janna", "Milio", "Yuumi", "Sona", "Nami", "Renata", "Ivern", "Taric"}

    def damage_type(self, champion: Any) -> Optional[str]:
        """'tank', 'ap' o 'ad' según las etiquetas y puntuaciones de Data Dragon (None si no se conoce)."""
        champ = self._champion(champion)
        if not champ or not champ.get("tags"):
            return None
        if champ.get("id") in DAMAGE_TYPE_OVERRIDES:
            return DAMAGE_TYPE_OVERRIDES[champ["id"]]
        tags, info = champ["tags"], champ.get("info", {})
        if tags[0] == "Tank" or (tags[0] == "Support" and "Tank" in tags):
            return "tank"
        if tags[0] == "Mage" or (tags[0] == "Support" and "Mage" in tags):
            return "ap"
        return "ap" if info.get("magic", 0) > info.get("attack", 0) else "ad"

    def is_enchanter(self, champion: Any) -> bool:
        """True si es un support enchanter de utilidad (no cuenta como amenaza AP principal)."""
        champ = self._champion(champion)
        if not champ:
            return False
        return champ.get("id") in self.ENCHANTERS or champ.get("name") in self.ENCHANTERS

    def is_frontline(self, champion: Any) -> bool:
        """True si aporta frontline (tanques puros y bruisers/juggernauts con etiqueta Tank)."""
        champ = self._champion(champion)
        if not champ:
            return False
        if self.damage_type(champion) == "tank":
            return True
        return "Tank" in (champ.get("tags") or [])

    def rune_style(self, rune_id: Any) -> Optional[int]:
        rune = self._data["runes"].get(_to_int(rune_id))
        return rune["style"] if rune else None

    def rune(self, rune_id: Any) -> Optional[Dict[str, Any]]:
        """Datos de una runa (estilo, nombre, icono y fila "slot")."""
        return self._data["runes"].get(_to_int(rune_id))

    def rune_id_by_name(self, name: Any) -> Optional[int]:
        wanted = _normalize(name)
        return next((rid for rid, r in self._data["runes"].items() if wanted and _normalize(r["name"]) == wanted), None)

    def style_id_by_name(self, name: Any) -> Optional[int]:
        wanted = _normalize(name)
        return next((sid for sid, st in self._data["styles"].items() if wanted and _normalize(st["name"]) == wanted), None)

    def rune_catalog(self) -> Dict[str, List[List[str]]]:
        """Árbol -> filas de runas (fila 0 = piedras angulares), para el prompt de la IA."""
        catalog: Dict[str, List[List[str]]] = {}
        for rune in self._data["runes"].values():
            if "slot" not in rune:
                continue
            rows = catalog.setdefault(self.style_name(rune["style"]) or str(rune["style"]), [])
            while len(rows) <= rune["slot"]:
                rows.append([])
            rows[rune["slot"]].append(rune["name"])
        return catalog

    def style_name(self, style_id: Any) -> Optional[str]:
        style = self._data["styles"].get(_to_int(style_id))
        return style["name"] if style else None

    def shard_name(self, shard_id: Any) -> Optional[str]:
        shard = self._data["shards"].get(_to_int(shard_id))
        return shard["name"] if shard else None

    def perk_icon_url(self, perk_id: Any) -> Optional[str]:
        """Icono de una runa (Data Dragon) o de un fragmento de estadísticas (CommunityDragon)."""
        perk_id = _to_int(perk_id)
        rune = self._data["runes"].get(perk_id)
        if rune:
            return f"{DDRAGON_URL}/cdn/img/{rune['icon']}"
        shard = self._data["shards"].get(perk_id)
        return shard["icon"] if shard else None

    def style_icon_url(self, style_id: Any) -> Optional[str]:
        style = self._data["styles"].get(_to_int(style_id))
        return f"{DDRAGON_URL}/cdn/img/{style['icon']}" if style else None

    def has_item_data(self) -> bool:
        return bool(self._data["items"])

    def item_available(self, item_id: Any, mode: str = "") -> bool:
        """
        True si el objeto existe y se puede comprar en el mapa seleccionado.
        Sin catálogo de objetos (sin conexión la primera vez) no se descarta nada.
        """
        if not self._data["items"]:
            return True
        item = self._data["items"].get(_to_int(item_id))
        if not item or not item.get("purchasable"):
            return False
        if (mode or "").upper() == "ARAM":
            # Cachés antiguas sin la bandera de mapa, hasta que termine refresh().
            return bool(item.get("aram", item.get("sr")))
        return bool(item.get("sr"))

    def completed_items(self, mode: str = "") -> List[Dict[str, Any]]:
        """Objetos finales y botas que se pueden comprar en el mapa en este parche (para la IA)."""
        # Hay variantes del mismo objeto con IDs especiales (p. ej. 3001 y 223001): se queda el ID normal
        by_name: Dict[str, Dict[str, Any]] = {}
        for item_id in sorted(self._data["items"]):
            item = self._data["items"][item_id]
            if item.get("complete") and self.item_available(item_id, mode):
                by_name.setdefault(item["name"], {"id": item_id, "name": item["name"], "boots": item.get("boots", False)})
        return sorted(by_name.values(), key=lambda i: i["name"])

    def item_id_by_name(self, name: Any, mode: str = "") -> Optional[int]:
        """ID de un objeto disponible en la Grieta a partir de su nombre en inglés (ignora mayúsculas y signos)."""
        wanted = _normalize(name)
        if not wanted:
            return None
        for item_id in sorted(self._data["items"]):
            item = self._data["items"][item_id]
            if _normalize(item["name"]) == wanted and self.item_available(item_id, mode):
                return item_id
        return None

    def starter_items(self, mode: str = "") -> List[Dict[str, Any]]:
        """Objetos que se pueden comprar con el oro inicial en la Grieta (para la IA), con su precio."""
        by_name: Dict[str, Dict[str, Any]] = {}
        for item_id in sorted(self._data["items"]):
            item = self._data["items"][item_id]
            if not self.item_available(item_id, mode):
                continue
            if item.get("starter") or (mode == "ARAM" and 0 < (item.get("gold") or 0) <= 1400
                                       and "Trinket" not in item.get("tags", [])):
                by_name.setdefault(item["name"], {"id": item_id, "name": item["name"], "gold": item.get("gold")})
        return sorted(by_name.values(), key=lambda i: i["name"])

    def item_gold(self, item_id: Any) -> Optional[int]:
        """Precio total del objeto (None si no se conoce: cachés de Data Dragon sin precios)."""
        item = self._data["items"].get(_to_int(item_id))
        return item.get("gold") if item else None

    def item_is_starter(self, item_id: Any) -> Optional[bool]:
        """Si se puede comprar al empezar la partida (None si la caché no lo sabe)."""
        item = self._data["items"].get(_to_int(item_id))
        return item.get("starter") if item else None

    def item_is_complete(self, item_id: Any) -> bool:
        """Si es un objeto final o unas botas mejoradas (lo que cuenta como hueco de la build)."""
        item = self._data["items"].get(_to_int(item_id))
        return bool(item and item.get("complete"))

    def item_is_boots(self, item_id: Any) -> bool:
        item = self._data["items"].get(_to_int(item_id))
        return bool(item and item.get("boots"))

    def item_recipe(self, item_id: Any) -> List[int]:
        """Componentes con los que se arma el objeto ([] si es básico o no se conoce)."""
        item = self._data["items"].get(_to_int(item_id))
        return list(item.get("recipe") or []) if item else []

    def item_tags(self, item_id: Any) -> List[str]:
        item = self._data["items"].get(_to_int(item_id))
        return list(item.get("tags") or []) if item else []

    def item_resists(self, item_id: Any) -> Set[str]:
        """Qué resistencias da el objeto: {"armor"}, {"mr"}, las dos o ninguna (según sus etiquetas)."""
        tags = set(self.item_tags(item_id))
        return ({"armor"} if "Armor" in tags else set()) | ({"mr"} if tags & {"SpellBlock", "MagicResist"} else set())

    def item_antiheal(self, item_id: Any) -> bool:
        item = self._data["items"].get(_to_int(item_id))
        return bool(item and item.get("antiheal"))

    def item_from_quest(self, item_id: Any, _depth: int = 0) -> bool:
        """
        True si el objeto no se compra sino que se consigue con una misión: algún componente de su receta
        no está en la tienda (las mejoras del objeto de support salen de World Atlas cumpliendo su misión).
        """
        if _depth > 4:
            return False
        # Algunos catálogos indican la misión explícitamente y omiten la receta.
        if (self._data["items"].get(_to_int(item_id)) or {}).get("quest"):
            return True
        for component in self.item_recipe(item_id):
            entry = self._data["items"].get(component)
            if entry and (not entry.get("purchasable") or self.item_from_quest(component, _depth + 1)):
                return True
        return False

    def antiheal_items(self, mode: str = "") -> List[Dict[str, Any]]:
        """Objetos con anticuración que se pueden comprar en la Grieta (componentes incluidos), con sus etiquetas."""
        by_name: Dict[str, Dict[str, Any]] = {}
        for item_id in sorted(self._data["items"]):
            item = self._data["items"][item_id]
            if item.get("antiheal") and self.item_available(item_id, mode):
                by_name.setdefault(item["name"], {"id": item_id, "name": item["name"], "gold": item.get("gold"),
                                                  "tags": item.get("tags") or []})
        return list(by_name.values())

    def item_icon_url(self, item_id: Any) -> str:
        return f"{DDRAGON_URL}/cdn/{self.version}/img/item/{_to_int(item_id)}.png"

    def item_name(self, item_id: Any) -> Optional[str]:
        item = self._data["items"].get(_to_int(item_id))
        return item["name"] if item else None

    def spell_key_name(self, spell_key: Any) -> Optional[str]:
        """Identificador interno del hechizo (4 -> 'SummonerFlash'), usado en las URLs de iconos."""
        spell = self._data["spells"].get(_to_int(spell_key))
        return spell["id"] if spell else None

    def spell_icon_url(self, spell_key: Any) -> Optional[str]:
        spell_id = self.spell_key_name(spell_key)
        return f"{DDRAGON_URL}/cdn/{self.version}/img/spell/{spell_id}.png" if spell_id else None

    def spell_name(self, spell_key: Any) -> Optional[str]:
        """Nombre en inglés de un hechizo de invocador por su número (4 -> 'Flash')."""
        spell = self._data["spells"].get(_to_int(spell_key))
        return spell["name"] if spell else None

    def spell_name_by_id(self, spell_id: Any) -> Optional[str]:
        """Nombre a partir del identificador interno ('SummonerDot' -> 'Ignite'). Los Castigos mejorados son 'Smite'."""
        wanted = str(spell_id or "")
        name = next((s["name"] for s in self._data["spells"].values() if wanted and s.get("id") == wanted), None)
        return name or ("Smite" if "Smite" in wanted else None)

    # ------------------------------------------------------------ habilidades

    def champion_kits(self, champions: List[Any], fetch: bool = True) -> Dict[str, Dict[str, Any]]:
        """
        Pasiva y habilidades (Q, W, E y R: nombre, descripción corta y enfriamiento) de cada campeón en el
        parche actual, en el orden recibido. Para la IA: así no confunde habilidades ni se pierde con
        campeones más nuevos que ella. Se descargan una vez por campeón y parche y quedan en kits.json;
        sin conexión (o con fetch=False) se omiten los que falten.
        """
        if not self._data["version"]:
            return {}
        kits = self._load_kits()
        folders = {}
        for champion in champions:
            folder = self.champion_folder(champion)
            if folder and champion not in folders:
                folders[champion] = folder
        missing = sorted({f for f in folders.values() if f not in kits["champions"]})
        if missing and fetch:
            with ThreadPoolExecutor(max_workers=5) as pool:
                fetched = {f: kit for f, kit in zip(missing, pool.map(self._fetch_kit, missing)) if kit}
            if fetched:
                with self._kits_lock:
                    kits["champions"].update(fetched)
                    self._save_kits(kits)
        return {str(champion): kits["champions"][folder] for champion, folder in folders.items()
                if folder in kits["champions"]}

    def _load_kits(self) -> Dict[str, Any]:
        with self._kits_lock:
            if self._kits is None or self._kits.get("version") != self._data["version"]:
                stored: Any = {}
                try:
                    with open(os.path.join(self.cache_dir, KITS_FILE), "r", encoding="utf-8") as f:
                        stored = json.load(f)
                except (OSError, ValueError):
                    pass
                if not isinstance(stored, dict) or stored.get("version") != self._data["version"] \
                        or stored.get("format") != KITS_FORMAT or not isinstance(stored.get("champions"), dict):
                    stored = {"version": self._data["version"], "format": KITS_FORMAT, "champions": {}}
                self._kits = stored
            return self._kits

    def _save_kits(self, kits: Dict[str, Any]) -> None:
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            path = os.path.join(self.cache_dir, KITS_FILE)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(kits, f)
            os.replace(path + ".tmp", path)
        except OSError as e:
            log.warning("No se pudieron guardar las habilidades de los campeones: %s", e)

    def _fetch_kit(self, folder: str) -> Optional[Dict[str, Any]]:
        url = f"{DDRAGON_URL}/cdn/{self.version}/data/en_US/champion/{folder}.json"
        try:
            data = requests.get(url, timeout=6).json()["data"][folder]
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            log.warning("No se pudieron descargar las habilidades de %s: %s", folder, e)
            return None
        return self.kit_entry(data)

    @staticmethod
    def kit_entry(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Resumen de las habilidades de un campeón a partir de su archivo de Data Dragon (champion/<id>.json)."""
        spells = data.get("spells") or []
        if len(spells) != 4:
            return None
        passive = data.get("passive") or {}
        return {
            "passive": {"name": passive.get("name", ""), "text": _short_text(passive.get("description"))},
            "spells": [{"key": key, "name": spell.get("name", ""), "text": _short_text(spell.get("description")),
                        "cooldown": str(spell.get("cooldownBurn") or "")}
                       for key, spell in zip("QWER", spells)],
        }


_instance: Optional[DataDragon] = None
_instance_lock = threading.Lock()


def get_ddragon() -> DataDragon:
    """Instancia compartida: carga lo guardado al instante y busca un parche nuevo en segundo plano."""
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = DataDragon()
            threading.Thread(target=_instance.refresh, daemon=True).start()
    return _instance
