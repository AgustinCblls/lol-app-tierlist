"""
Enfoques tácticos independientes para el Asesor de Picks.

En lugar de mezclar en una sola puntuación el 1v1 de línea, la sinergia 2v2/equipo y el counter a toda
la composición rival (lo que distorsionaría las probabilidades reales de Lolalytics), este módulo evalúa
cada ángulo por separado sobre los candidatos jugables de tu rol:

1. "lane": mejor pick puro para tu línea (1v1 counter si el rival ya eligió, o más seguro a ciegas).
2. "synergy": mejor sinergia 2v2 en bot (ADC + Support) o combo/equilibrio con tus aliados ya elegidos.
3. "utility": mejor respuesta táctica / anti-comp contra las amenazas del conjunto del equipo rival
   (movilidad/dashes, tanques, dive/asesinos, poke, curación, daño mono-AD o mono-AP).
"""
from typing import Any, Dict, List, Optional, Set, Tuple

from lolalytics import slugify_champion


def _slugs(*names: str) -> Set[str]:
    return {slugify_champion(n) for n in names}


# ------------------------------------------------------------------ Sinergia Bot 2v2

ADC_ARCHETYPE: Dict[str, str] = {}
for _arch, _champs in {
    "hypercarry": (
        "Jinx", "Kog'Maw", "Twitch", "Aphelios", "Vayne", "Zeri", "Smolder", "Sivir", "Yunara",
    ),
    "all_in": (
        "Samira", "Draven", "Lucian", "Kalista", "Tristana", "Kai'Sa", "Nilah", "Yasuo",
    ),
    "poke": (
        "Caitlyn", "Ezreal", "Varus", "Jhin", "Ashe", "Miss Fortune", "Corki", "Ziggs", "Seraphine",
    ),
    "skirmisher": (
        "Xayah",
    ),
}.items():
    for _c in _champs:
        ADC_ARCHETYPE.setdefault(slugify_champion(_c), _arch)

SUPPORT_ARCHETYPE: Dict[str, str] = {}
for _arch, _champs in {
    "enchanter": (
        "Lulu", "Milio", "Janna", "Nami", "Soraka", "Sona", "Yuumi", "Karma", "Seraphine", "Renata Glasc",
    ),
    "engage": (
        "Nautilus", "Leona", "Rell", "Thresh", "Alistar", "Pyke", "Blitzcrank", "Rakan", "Amumu", "Maokai", "Pantheon",
    ),
    "poke": (
        "Lux", "Morgana", "Xerath", "Zyra", "Vel'Koz", "Brand", "Senna", "Bard", "Hwei", "Swain", "Neeko", "Heimerdinger",
    ),
    "warden": (
        "Braum", "Taric", "Tahm Kench", "Poppy", "Shen", "Galio",
    ),
}.items():
    for _c in _champs:
        SUPPORT_ARCHETYPE.setdefault(slugify_champion(_c), _arch)

# (arquetipo_adc, arquetipo_support) -> (peso, explicación)
BOT_ARCHETYPE_SYNERGY: Dict[Tuple[str, str], Tuple[float, str]] = {
    ("hypercarry", "enchanter"): (2.8, "protección y buffos ideales para escalar juntos"),
    ("hypercarry", "warden"): (2.6, "peel sólido para proteger al hypercarry en peleas"),
    ("all_in", "engage"): (2.9, "combo explosivo de all-in y CC en línea 2v2"),
    ("all_in", "warden"): (2.0, "aguante y contra-iniciación para escaramuzas en bot"),
    ("poke", "poke"): (2.5, "presión constante de rango y control de oleada 2v2"),
    ("poke", "engage"): (2.1, "setup de CC para encadenar daño y remates"),
    ("poke", "enchanter"): (2.0, "sustain y dominio de intercambios cortos"),
    ("skirmisher", "engage"): (2.5, "iniciación y seguimiento rápido en peleas 2v2"),
    ("skirmisher", "enchanter"): (2.2, "protección y movilidad para kitear"),
    ("skirmisher", "warden"): (2.2, "peel y contra-iniciación para peleas en bot"),
}

