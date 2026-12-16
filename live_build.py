"""
Build en vivo durante la partida, sin IA.

Lee la API local del juego (puerto 2999, /liveclientdata/allgamedata): tu oro y tus objetos, y los objetos y el
KDA de todos los jugadores, lo mismo que ves con Tab. Con eso calcula:
- la próxima compra del orden de la build: el objeto entero si te alcanza (la tienda usa los componentes que ya
  tengas) o, si no, sus componentes más caros que puedas pagar ya;
- qué objetos del orden ya tienes;
- avisos para adelantar un situacional: un rival que se escapa (fed), mucha curación rival o un equipo rival
  cargado de daño AP o AD (según el oro que lleva en objetos de cada tipo).
"""
from collections import Counter
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ddragon import get_ddragon

FED_KILLS = 5             # bajas mínimas para considerar fed a un rival...
FED_MARGIN = 3            # ...y al menos tantas bajas más que muertes
DAMAGE_SHARE = 0.65       # parte del daño rival (oro en objetos) a partir de la que se avisa de AP o AD
MIN_ENEMY_ITEM_GOLD = 4000  # oro en objetos del rival para que ese reparto sea fiable
LIFESTEAL_ITEMS = 2       # objetos rivales con robo de vida u omnivampirismo para avisar de curación
HEALER_MIN_TIME = 600     # contra campeones que curan, la anticuración se avisa desde el minuto 10
MAX_ALERTS = 3
# Campeones cuya curación es parte de su fuerza (la anticuración les quita mucho)
HEALERS = {"Soraka", "Yuumi", "Sona", "Nami", "Milio", "Seraphine", "Aatrox", "Vladimir", "Sylas", "Warwick",
           "Dr. Mundo", "Swain", "Fiddlesticks", "Briar", "Illaoi", "Olaf", "Kayn", "Fiora", "Zac", "Maokai",
           "Darius", "Nasus", "Trundle", "Nilah", "Samira", "Ambessa"}
# Objetos completos con fuerte curación propia que no siempre llevan tag LifeSteal/SpellVamp en Data Dragon
SUSTAIN_ITEM_NAMES = {"sundered sky", "riftmaker", "unending despair"}
# Objetos cuya ID cambia al completarse su transformación (Lágrima)
EVOLVED_EQUIV = {3004: (3042,), 3003: (3040,), 3119: (3121,)}
BASIC_BOOTS_ID = 1001
MAGICAL_BOOTS_ID = 2422
TRINKET_IDS = {3330, 3340, 3363, 3364}
INVENTORY_SLOTS = 6
AD_TAGS = {"Damage", "CriticalStrike", "ArmorPenetration"}
DEFENSE_TAG = {"ad": "Armor", "ap": "SpellBlock"}
DEFENSE_TEXT = {"ad": "armadura", "ap": "resistencia mágica"}


# ------------------------------------------------------------------------------ partida

def parse_game(data: Any) -> Optional[Dict[str, Any]]:
    """
    Tu oro y los objetos y el KDA de cada jugador a partir de /liveclientdata/allgamedata.
    None si no hay una partida en curso que juegues tú (pantalla de carga, espectador...).
    """
    if not isinstance(data, dict):
        return None
    active = data.get("activePlayer") or {}
    players = data.get("allPlayers") or []
    if "currentGold" not in active or not players:
        return None
    # Primero coincidencia exacta por riotId o summonerName (evita colisión si dos jugadores comparten nombre sin #TAG)
    exact_ids = lambda p: {p.get(k) for k in ("riotId", "summonerName")} - {None, ""}
    mine_exact = exact_ids(active)
    me = next((p for p in players if exact_ids(p) & mine_exact), None)
    if not me:
        my_game_name = active.get("riotIdGameName")
        if my_game_name:
            me = next((p for p in players if p.get("riotIdGameName") == my_game_name), None)
    if not me:
        return None
    dd = get_ddragon()

    def player(p: Dict[str, Any]) -> Dict[str, Any]:
        raw = str(p.get("rawChampionName", "")).replace("game_character_displayname_", "")
        champion_id = dd.champion_id(raw) or dd.champion_id(p.get("championName", ""))
        items: List[int] = []
        for item in p.get("items") or []:
            if item.get("itemID"):
                items += [int(item["itemID"])] * max(1, int(item.get("count") or 1))
        scores = p.get("scores") or {}
        return {"champion": dd.champion_name(champion_id) or p.get("championName", ""), "champion_id": champion_id,
                "items": items, "kills": int(scores.get("kills") or 0), "deaths": int(scores.get("deaths") or 0),
                "assists": int(scores.get("assists") or 0), "level": int(p.get("level") or 0),
                "dead": bool(p.get("isDead"))}

    ult = (active.get("abilities") or {}).get("R") or {}
    return {"gold": int(active.get("currentGold") or 0),
            "me": {**player(me), "ultimate_rank": ult.get("abilityLevel"),
                   "ultimate_cd": float(ult.get("cooldownRemaining") or 0)},
            "allies": [player(p) for p in players if p is not me and p.get("team") == me.get("team")],
            "enemies": [player(p) for p in players if p.get("team") != me.get("team")],
            "game_time": int((data.get("gameData") or {}).get("gameTime") or 0)}


