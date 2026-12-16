"""Reglas de objetos basadas en el catálogo del parche, sin consultas adicionales."""
import re
from match_advice import norm, wrong_team
from roles import normalize_lane

STATS = (
    ("armadura", {"Armor"}, r"(?:otorga|da|aporta|suma|brinda|con) (?:más )?armadura\b"),
    ("resistencia mágica", {"MagicResist", "SpellBlock"}, r"(?:otorga|da|aporta|suma|brinda|con) (?:más )?(?:resistencia mágica|RM)\b"),
    ("poder de habilidad", {"SpellDamage"}, r"\bpoder (?:de habilidad|mágico)\b"),
    ("velocidad de ataque", {"AttackSpeed"}, r"\b(?:da|otorga|aporta) velocidad de ataque\b"),
    ("vida", {"Health"}, r"\b(?:da|otorga|aporta) vida\b"),
    ("aceleración", {"AbilityHaste", "CooldownReduction"}, r"\b(?:da|otorga|aporta) aceleración\b"),
)
# Reglas condicionales para el objeto, no afirmaciones de que un rival ya tenga ventaja.
USES = {
    "mejaissoulstealer": "Consideralo solo si podés sumar cargas sin morir. Si te están cazando, priorizá sobrevivir.",
    "bootsofswiftness": "Elegilas si las ralentizaciones te impiden esquivar o reposicionarte.",
    "dreammaker": "Elegí esta mejora si podés aplicar escudos o curaciones a un aliado antes del intercambio.",
    "moonstonerenewer": "Priorizalo si podés encadenar escudos o curaciones en peleas con varios aliados cerca.",
    "celestialopposition": "Elegí esta mejora si te toca entrar primero y recibís todo el daño inicial.",
    "bloodsong": "Elegí esta mejora si podés conectar ataques básicos entre habilidades sin exponerte.",
    "zazzaksrealmspike": "Elegí esta mejora si podés desgastar a los rivales con habilidades a distancia.",
    "locketoftheironsolari": "Adelantalo si varios aliados reciben daño a la vez. Usá el escudo al entrar el daño.",
    "shurelyasbattlesong": "Priorizalo si al equipo le cuesta alcanzar al rival o salir de una pelea.",
    "mikaelsblessing": "Si una inmovilización limpiable decide las peleas, reservá la activa para ese aliado.",
    "redemption": "Si las peleas se alargan, anticipá la zona donde se agruparán tus aliados.",
    "zhonyashourglass": "Adelantalo si te eliminan en la entrada. Usá la estasis al recibir el combo.",
    "imperialmandate": "Si tu equipo puede seguir tu control, marcá al objetivo que puedan atacar juntos.",
    "solsticesleigh": "Elegí esta mejora para facilitar la retirada o persecución después de frenar a un rival.",
    "frozenheart": "Priorizalo si los ataques básicos rivales dominan las peleas cercanas.",
    "platedsteelcaps": "Adelantalas si los ataques básicos te obligan a abandonar la línea.",
    "mercurystreads": "Priorizalas ante daño mágico y control reducible con tenacidad.",
    "ionianbootsoflucidity": "Elegilas si necesitás otra rotación de habilidades y podés pasar sin botas defensivas.",
}


def starter_allowed(dd, iid, role, mode):
    tags = set(dd.item_tags(iid))
    support = dd.item_from_quest(iid) or norm(dd.item_name(iid)) == "worldatlas"
    jungle = "Jungle" in tags and "Consumable" not in tags and "Lane" not in tags
    if mode in ("ARAM", "CHERRY"):
        return not (support or jungle)
    lane = normalize_lane(role)
    return not lane or ((not support or lane == "support") and (not jungle or lane == "jungle"))


def starting_for_role(items, dd, me, mode):
    role = (me or {}).get("role")
    if not items or any(not starter_allowed(dd, i["id"], role, mode) for i in items):
        return None
    if mode in ("ARAM", "CHERRY"):
        return items
    lane = normalize_lane(role)
    atlas = dd.item_id_by_name("World Atlas", mode)
    if lane == "support" and atlas and sum(i["count"] for i in items if i["id"] == atlas) != 1:
        return None
    if lane == "jungle":
        pets = {i["id"] for i in dd.starter_items(mode) if not starter_allowed(dd, i["id"], "support", mode)}
        if pets and sum(i["count"] for i in items if i["id"] in pets) != 1:
            return None
    return items