# Duos icónicos de bot lane: (adc_slug, sup_slug) -> motivo concreto
ICONIC_BOT_DUOS: Dict[Tuple[str, str], str] = {
    (slugify_champion(a), slugify_champion(s)): reason
    for a, s, reason in (
        ("Xayah", "Rakan", "dúo icónico con sinergia directa de habilidades y all-in"),
        ("Lucian", "Nami", "combo de burst nivel 2-3 con la E de Nami"),
        ("Lucian", "Milio", "rango extra y pasiva de Lucian en cada intercambio"),
        ("Lucian", "Braum", "pasiva de Braum activada al instante con el doble ataque"),
        ("Kog'Maw", "Lulu", "dúo clásico de hiper-escalado con peel y velocidad de ataque"),
        ("Kog'Maw", "Milio", "rango extra, limpieza de CC y protección para escalar"),
        ("Twitch", "Lulu", "dúo de emboscada y teamfight imparable en mid/late"),
        ("Twitch", "Yuumi", "invisibilidad compartida y sustain para snowball"),
        ("Jinx", "Lulu", "protección y velocidad para encadenar resets de pasiva"),
        ("Jinx", "Milio", "rango extra y escudo anti-dive para peleas largas"),
        ("Jinx", "Thresh", "linterna de escape y cadena de CC con trampas"),
        ("Samira", "Nautilus", "CC garantizado para activar la pasiva y R al instante"),
        ("Samira", "Rell", "combo de levantamiento en área ideal para entrar con R"),
        ("Samira", "Leona", "all-in brutal desde nivel 2 con CC encadenado"),
        ("Samira", "Alistar", "levantamientos continuos para extender la pasiva de Samira"),
        ("Kai'Sa", "Nautilus", "CC múltiple que acumula plasma y habilita la R"),
        ("Kai'Sa", "Leona", "acumula cargas de plasma al instante en cada engage"),
        ("Kai'Sa", "Rell", "engage en área que habilita la entrada con R"),
        ("Draven", "Nautilus", "presión letal desde nivel 2 para cobrar la pasiva"),
        ("Draven", "Thresh", "hook + linterna para dominar línea y asegurar snowball"),
        ("Draven", "Pyke", "dúo ultra-agresivo de kill temprana y bola de nieve"),
        ("Caitlyn", "Lux", "cadena de jaula + trampa con poke opresivo bajo torre"),
        ("Caitlyn", "Morgana", "Q de Morgana + trampa garantizada y escudo anti-engage"),
        ("Caitlyn", "Karma", "empuje total de oleada y placas tempranas"),
        ("Kalista", "Thresh", "sinergia de R con linterna y control total del 2v2"),
        ("Kalista", "Renata Glasc", "all-in agresivo con red de seguridad de la W"),
        ("Ashe", "Seraphine", "la ralentización de Ashe convierte la E de Seraphine en root"),
        ("Ashe", "Braum", "ralentización + pasiva de Braum para ganar cualquier trade"),
        ("Miss Fortune", "Amumu", "combo devastador de definitivas en área"),
        ("Miss Fortune", "Leona", "CC en cadena para descargar la R completa"),
        ("Miss Fortune", "Rell", "agrupa enemigos directo dentro de la R de MF"),
        ("Ezreal", "Karma", "poke incesante y dominio de oleada seguro"),
        ("Nilah", "Taric", "inmunidad + doble curación en all-in imparable"),
        ("Nilah", "Soraka", "amplifica curaciones y sustain en línea cuerpo a cuerpo"),
        ("Nilah", "Sona", "escudos y curas potenciados por la pasiva de Nilah"),
        ("Zeri", "Yuumi", "velocidad y escudo constante para kitear teamfights"),
        ("Zeri", "Lulu", "peel y velocidad de ataque para potenciar la R"),
        ("Vayne", "Lulu", "peel, polimorfia y supervivencia para escalar seguro"),
        ("Aphelios", "Thresh", "linterna compensa su falta de movilidad y prepara kills"),
        ("Aphelios", "Lulu", "protección y buffos para el hiper-escalado"),
        ("Varus", "Karma", "poke de largo alcance y control de prioridad en bot"),
        ("Jhin", "Morgana", "CC largo encadenado con la W de Jhin"),
        ("Jhin", "Lux", "combo de root y remate a larga distancia"),
        ("Jhin", "Xerath", "presión de rango y remates combinados con definitivas"),
        ("Sivir", "Yuumi", "empuje seguro y velocidad extrema en peleas"),
    )
}