# ------------------------------------------------------------------------- próxima compra

def _is_trinket(item_id: int) -> bool:
    if item_id in TRINKET_IDS:
        return True
    dd = get_ddragon()
    return "Trinket" in dd.item_tags(item_id)


def _occupied_slots(owned_items: Iterable[int]) -> int:
    """Huecos reales de inventario usados (de 6), excluyendo el trinket y agrupando consumibles apilables."""
    dd = get_ddragon()
    slots = 0
    seen_consumables = set()
    for item_id in owned_items:
        if not item_id or _is_trinket(item_id):
            continue
        tags = dd.item_tags(item_id)
        if "Consumable" in tags or item_id in (2003, 2055, 2031, 2010):
            if item_id not in seen_consumables:
                seen_consumables.add(item_id)
                slots += 1
        else:
            slots += 1
    return slots


def _consume_owned(item_id: int, owned: Counter) -> bool:
    """Consume item_id de owned (incluyendo botas mágicas para Boots y evoluciones de Lágrima)."""
    if owned[item_id] > 0:
        owned[item_id] -= 1
        return True
    if item_id == BASIC_BOOTS_ID and owned[MAGICAL_BOOTS_ID] > 0:
        owned[MAGICAL_BOOTS_ID] -= 1
        return True
    for alt in EVOLVED_EQUIV.get(item_id, ()):
        if owned[alt] > 0:
            owned[alt] -= 1
            return True
    return False


def _cost_to_finish(item_id: int, owned: Counter) -> int:
    """Oro que falta para tener el objeto contando lo que ya tienes (consume de owned los componentes que usa)."""
    dd = get_ddragon()
    if _consume_owned(item_id, owned):
        return 0
    total = dd.item_gold(item_id) or 0
    recipe = dd.item_recipe(item_id)
    if not recipe:
        return total
    combine = max(0, total - sum(dd.item_gold(c) or 0 for c in recipe))   # lo que cuesta unir los componentes
    return combine + sum(_cost_to_finish(c, owned) for c in recipe)


def _shopping(item_id: int, owned: Counter, gold: int, free_slots: int) -> Tuple[List[int], int, int]:
    """
    Qué comprar ya hacia el objeto con tu oro y los huecos libres de inventario (6 máx): el objeto entero
    si te alcanza y cabe (completar desde ≥1 componente libera/mantiene hueco); si no, sus componentes más
    caros que puedas pagar y que quepan. Devuelve (objetos, oro_gastado, huecos_libres_restantes).
    """
    dd = get_ddragon()
    trial = Counter(owned)
    before_count = sum(trial.values())
    cost = _cost_to_finish(item_id, trial)
    consumed = before_count - sum(trial.values())
    net_slots = 1 - consumed  # +1 si es componente nuevo sin usar inventario, <=0 si mejora algo que ya tienes
    if cost <= gold and net_slots <= free_slots:
        owned.clear()
        owned.update(trial)
        return [item_id], cost, free_slots - net_slots
    bought, spent = [], 0
    for component in sorted(dd.item_recipe(item_id), key=lambda c: -(dd.item_gold(c) or 0)):
        if _consume_owned(component, owned):
            continue
        more, comp_cost, free_slots = _shopping(component, owned, gold - spent, free_slots)
        bought += more
        spent += comp_cost
    return bought, spent, free_slots