def enrich_build(items, dd, enemies, allies=()):
    """Comprueba motivos, marca fuentes y explica alternativas con datos realmente disponibles."""
    if not items:
        return items
    rivals = [p["champion"] for p in enemies if p.get("champion")]
    physical = [p["champion"] for p in enemies if p.get("damage") == "ad" and p.get("champion")]
    magic = [p["champion"] for p in enemies if p.get("damage") == "ap" and p.get("champion")]
    for item in [*items["core"], *items["situational"], *([items["boots"]] if items["boots"] else [])]:
        iid = item["id"]
        tags = set(dd.item_tags(iid))
        reason = item.get("reason", "")
        stats = [label for label, keys, _ in STATS if tags & keys]
        if dd.item_antiheal(iid):
            stats.append("anticuración")
        if stats:
            item["stats"] = stats
        bad = any(tags and not tags & keys and re.search(pattern, reason, re.I) for _, keys, pattern in STATS)
        bad |= bool(re.search(r"\b(anticuraci[oó]n|heridas graves)\b", reason, re.I) and not dd.item_antiheal(iid))
        bad |= wrong_team(reason, allies, rivals)
        key = norm(item["name"])
        if key == "mikaelsblessing":
            bad |= bool(re.search(r"heridas|supresión|levantamiento", reason, re.I))
        if key == "mejaissoulstealer":
            bad |= bool(re.search(r"partidas largas|controla la visión", reason, re.I))
        if dd.item_from_quest(iid) or key == "shurelyasbattlesong":
            bad |= bool(re.search(r"\b(alcance|poder de|poder mágico|daño de ataque)\b", reason, re.I))
        if tags and "Mana" not in tags and "ManaRegen" in tags:
            reason = re.sub(r"\by maná\b(?! máximo)", "y regeneración de maná", reason, flags=re.I)
            if reason:
                item["reason"] = reason
        bad |= any(int(n) != len(names) for n, kind in re.findall(r"\b(\d+)\s+(?:rivales\s+)?(AD|AP)\b", reason)
                   for names in [physical if kind == "AD" else magic] if len(rivals) == 5)
        if bad and not item.get("from_base"):
            item.pop("reason", None)
            item["corrected"] = True
        tip = USES.get(key)
        if dd.item_antiheal(iid):
            tip = "Adelantalo si la curación rival decide los intercambios. Evitá duplicar anticuración."
        elif not tip and "Armor" in tags and "SpellBlock" not in tags:
            tip = "Adelantalo si el daño físico te deja fuera de la pelea antes de usar tu combo."
        elif not tip and "SpellBlock" in tags and "Armor" not in tags:
            tip = "Adelantalo si el daño mágico te fuerza a volver a base."
        elif not tip and "AttackSpeed" in tags:
            tip = "Rinde más si podés mantener distancia y atacar varias veces seguidas."
        elif not tip and "MagicPenetration" in tags:
            tip = "Revisá la resistencia mágica de los objetivos que realmente podés alcanzar."
        elif not tip and "ArmorPenetration" in tags:
            tip = "Revisá la armadura de los objetivos que realmente podés alcanzar."
        elif not tip and "ManaRegen" in tags:
            tip = "Priorizalo si te quedás sin maná antes de poder volver a base."
        if tip:
            item["timing"] = tip
            if (not item.get("from_base") and re.search(r"\b(WR|winrate|habitual|popular|pool)\b", reason, re.I)
                    and not any(c in reason for c in rivals)):
                item.pop("reason", None)
        targets = []
        if "Armor" in tags:
            targets.extend(physical[:2])
        if tags & {"MagicResist", "SpellBlock"}:
            targets.extend(magic[:2])
        if not targets:
            targets = [c for c in rivals if re.search(rf"(?<!\w){re.escape(c)}(?!\w)", item.get("reason", ""), re.I)]
        if targets:
            item["targets"] = targets
        if bad and not tip and stats:
            item["timing"] = "Evaluá sus atributos antes de cambiar el orden de compra."
    return items