# ------------------------------------------------------------------ Sinergia de Equipo

KNOCKUP_ENABLERS = _slugs(
    "Malphite", "Wukong", "Alistar", "Rell", "Nautilus", "Rakan", "Diana", "Zac", "Gragas",
    "Janna", "Lee Sin", "Ornn", "Cho'Gath", "Vi", "Jarvan IV", "Rek'Sai", "Xin Zhao", "Braum",
    "Blitzcrank", "Pyke", "Yone", "Aatrox", "K'Sante", "Sion", "Poppy", "Nami", "Zyra", "Vel'Koz",
)
KNOCKUP_PAYOFFS = _slugs("Yasuo", "Samira", "Kai'Sa")

HARD_ENGAGE = _slugs(
    "Malphite", "Ornn", "Amumu", "Rell", "Leona", "Nautilus", "Alistar", "Rakan", "Sejuani",
    "Zac", "Jarvan IV", "Vi", "Wukong", "Maokai", "Sion", "Hecarim", "Nocturne", "Diana",
    "Kennen", "Neeko", "Skarner", "Gragas", "Lissandra",
)
AOE_FOLLOWUP = _slugs(
    "Orianna", "Miss Fortune", "Rumble", "Kennen", "Diana", "Seraphine", "Neeko", "Swain",
    "Brand", "Hwei", "Ziggs", "Katarina", "Vladimir", "Viktor", "Anivia", "Fiddlesticks",
    "Twitch", "Jinx", "Samira", "Zyra", "Karthus", "Vel'Koz",
)
HYPERCARRY_ALLIES = _slugs(
    "Jinx", "Kog'Maw", "Twitch", "Aphelios", "Vayne", "Zeri", "Smolder", "Kayle", "Kassadin",
    "Master Yi", "Azir", "Aurelion Sol", "Tristana", "Caitlyn",
)
PEEL_PROTECTORS = _slugs(
    "Lulu", "Janna", "Milio", "Braum", "Renata Glasc", "Taric", "Soraka", "Nami", "Thresh",
    "Shen", "Poppy", "Galio", "Ivern", "Tahm Kench", "Zilean", "Maokai", "Ornn", "Alistar",
)
DIVE_DELIVERY = _slugs(
    "Jarvan IV", "Vi", "Nocturne", "Diana", "Wukong", "Zac", "Hecarim", "Camille", "Rengar",
    "Malphite", "Lee Sin", "Xin Zhao", "Rakan", "Alistar", "Amumu", "Ambessa",
)
DELIVERY_BENEFICIARIES = _slugs("Orianna", "Shen", "Zilean", "Galio", "Yuumi")


# ------------------------------------------------------------------ Amenazas Rivales y Anti-Comp

HIGH_MOBILITY = _slugs(
    "Yasuo", "Yone", "Irelia", "Akali", "Zed", "Lee Sin", "Camille", "Riven", "Rengar",
    "Kha'Zix", "Kalista", "Ambessa", "Katarina", "LeBlanc", "Bel'Veth", "Vi", "Jax", "Talon",
    "Qiyana", "Sylas", "Lucian", "Vayne", "Zeri", "Kindred", "Nidalee", "Ekko", "Fizz",
    "Kayn", "Ahri", "Pyke", "Rakan", "K'Sante", "Gragas", "Samira", "Tristana", "Ezreal",
    "Naafiri", "Aurora",
)
ANTI_DASH = _slugs(
    "Poppy", "Taliyah", "Cassiopeia", "Vex", "Lissandra", "Maokai", "Singed", "Malzahar",
    "Galio", "Janna", "Alistar", "Thresh", "Gragas", "Nautilus", "Pantheon",
    "Renekton", "Annie", "Vi", "Twisted Fate",
)

DIVE_BURST = _slugs(
    "Zed", "Talon", "Rengar", "Kha'Zix", "Nocturne", "Vi", "Diana", "Fizz", "Akali",
    "Katarina", "Qiyana", "Naafiri", "Evelynn", "Ekko", "Kayn", "Hecarim", "Jarvan IV",
    "Camille", "Ambessa", "Wukong", "LeBlanc", "Yone", "Irelia", "Pyke", "Pantheon", "Briar",
)
ANTI_DIVE = _slugs(
    "Lulu", "Janna", "Braum", "Renata Glasc", "Taric", "Milio", "Lissandra", "Galio",
    "Poppy", "Alistar", "Shen", "Kindred", "Zilean", "Xayah", "Ezreal", "Kayle", "Malphite",
    "Maokai", "Gragas", "Tahm Kench", "Thresh", "Vex", "Vladimir", "Morgana",
)