def next_purchase(order: Iterable[int], owned_items: Iterable[int], gold: int) -> Dict[str, Any]:
    """
    La próxima compra del orden de la build (el primer objeto que aún no tienes) y qué objetos del orden
    ya tienes. Las mejoras del objeto de support no se compran: se completan con su misión.
    Reconoce evoluciones de Lágrima (Muramana, Seraph's, Fimbulwinter), botas alternativas ya compradas,
    Botas Mágicas (runa) y el límite de 6 huecos de inventario.
    """
    dd = get_ddragon()
    owned_list = list(owned_items)
    owned = Counter(owned_list)
    free_slots = max(0, INVENTORY_SLOTS - _occupied_slots(owned_list))
    progress, target = [], None
    for item_id in order:
        if _consume_owned(item_id, owned):
            progress.append({"id": item_id, "done": True})
        elif dd.item_is_boots(item_id) and any(dd.item_is_boots(oid) and owned[oid] > 0 for oid in list(owned)):
            # En LoL solo puedes llevar un par de botas: si compraste otras (p. ej. situacionales), el hueco está cubierto
            other_boot = next(oid for oid in list(owned) if dd.item_is_boots(oid) and owned[oid] > 0)
            owned[other_boot] -= 1
            progress.append({"id": item_id, "done": True})
        elif dd.item_from_quest(item_id):
            progress.append({"id": item_id, "done": False, "quest": True})
        else:
            progress.append({"id": item_id, "done": False})
            target = target or item_id
    if target is None:
        return {"progress": progress, "target": None}
    remaining = _cost_to_finish(target, Counter(owned))
    buy, spent, _ = _shopping(target, Counter(owned), gold, free_slots)
    return {"progress": progress, "target": target, "remaining": remaining, "buy": buy, "spent": spent,
            "missing": max(0, remaining - gold)}


# ---------------------------------------------------------------------------------- avisos

def _damage_split(items: Iterable[int]) -> Tuple[float, float]:
    """Oro en objetos de daño físico y mágico (los híbridos cuentan a medias)."""
    dd = get_ddragon()
    ad = ap = 0.0
    for item_id in items:
        tags, gold = set(dd.item_tags(item_id)), dd.item_gold(item_id) or 0
        is_ap = "SpellDamage" in tags
        # La velocidad de ataque es daño físico salvo en objetos de magos y supports (Ardent Censer, Nashor's)
        is_ad = bool(tags & AD_TAGS) or ("AttackSpeed" in tags and not is_ap)
        if is_ap and is_ad:
            ad, ap = ad + gold / 2, ap + gold / 2
        elif is_ad:
            ad += gold
        elif is_ap:
            ap += gold
    return ad, ap


def _damage_kind(player: Dict[str, Any]) -> Optional[str]:
    """"ad" o "ap": por sus objetos o, si aún no tiene de daño, por su campeón."""
    ad, ap = _damage_split(player["items"])
    if ad or ap:
        return "ad" if ad >= ap else "ap"
    kind = get_ddragon().damage_type(player.get("champion_id"))
    return kind if kind in ("ad", "ap") else None