TANK_BRUISER_THREATS = _slugs(
    "Malphite", "Ornn", "Sion", "Sejuani", "Maokai", "Cho'Gath", "Dr. Mundo", "Zac", "Rammus",
    "Amumu", "Tahm Kench", "K'Sante", "Nautilus", "Leona", "Skarner", "Braum", "Volibear",
    "Darius", "Mordekaiser", "Illaoi", "Urgot", "Sett", "Shen", "Poppy", "Alistar", "Rell",
    "Nasus", "Trundle", "Swain",
)
ANTI_TANK = _slugs(
    "Vayne", "Kog'Maw", "Varus", "Kai'Sa", "Gwen", "Fiora", "Trundle", "Brand", "Lillia",
    "Aurelion Sol", "Cassiopeia", "Vel'Koz", "Master Yi", "Bel'Veth", "Mordekaiser", "Darius",
    "Camille", "Smolder", "Kindred", "Kayn", "Vi", "Wukong", "Rumble", "Azir", "Udyr",
    "Zyra", "Malzahar", "Yone", "Illaoi", "Kled",
)

POKE_SIEGE = _slugs(
    "Xerath", "Lux", "Vel'Koz", "Ziggs", "Jayce", "Ezreal", "Caitlyn", "Varus", "Zoe",
    "Hwei", "Nidalee", "Karma", "Corki", "Jhin", "Mel", "Seraphine", "Ashe", "Brand", "Zyra",
)
ANTI_POKE = _slugs(
    "Nautilus", "Leona", "Rell", "Malphite", "Ornn", "Maokai", "Zac", "Amumu", "Nocturne",
    "Vi", "Jarvan IV", "Hecarim", "Soraka", "Nami", "Sona", "Milio", "Rakan", "Blitzcrank",
    "Alistar", "Yasuo", "Samira", "Sivir", "Camille", "Braum", "Yuumi",
)

HEAVY_HEALERS = _slugs(
    "Aatrox", "Vladimir", "Soraka", "Yuumi", "Warwick", "Sylas", "Dr. Mundo", "Briar",
    "Swain", "Illaoi", "Fiora", "Olaf", "Trundle", "Kayn", "Sona", "Nami", "Milio", "Zac",
    "Nilah", "Volibear",
)
ANTI_HEAL_LOCKDOWN = _slugs(
    "Kled", "Katarina", "Varus", "Brand", "Malzahar", "Lissandra", "Zyra", "Seraphine",
    "Singed", "Cassiopeia", "Viktor", "Anivia", "Morgana", "Leona", "Nautilus",
    "Aurelion Sol", "Hwei", "Swain", "Rumble",
)

ANTI_AD = _slugs(
    "Malphite", "Rammus", "Ornn", "K'Sante", "Taric", "Braum", "Leona", "Shen", "Skarner",
    "Sejuani", "Poppy", "Thresh", "Nasus", "Jax", "Nilah", "Alistar", "Amumu", "Maokai",
    "Volibear", "Mordekaiser", "Lissandra",
)
ANTI_AP = _slugs(
    "Galio", "Kassadin", "Dr. Mundo", "Ornn", "Maokai", "Sylas", "Morgana", "Braum", "Zac",
    "Camille", "Olaf", "Milio", "Soraka", "Sivir", "Nocturne", "Yasuo",
)


# ------------------------------------------------------------------ Evaluación táctica

def _is_viable_tactical_pick(entry: Dict[str, Any]) -> bool:
    """Descarta picks fuera de rol o que entren en un hard counter extremo (Δ <= -3.5)."""
    if entry.get("winrate") is None:
        return False
    delta = entry.get("lane_delta")
    if delta is not None and delta <= -3.5:
        return False
    return True


def _short_names(names: List[str], limit: int = 3) -> str:
    return ", ".join(names[:limit])


def detect_enemy_threats(enemies: List[str], dd: Any) -> Dict[str, List[str]]:
    """
    Detecta amenazas del equipo rival en conjunto (requiere >= 2 campeones para un patrón,
    o >= 3 para daño concentrado AD/AP). Devuelve {amenaza: [campeones rivales]}.
    """
    if len(enemies) < 2:
        return {}
    threats: Dict[str, List[str]] = {}
    dash = [e for e in enemies if slugify_champion(e) in HIGH_MOBILITY]
    if len(dash) >= 2:
        threats["dash"] = dash
    tanks = [e for e in enemies if slugify_champion(e) in TANK_BRUISER_THREATS or dd.is_frontline(e)]
    if len(tanks) >= 2:
        threats["tanks"] = tanks
    dive = [e for e in enemies if slugify_champion(e) in DIVE_BURST]
    if len(dive) >= 2:
        threats["dive"] = dive
    poke = [e for e in enemies if slugify_champion(e) in POKE_SIEGE]
    if len(poke) >= 2:
        threats["poke"] = poke
    heal = [e for e in enemies if slugify_champion(e) in HEAVY_HEALERS]
    if len(heal) >= 2:
        threats["heal"] = heal

    ad_enemies = [e for e in enemies if dd.damage_type(e) == "ad"]
    ap_carries = [e for e in enemies if dd.damage_type(e) == "ap" and not dd.is_enchanter(e)]
    if len(ad_enemies) >= 3 and not ap_carries:
        threats["heavy_ad"] = ad_enemies
    elif len(ap_carries) >= 3:
        threats["heavy_ap"] = ap_carries
    return threats


def _bot_partner(role: str, allies: List[Dict[str, Any]], dd: Any) -> Optional[str]:
    """Campeón del compañero de bot (fijado o en hover) cuando juegas ADC o Support."""
    if role not in ("bottom", "support"):
        return None
    partner_role = "support" if role == "bottom" else "bottom"
    for a in allies:
        if a.get("is_me"):
            continue
        if a.get("role") == partner_role:
            if a.get("champion"):
                return a["champion"]
            if a.get("hover_id"):
                return dd.champion_name(a["hover_id"])
    return None


def _score_synergy(entry: Dict[str, Any], role: str, partner: Optional[str],
                   ally_names: List[str], needs: Dict[str, bool], dd: Any) -> Tuple[float, str, List[str]]:
    """Devuelve (puntos_sinergia, motivo_principal, etiquetas) para un candidato."""
    champ = entry["champion"]
    slug = slugify_champion(champ)
    total = 0.0
    reasons: List[str] = []
    tags: List[str] = []

    # 1. Sinergia directa Bot 2v2 (ADC <-> Support)
    if partner and role in ("bottom", "support"):
        p_slug = slugify_champion(partner)
        pair = (slug, p_slug) if role == "bottom" else (p_slug, slug)
        if pair in ICONIC_BOT_DUOS:
            total += 4.2
            reasons.append(f"dúo 2v2 con {partner}: {ICONIC_BOT_DUOS[pair]}")
            tags.append(f"Dúo 2v2 con {partner}")
        else:
            adc_a = ADC_ARCHETYPE.get(pair[0])
            sup_a = SUPPORT_ARCHETYPE.get(pair[1])
            syn = BOT_ARCHETYPE_SYNERGY.get((adc_a, sup_a)) if (adc_a and sup_a) else None
            if syn:
                total += syn[0]
                reasons.append(f"sinergia 2v2 con {partner}: {syn[1]}")
                tags.append(f"Sinergia 2v2 con {partner}")

    # 2. Combos de equipo con aliados ya elegidos
    ally_slugs = {slugify_champion(a): a for a in ally_names}
    knockup_allies = [a for s, a in ally_slugs.items() if s in KNOCKUP_ENABLERS]
    payoff_allies = [a for s, a in ally_slugs.items() if s in KNOCKUP_PAYOFFS]
    engage_allies = [a for s, a in ally_slugs.items() if s in HARD_ENGAGE]
    aoe_allies = [a for s, a in ally_slugs.items() if s in AOE_FOLLOWUP]
    hyper_allies = [a for s, a in ally_slugs.items() if s in HYPERCARRY_ALLIES]
    delivery_allies = [a for s, a in ally_slugs.items() if s in DELIVERY_BENEFICIARIES]

    if slug in KNOCKUP_PAYOFFS and knockup_allies:
        total += min(3.2, 2.0 + 0.6 * len(knockup_allies))
        reasons.append(f"habilita combo con levantamientos de {_short_names(knockup_allies)}")
        tags.append("Combo knockup")
    elif slug in KNOCKUP_ENABLERS and payoff_allies:
        total += 2.6
        reasons.append(f"habilita la definitiva de {_short_names(payoff_allies)}")
        tags.append(f"Setup para {payoff_allies[0]}")

    if slug in PEEL_PROTECTORS and hyper_allies and not (partner and partner in hyper_allies and total >= 2.5):
        total += 2.2
        reasons.append(f"peel y protección para escalar con {_short_names(hyper_allies)}")
        tags.append("Peel hypercarry")

    if slug in AOE_FOLLOWUP and engage_allies:
        total += 2.1
        reasons.append(f"seguimiento en área tras la iniciación de {_short_names(engage_allies)}")
        tags.append("Combo teamfight")
    elif slug in HARD_ENGAGE and aoe_allies:
        total += 2.1
        reasons.append(f"iniciación para el daño en área de {_short_names(aoe_allies)}")
        tags.append("Iniciación")

    if slug in DIVE_DELIVERY and delivery_allies:
        total += 2.0
        reasons.append(f"transporte ideal de iniciación para {_short_names(delivery_allies)}")
        tags.append(f"Combo con {delivery_allies[0]}")

    # 3. Equilibrio de composición (si ya faltan piezas clave en el equipo)
    dmg = dd.damage_type(champ)
    if needs.get("ap") and dmg == "ap" and not dd.is_enchanter(champ):
        total += 1.6
        reasons.append("aporta el daño AP que le falta al equipo")
        tags.append("Cubre AP")
    if needs.get("ad") and dmg == "ad":
        total += 1.6
        reasons.append("aporta el daño AD que le falta al equipo")
        tags.append("Cubre AD")
    if needs.get("tank") and dd.is_frontline(champ):
        total += 1.6
        reasons.append("aporta la frontline que necesita el equipo")
        tags.append("Frontline")

    return total, " · ".join(reasons[:2]), tags[:3]