def live_alerts(game: Dict[str, Any], candidates: List[int],
                my_damage: Optional[str] = None, mode: str = "") -> List[Dict[str, Any]]:
    """
    Avisos para adelantar un situacional. candidates: objetos que encajan con tu campeón (los situacionales de la
    IA y los habituales de Lolalytics), por orden de preferencia; para cada aviso se sugiere el primero que sirve
    y aún no tienes. my_damage: tu tipo de daño, para la anticuración de respaldo si ninguno de ellos la tiene.
    """
    dd = get_ddragon()
    mine = game["me"]["items"]
    owned = set(mine)
    pool = [c for c in dict.fromkeys(candidates) if c not in owned and dd.item_available(c, mode)
            and not dd.item_from_quest(c) and not (dd.item_is_boots(c) and any(dd.item_is_boots(i) for i in owned))]
    used: set = set()
    alerts: List[Dict[str, Any]] = []

    def suggest(fits: Callable[[int], bool]) -> Optional[int]:
        item = next((c for c in pool if c not in used and fits(c)), None)
        if item:
            used.add(item)
        return item

    def has_tag(tag: str) -> bool:
        return any(tag in dd.item_tags(i) for i in mine)

    # 1. Un rival que se escapa: defensa contra su tipo de daño
    enemies = game["enemies"]
    fed = max(enemies, key=lambda e: (e["kills"] - e["deaths"], e["kills"]), default=None)
    if fed and fed["kills"] >= FED_KILLS and fed["kills"] - fed["deaths"] >= FED_MARGIN:
        kind = _damage_kind(fed)
        score = f"{fed['kills']}/{fed['deaths']}/{fed['assists']}"
        if kind:
            alerts.append({"kind": "fed", "text": f"{fed['champion']} va {score}: prioriza {DEFENSE_TEXT[kind]}.",
                           "item": suggest(lambda c: DEFENSE_TAG[kind] in dd.item_tags(c))})
        else:
            alerts.append({"kind": "fed", "text": f"{fed['champion']} va {score}: juega con cuidado a su alrededor.",
                           "item": None})

    # 2. Mucha curación: anticuración (si aún no tienes)
    # Solo objetos completos (evita que 2 Doran's Blade en minuto 0 disparen anticuración)
    if not any(dd.item_antiheal(i) for i in mine):
        healers = [e["champion"] for e in enemies if e["champion"] in HEALERS]

        def is_sustain_item(item_id: int) -> bool:
            if not dd.item_is_complete(item_id):
                return False
            if set(dd.item_tags(item_id)) & {"LifeSteal", "SpellVamp"}:
                return True
            return (dd.item_name(item_id) or "").strip().lower() in SUSTAIN_ITEM_NAMES

        vamps = [e["champion"] for e in enemies for i in e["items"] if is_sustain_item(i)]
        if len(vamps) >= LIFESTEAL_ITEMS or (healers and game.get("game_time", 0) >= HEALER_MIN_TIME):
            who = ", ".join(dict.fromkeys(healers + vamps))
            item = suggest(dd.item_antiheal) or _cheap_antiheal(my_damage, owned, mode)
            if item:
                used.add(item)
            alerts.append({"kind": "antiheal", "text": f"Mucha curación rival ({who}): compra anticuración.",
                           "item": item})

    # 3. El rival se cargó de un tipo de daño: la defensa contra él
    ad, ap = 0.0, 0.0
    for enemy in enemies:
        enemy_ad, enemy_ap = _damage_split(enemy["items"])
        ad, ap = ad + enemy_ad, ap + enemy_ap
    if ad + ap >= MIN_ENEMY_ITEM_GOLD:
        for kind, share in (("ap", ap / (ad + ap)), ("ad", ad / (ad + ap))):
            if share >= DAMAGE_SHARE and not has_tag(DEFENSE_TAG[kind]) \
                    and not any(a["kind"] == "fed" and a["item"] and DEFENSE_TAG[kind] in dd.item_tags(a["item"])
                                for a in alerts):
                label = "mágico" if kind == "ap" else "físico"
                alerts.append({"kind": kind, "text": f"El {round(share * 100)}% del oro ofensivo identificado es de perfil {label}: "
                                                     f"ponte {DEFENSE_TEXT[kind]}.",
                               "item": suggest(lambda c, tag=DEFENSE_TAG[kind]: tag in dd.item_tags(c))})
    return alerts[:MAX_ALERTS]


def _cheap_antiheal(my_damage: Optional[str], owned: set, mode: str = "") -> Optional[int]:
    """La anticuración más barata que encaja con tu tipo de daño (por ejemplo, Oblivion Orb para un mago)."""
    tag = {"ap": "SpellDamage", "ad": "Damage"}.get(my_damage or "", "Armor")
    options = [i for i in get_ddragon().antiheal_items(mode) if tag in i["tags"] and i["id"] not in owned]
    return min(options, key=lambda i: i["gold"] or 0)["id"] if options else None