def _score_utility(entry: Dict[str, Any], threats: Dict[str, List[str]]) -> Tuple[float, str, List[str]]:
    """Devuelve (puntos_utilidad, motivo, etiquetas) midiendo cuántas amenazas rivales neutraliza el campeón."""
    slug = slugify_champion(entry["champion"])
    total = 0.0
    reasons: List[str] = []
    tags: List[str] = []

    checks = (
        ("dash", ANTI_DASH, 3.0, "anti-movilidad", "Anti-dash"),
        ("tanks", ANTI_TANK, 3.0, "anti-tanque (% vida / shred)", "Anti-tanque"),
        ("dive", ANTI_DIVE, 2.8, "anti-dive / peel", "Anti-dive"),
        ("poke", ANTI_POKE, 2.6, "castiga poke con engage/sustain", "Anti-poke"),
        ("heal", ANTI_HEAL_LOCKDOWN, 2.4, "corta curaciones y sostiene peleas", "Anti-curación"),
        ("heavy_ad", ANTI_AD, 3.2, "escala con armadura contra equipo AD", "Anti-AD"),
        ("heavy_ap", ANTI_AP, 3.0, "frena el daño mágico rival", "Anti-AP"),
    )
    for key, counters, weight, desc, tag in checks:
        matched = threats.get(key)
        if matched and slug in counters:
            # Más rivales con esa amenaza -> mayor impacto táctico
            total += weight + 0.35 * max(0, len(matched) - 2)
            reasons.append(f"{desc} contra {_short_names(matched)}")
            tags.append(tag)

    return total, " · ".join(reasons[:2]), tags[:3]


def _make_angle(kind: str, badge: str, entry: Dict[str, Any], reason: str, tags: List[str]) -> Dict[str, Any]:
    return {
        "kind": kind,
        "badge": badge,
        "champion": entry["champion"],
        "slug": entry["slug"],
        "winrate": entry.get("winrate"),
        "tier": entry.get("tier"),
        "score": entry.get("score"),
        "reason": reason,
        "tags": tags,
        "matchup": entry.get("matchup"),
    }


def build_pick_angles(role: str, lane_mode: str, lane_opponent: Optional[Dict[str, Any]],
                      allies: List[Dict[str, Any]], enemies: List[str], needs: Dict[str, bool],
                      lane_list: List[Dict[str, Any]], candidates: List[Dict[str, Any]],
                      dd: Any) -> List[Dict[str, Any]]:
    """
    Construye hasta 3 tarjetas tácticas separadas (sin alterar la puntuación estadística de ningún pick):
    - lane: mejor 1v1 contra tu rival de línea (o más seguro a ciegas)
    - synergy: mejor sinergia 2v2 en bot o combo/equilibrio con aliados
    - utility: mejor counter de utilidad / anti-comp contra las amenazas del equipo rival
    """
    angles: List[Dict[str, Any]] = []

    # 1. Mejor 1v1 en línea / Más seguro a ciegas
    if lane_mode == "counter" and lane_opponent and lane_list:
        opp = lane_opponent["champion"]
        viable_counters = [c for c in lane_list if c.get("winrate") is not None and c.get("matchup")]
        top_lane = viable_counters[0] if viable_counters else lane_list[0]
        m = top_lane.get("matchup") or {}
        wr = m.get("winrate")
        delta = m.get("delta")
        delta_txt = f" (Δ {delta:+.1f})" if delta is not None else ""
        reason = f"{wr}% vs {opp}{delta_txt} en {m.get('games', 0):,} partidas" if wr is not None else f"mejor respuesta 1v1 vs {opp}"
        tags = [f"vs {opp}"]
        if delta is not None:
            tags.append(f"Δ {delta:+.1f}")
        angles.append(_make_angle("lane", "⚔️ Mejor 1v1 en línea", top_lane, reason, tags))
    elif lane_mode == "blind" and lane_list:
        top_blind = lane_list[0]
        br = top_blind.get("blind_risk")
        reason = (f"bajo riesgo de counter (media 3 peores: {br:+.1f} pts)"
                  if br is not None else "opción estable al elegir sin ver al rival")
        angles.append(_make_angle("lane", "🛡️ Más seguro a ciegas", top_blind, reason, ["Blind pick"]))

    # Deduplicar candidatos jugables conservando el de mejor score base
    unique: Dict[str, Dict[str, Any]] = {}
    for c in candidates:
        name = c["champion"]
        if name not in unique or c.get("score", 0) > unique[name].get("score", 0):
            unique[name] = c
    pool = [c for c in unique.values() if _is_viable_tactical_pick(c)]

    # 2. Mejor Sinergia (2v2 Bot o Combo de Equipo)
    partner = _bot_partner(role, allies, dd)
    ally_names = [a["champion"] for a in allies if a.get("champion") and not a.get("is_me")]
    if partner and partner not in ally_names:
        ally_names.append(partner)

    if ally_names and pool:
        best_syn = None
        for entry in pool:
            syn_pts, reason, tags = _score_synergy(entry, role, partner, ally_names, needs, dd)
            if syn_pts < 1.8:
                continue
            # El desempate suave por score real evita elegir un pick de 46% WR sobre uno de 52% con la misma sinergia
            rank_val = syn_pts + 0.25 * max(-3.0, min(5.0, float(entry.get("score") or 0.0)))
            if best_syn is None or rank_val > best_syn[0]:
                best_syn = (rank_val, entry, reason, tags)
        if best_syn:
            _, entry, reason, tags = best_syn
            badge = "🤝 Sinergia 2v2" if (partner and role in ("bottom", "support") and partner in reason) else "🤝 Sinergia de equipo"
            angles.append(_make_angle("synergy", badge, entry, reason, tags))

    # 3. Mejor Anti-Comp / Utilidad contra el equipo rival completo
    threats = detect_enemy_threats(enemies, dd)
    if threats and pool:
        best_util = None
        for entry in pool:
            util_pts, reason, tags = _score_utility(entry, threats)
            if util_pts < 2.4:
                continue
            rank_val = util_pts + 0.25 * max(-3.0, min(5.0, float(entry.get("score") or 0.0)))
            if best_util is None or rank_val > best_util[0]:
                best_util = (rank_val, entry, reason, tags)
        if best_util:
            _, entry, reason, tags = best_util
            angles.append(_make_angle("utility", "🧩 Anti-Comp / Utilidad", entry, reason, tags))

    return angles
