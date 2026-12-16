"""Comprobaciones y consejos locales. Las etiquetas del cliente tienen prioridad sobre las inferencias."""
import re
from roles import LANES, normalize_lane


def norm(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def recover_roster(scout, verdict, dd):
    """Completar huecos solo si se reconoce el draft final, equipo por equipo."""
    lanes = (verdict or {}).get("lanes") or []
    if len(lanes) != 5 or scout.get("game_mode") not in (None, "", "CLASSIC"):
        return scout
    if scout.get("game_id") and verdict.get("game_id") and str(scout["game_id"]) != str(verdict["game_id"]):
        return scout
    result = dict(scout)
    observed, recovered = 0, []
    for side, key in (("allies", "ally"), ("enemies", "enemy")):
        team = list(scout.get(side) or [])
        expected = {norm(l.get(key)): l for l in lanes}
        if len(expected) != 5 or "" in expected or len(team) > 5:
            return scout
        seen = set()
        complete = []
        for p in team:
            name = p.get("champion_name") or dd.champion_name(p.get("champion_id"))
            if not name and not p.get("champion_id") and not p.get("is_me"):
                continue
            code = norm(name)
            if code not in expected or code in seen:
                return scout
            if p.get("is_me") and not expected[code].get("is_me"):
                return scout
            seen.add(code)
            complete.append(p)
        observed += len(seen)
        for code, lane in expected.items():
            if code in seen:
                continue
            if side == "allies" and lane.get("is_me"):
                return scout
            name = lane[key]
            cid = getattr(dd, "champion_id", lambda _: None)(name)
            position = normalize_lane(lane.get("lane")) or ""
            if any(normalize_lane(p.get("assigned_position")) == position for p in complete):
                position = ""
            complete.append(dict(champion_name=name, champion_id=cid, assigned_position=position,
                                 position_inferred=True, from_draft=True, is_me=False,
                                 name="Del draft", badges=["Datos del draft"]))
            recovered.append(name)
        result[side] = complete
    if not recovered or observed < 8:
        return scout
    # El índice calculado para un equipo incompleto deja de ser comparable.
    return {**result, "recovered": recovered, "team_balance": None}


def wrong_team(text, allies, enemies):
    """Detectar atribuciones explícitas. No reinterpretar frases ambiguas ni campeones espejo."""
    for team, other, label, action in (
        (allies, enemies, r"rival|enemig[oa]", r"contra|esquiv[aá] a|castig[aá] a|atac[aá] a"),
        (enemies, allies, r"aliad[oa]|de tu equipo", r"proteg[eé] a|salv[aá] a|cur[aá] a|acompa[ñn][aá] a"),
    ):
        for name in set(team) - set(other) - {None, ""}:
            champ = r"(?<!\w)" + re.escape(name).replace("'", "['’]?") + r"(?!\w)"
            if re.search(rf"{champ}\s+(?:es\s+)?(?:{label})\b|(?:{label}|{action})\s+{champ}", text, re.I):
                return True
    return False


def safe_verdict(ai, lanes):
    if not ai:
        return ai
    allies = [l.get("ally") for l in lanes]
    enemies = [l.get("enemy") for l in lanes]
    result = dict(ai)
    for field in ("danger", "synergies", "power_curve", "win_condition", "headline"):
        if wrong_team(ai.get(field) or "", allies, enemies):
            result[field] = ""
            result["filtered"] = True
    if isinstance(ai.get("lanes"), dict):
        result["lanes"] = {k: v for k, v in ai["lanes"].items() if not wrong_team(v or "", allies, enemies)}
        if len(result["lanes"]) < len(ai["lanes"]):
            result["filtered"] = True
    if isinstance(ai.get("runes"), dict) and ai["runes"].get("reason") and wrong_team(ai["runes"]["reason"], allies, enemies):
        result["runes"] = {**ai["runes"], "reason": ""}
        result["filtered"] = True
    return result


def bot_partner(ctx):
    if ctx.get("game_mode") not in ("", "CLASSIC", None):
        return ""
    partner = {"support": "bottom", "bottom": "support"}.get(normalize_lane(ctx["me"].get("role")))
    return next((p["champion"] for p in ctx["allies"] if partner and normalize_lane(p.get("role")) == partner), "")


def skill_conflict(part, ctx):
    """Errores explícitos de objetivo o efecto en los campeones con ficha local."""
    name = norm(ctx["me"]["champion"])
    if re.search(r"Vel['’]?Koz.{0,24}\bR\b.{0,25}(?:global|cruzando el mapa)", part, re.I):
        return True
    if name == "janna":
        return bool(re.search(r"\b(enganch\w*|aturd\w*|inmoviliz\w*)\b.{0,32}\b(?:con|usando) (?:tu )?E\b"
                              r"|\bE\b.{0,20}\b(?:engancha|aturde|inmoviliza)\b", part, re.I)) or any(
            re.search(rf"\bR (?:sobre|en|a) {re.escape(p['champion'])}(?!\w)", part, re.I)
            for p in [*ctx["allies"], *ctx["enemies"]])
    if name == "zilean":
        if re.search(r"\bW\b.{0,16}\b(?:cura|escuda|revive|carga cooldowns)\b", part, re.I):
            return True
        return any(re.search(rf"\bR (?:sobre|en|a) {re.escape(p['champion'])}(?!\w)", part, re.I)
                   for p in ctx["enemies"])
    return False


def clean_advice(text, ctx, early=False, *, personal=True):
    allies = [p["champion"] for p in [ctx["me"], *ctx["allies"]]]
    enemies = [p["champion"] for p in ctx["enemies"]]
    rift = ctx.get("game_mode") in (None, "", "CLASSIC")
    partner = bot_partner(ctx)
    if personal and early and partner and re.search(r"\b(?:acompa[ñn]\w+|empez\w+|inici\w+|andá|ve|jug\w+)\b.{0,42}"
                                       r"\b(?:mid|top|línea media|carril central|línea superior)\b", text or "", re.I):
        return f"Empezá en bot con {partner}. Esperá que el rival gaste su control antes de avanzar."
    fragments = re.split(r"(?<=[.!?])\s+|,\s+(?=reservando|guardando|usando)", text or "", flags=re.I)
    valid = []
    for part in fragments:
        if wrong_team(part, allies, enemies) or (personal and skill_conflict(part, ctx)):
            continue
        if early and rift and re.search(r"\b(R|definitiva|ulti|nivel (?:[4-9]|seis))\b", part, re.I):
            continue
        if not rift and re.search(r"\b(bar[oó]n|drag[oó]n|heraldo|gank|jungla rival)\b", part, re.I):
            continue
        if ctx.get("no_frontline") and re.search(r"\b(?:detrás de|tras|con) (?:tu|la|nuestra) (?:frontline|primera línea)", part, re.I):
            continue
        valid.append(part)
    return " ".join(part if part.endswith((".", "?", "!")) else part + "." for part in valid) if len(valid) < len(fragments) else text


def lane_pairs(ctx, verdict=None):
    """Fijar los nombres localmente. Un intercambio de roles invalida la nota de ese duelo."""
    if ctx.get("game_mode") not in (None, "", "CLASSIC"):
        return {}
    teams = {"ally": [ctx["me"], *ctx["allies"]], "enemy": ctx["enemies"]}
    verdict = verdict or {}
    draft = {normalize_lane(row.get("lane")): row for row in verdict.get("lanes") or []}
    if ((verdict.get("game_id") and ctx.get("game_id") and str(verdict["game_id"]) != str(ctx["game_id"]))
            or any({norm(p["champion"]) for p in team} != {norm(row.get(side)) for row in draft.values()}
                   for side, team in teams.items())):
        draft = {}
    notes = (verdict.get("ai") or {}).get("lanes") or {}
    pairs = {}
    for lane in LANES:
        old = draft.get(lane) or {}
        pair = {"inferred": False}
        for side, team in teams.items():
            players = [p for p in team if normalize_lane(p.get("role")) == lane]
            if not players and old:
                players = [p for p in team if not normalize_lane(p.get("role"))
                           and norm(p["champion"]) == norm(old.get(side))]
            if len(players) != 1:
                break
            player = players[0]
            pair[side] = player["champion"]
            if player.get("role_inferred") or not normalize_lane(player.get("role")):
                pair["inferred"] = True
        if not pair.get("ally") or not pair.get("enemy"):
            continue
        if old and all(norm(pair[k]) == norm(old.get(k)) for k in teams):
            note = notes.get(old.get("lane_name")) if isinstance(notes, dict) else None
            if note:
                pair["note"] = clean_advice(note, ctx, personal=False)
            if old.get("label"):
                pair["label"] = old["label"]
        elif old:
            pair["changed"] = True
        pairs[lane] = pair
    return pairs


def with_matchups(plan, ctx, verdict=None):
    """Reutilizar solo pronósticos del mismo cruce, incluso si cambian los roles durante la carga."""
    if not plan.get("timeline") or ctx.get("game_mode") not in (None, "", "CLASSIC"):
        return plan
    pairs = lane_pairs(ctx, verdict)
    previous = plan.get("matchups") or {}
    valid = {role for role, pair in pairs.items() if role in previous and
             all(norm(pair[side]) == norm(previous[role].get(side)) for side in ("ally", "enemy"))}
    rows = []
    for step in plan["timeline"]:
        if "lanes" in step:
            step = {**step, "lanes": {role: row for role, row in step["lanes"].items() if role in valid}}
        rows.append(step)
    result = {**plan, "timeline": rows, "matchups": pairs}
    if previous and set(previous) - valid:
        result["roles_changed"] = True
    return result


def review_plan(plan, ctx):
    """Revisar tanto el plan nuevo como la copia de lectura del archivo, sin modificar la instantánea."""
    changed = False

    def check(text, early=False, fallback=""):
        nonlocal changed
        if not text:
            return text
        checked = clean_advice(text, ctx, early)
        changed |= checked != text
        return checked or fallback

    partner = bot_partner(ctx)
    start = (f"Empezá en bot con {partner}. " if partner else "") + "Usá las habilidades aprendidas y conservá una salida."
    regroup = "Esperá a tus aliados antes de iniciar y mantené una ruta de salida."
    fallback = {"do": f"Coordiná el intercambio con {partner}." if partner else regroup,
                "avoid": "Evitá quedarte aislado cuando pierdas de vista al rival.", "goal": regroup}
    result = dict(plan)
    if plan.get("summary"):
        result["summary"] = {k: check(v, fallback=fallback.get(k, "")) for k, v in plan["summary"].items()}
    if plan.get("headline"):
        result["headline"] = check(plan["headline"], fallback=(result.get("summary") or {}).get("goal", ""))
    for field in ("timeline", "plan"):
        if not plan.get(field):
            continue
        rows = []
        for row in plan[field]:
            early = row.get("phase") == "0-3" or row.get("title") in ("INICIO", "RUTA")
            text = check(row.get("text"), early, start if early else regroup)
            if text:
                reviewed = {**row, "text": text}
                if field == "timeline" and plan.get("power"):
                    period = {"0-3": "early", "3-14": "early", "14-25": "mid", "25+": "late"}.get(row.get("phase"))
                    own, rival = ((plan["power"].get(side) or {}).get(period) for side in ("ally", "enemy"))
                    if isinstance(own, (int, float)) and isinstance(rival, (int, float)):
                        reviewed["edge"] = "ally" if own > rival else "enemy" if own < rival else "even"
                if row.get("team"):
                    reviewed["team"] = clean_advice(row["team"], ctx, early, personal=False)
                    changed |= reviewed["team"] != row["team"]
                if "lanes" in row:
                    forecasts = {}
                    for lane, forecast in row["lanes"].items():
                        if lane not in plan.get("matchups", {}):
                            continue
                        note = clean_advice(forecast["text"], ctx, early, personal=False)
                        changed |= note != forecast["text"]
                        if note:
                            forecasts[lane] = {**forecast, "text": note}
                    reviewed["lanes"] = forecasts
                rows.append(reviewed)
        result[field] = rows
    if plan.get("items"):
        items = dict(plan["items"])
        def clean_entry(entry):
            if not entry or not entry.get("reason"):
                return entry
            return {**entry, "reason": check(entry["reason"])}
        for field in ("core", "situational"):
            items[field] = [clean_entry(i) for i in items.get(field) or []]
        for field in ("boots", "skills"):
            if items.get(field):
                items[field] = clean_entry(items[field])
        result["items"] = items
    if changed:
        result["filtered"] = True
    return result


# Las pistas de combo se habilitan solo si coinciden las habilidades con el parche cargado.
COMBOS = {
    "zilean": ("QWE", "Time Bomb", "Si el rival falla el control, ralentizalo con E y encadená Q → W → Q sobre el mismo objetivo."),
    "janna": ("QE", "Howling Gale", "Cuando salten sobre tu aliado, interrumpí la entrada con Q y cubrí el daño con E."),
    "caitlyn": ("WE", "Yordle Snap Trap", "Si tu aliado inmoviliza al rival, colocá W debajo de él y conservá E para salir."),
    "kogmaw": ("WE", "Bio-Arcane Barrage", "Si te persiguen, poné E en su camino y aprovechá el alcance de W sin avanzar."),
    "braum": ("WE", "Unbreakable", "Si centran a tu aliado, saltá hacia él con W y orientá E hacia los proyectiles."),
    "blitzcrank": ("QE", "Rocket Grab", "Si podés acercarte sin gastar Q, levantá con E y guardá el gancho para la retirada."),
    "galio": ("EW", "Justice Punch", "Si tenés entrada limpia, usá E y prepará W al llegar para prolongar el control."),
    "rell": ("QW", "Shattering Strike", "Si el objetivo recibe un escudo, rompelo con Q antes de entrar con W montada."),
    "teemo": ("QW", "Blinding Dart", "Cuando el rival empiece a pegar con básicos, usá Q y ganá distancia con W."),
    "jinx": ("EW", "Flame Chompers!", "Con el rival inmovilizado, cerrá la salida con E y apuntá W durante el control."),
    "maokai": ("WQ", "Twisted Advance", "Si podés llegar con W, colocate antes de usar Q para empujar hacia tus aliados."),
}
COUNTERS = {
    "milio": ("Ultra Mega Fire Kick", "Si falla Q, acercate por un lateral y salí antes de que su compañero responda."),
    "leesin": ("Sonic Wave / Resonating Strike", "Mantené un súbdito entre ambos y guardá una respuesta si conecta la Q."),
    "velkoz": ("Life Form Disintegration Ray", "Si empieza a canalizar su R, salí hacia un lado o interrumpilo si es seguro."),
    "zyra": ("Grasping Roots", "Si falla la E, avanzá por fuera de sus plantas y hacé un intercambio corto."),
    "pyke": ("Bone Skewer", "Si carga Q, interponé un súbdito. Avanzá cuando falle el gancho."),
    "xayah": ("Bladecaller", "Si deja plumas detrás tuyo, salí de su trayectoria antes de que use E."),
    "shaco": ("Deceive", "Si no aparece en el mapa, evitá revisar arbustos sin ayuda y reservá una salida."),
    "orianna": ("Command: Shockwave", "Si la bola llega a tu grupo, separate antes de su definitiva."),
    "blitzcrank": ("Rocket Grab", "Usá la oleada como cobertura. Si falla Q, aprovechá para presionar."),
    "lux": ("Light Binding", "Si falla Q, intercambiá antes de que recupere la inmovilización."),
    "morgana": ("Dark Binding", "Mantené un súbdito entre ambos y castigá cuando falle Q."),
    "viego": ("Heartbreaker", "Si un aliado queda con poca vida, cubrí su retirada para evitar una cadena de reinicios."),
}


def combo(ctx):
    me = ctx["me"]["champion"]
    spec = COMBOS.get(norm(me))
    spells = (ctx.get("kits", {}).get(me) or {}).get("spells") or []
    if (spec and set(spec[0]) <= {s.get("key") for s in spells}
            and any(s.get("key") in set(spec[0]) and s.get("name") == spec[1] for s in spells)):
        return spec[2]
    return ""


def priorities(ctx, choices=None):
    """La IA propone nombres. La app resuelve equipos, roles y acciones con datos del parche."""
    choices = choices or {}
    rows = []
    me = ctx["me"]
    support = normalize_lane(me.get("role")) == "support"
    allies, enemies = ctx["allies"], ctx["enemies"]
    role = normalize_lane(me.get("role"))
    def pick(team, key, lane=None):
        chosen = next((p for p in team if p["champion"] == choices.get(key)), None)
        return chosen or next((p for p in team if lane and normalize_lane(p.get("role")) == lane), None)

    partner = bot_partner(ctx)
    ally = pick(allies, "ally", "bottom" if support else "jungle")
    if not ally and partner:
        ally = next(p for p in allies if p["champion"] == partner)
    if ally:
        role_text = "A quién proteger" if support else "Con quién jugar"
        action = ("Si recibe el foco, reservá tu protección para su entrada o retirada." if support
                  else "Coordiná la entrada y esperá a que pueda acompañarte antes de comprometerte.")
        rows.append(dict(kind="ally", label=role_text, champion=ally["champion"], text=action))
    opponent = (ctx.get("matchup") or {}).get("enemy_champion")
    lane = pick(enemies, "lane", role)
    if not lane and opponent:
        lane = next((p for p in enemies if p["champion"] == opponent), None)
    jungle = pick(enemies, "jungle", "jungle")
    threats = [p for p in enemies if p not in (lane, jungle)]
    threat = pick(threats, "threat", "bottom" if support else "middle") or next(iter(threats), None)
    for p, kind, label, fallback in (
        (lane, "lane", "Rival de línea", "Si gasta su control, buscá un intercambio corto y volvé a tu oleada."),
        (jungle, "map", "Presión del mapa", "Si perdés su rastro, evitá empujar sin visión de los accesos."),
        (threat, "fight", "Pelea de equipo", "Esperá a que muestre su posición antes de entrar en su alcance.")):
        if not p or any(r["champion"] == p["champion"] for r in rows):
            continue
        name = p["champion"]
        counter = COUNTERS.get(norm(name))
        spells = (ctx.get("kits", {}).get(name) or {}).get("spells") or []
        verified = counter and any(s.get("name") == counter[0] for s in spells)
        action = counter[1] if verified else fallback
        if ctx.get("game_mode") in ("ARAM", "CHERRY"):
            label = "Amenaza"
            action = counter[1] if verified else "Cuando inicie, evitá quedar aislado del equipo."
        rows.append(dict(kind=kind, label=label, champion=name, text=action, inferred=bool(p.get("role_inferred"))))
    return rows


def personal_context(profile, scout):
    """Solo tendencias del rol actual de esta cuenta. Nunca enviar identidades ni partidas crudas."""
    if (not scout.get("account_key") or scout.get("account_key") != profile.get("account_key")
            or scout.get("game_mode") not in ("CLASSIC", "", None)):
        return ""
    me = next((p for p in scout.get("allies", []) if p.get("is_me")), {})
    role = normalize_lane(me.get("assigned_position"))
    if not role:
        return ""
    games = [m for m in profile.get("matches", []) if m.get("is_sr") and not m.get("is_remake")
             and normalize_lane(m.get("lane")) == role and m.get("deaths") is not None
             and (not scout.get("game_id") or str(m.get("game_id")) != str(scout["game_id"]))][:20]
    if len(games) < 3:
        return ""
    mean = lambda values: sum(values) / len(values)
    notes = [f'{len(games)} partidas en el rol', f'{mean([m["deaths"] for m in games]):.1f} muertes/partida']
    for field, unit in (("kill_participation", "% participación"), ("vision_per_min" if role == "support" else "cs_per_min",
                                                                "visión/min" if role == "support" else "CS/min")):
        values = [m[field] for m in games if isinstance(m.get(field), (float, int))]
        if len(values) >= 3:
            notes.append(f"{mean(values):.1f} {unit}")
    champ = [m for m in games if m.get("champion_name") == me.get("champion_name")]
    if len(champ) >= 3:
        notes.append(f'{sum(bool(m.get("win")) for m in champ)}/{len(champ)} victorias con este campeón')
    return " · ".join(notes)


def live_coaching(game, role, plan, mode):
    me = game["me"]
    level = me.get("level") or 0
    notes = []
    if mode not in ("CHERRY", "ARAM") and level == 5 and me.get("ultimate_rank") == 0:
        notes.append("Nivel 5 · Prepará la próxima pelea. Confirmá que aprendiste la R antes de contar con ella.")
    if me.get("ultimate_rank") and me.get("ultimate_cd", 0) > 5:
        notes.append(f'R en enfriamiento · Faltan {int(me["ultimate_cd"] + .99)} s. Evitá iniciar una pelea que dependa de ella.')
    if mode in ("ARAM", "CHERRY"):
        return notes[:2]
    support = normalize_lane(role) == "support"
    others = [p for p in game.get("allies", []) if p["champion"] and not p.get("dead")]
    if not others:
        return notes
    score = lambda p: p["kills"] - p["deaths"]
    leader = max(others, key=lambda p: (score(p), p["assists"]))
    initial = next((p["champion"] for p in (plan or {}).get("priorities", []) if p.get("kind") == "ally"), "")
    if score(leader) >= 3:
        name = leader["champion"]
        record = f'{leader["kills"]}/{leader["deaths"]}/{leader["assists"]}'
        tip = ("Reevaluá a quién proteger en la próxima pelea." if initial and initial != name else
               "Guardá protección para su próxima entrada.") if support else "Coordiná con ese aliado antes de disputar el objetivo."
        notes.append(f"{name} va {record} · {tip}")
    elif me["deaths"] >= me["kills"] + 3:
        notes.append("Volvé a agruparte antes de entrar en zonas sin visión. Evitá el próximo duelo aislado.")
    return notes[:2]


def compare_plan(scout, result):
    """Una comparación descriptiva requiere la misma partida, campeón y resultado válido."""
    plan = scout.get("game_plan") or {}
    me = next((p for p in scout.get("allies", []) if p.get("is_me")), {})
    if (not plan or not scout.get("game_id") or str(scout["game_id"]) != str(result.get("game_id"))
            or norm(me.get("champion_name")) != norm(result.get("champion_name")) or result.get("is_remake")
            or (scout.get("account_key") and result.get("account_key") != scout["account_key"])):
        return None
    goal = (plan.get("summary") or {}).get("goal") or plan.get("headline")
    if not goal:
        return None
    ally = next((p.get("champion") for p in plan.get("priorities", []) if p.get("kind") == "ally"), None)
    mates = result.get("teammates") or []
    target = next((p for p in mates if p["champion"] == ally), None)
    facts = [f'{"Victoria" if result["win"] else "Derrota"} · {result["kills"]}/{result["deaths"]}/{result["assists"]}']
    if result.get("kill_participation") is not None:
        facts.append(f'{result["kill_participation"]}% de participación en bajas')
    question = "Revisá en la repetición si tu posición antes del primer objetivo te permitió seguir el plan."
    if target:
        facts.append(f'{ally} terminó {target["kills"]}/{target["deaths"]}/{target["assists"]}')
        lead = max(mates, key=lambda p: p["kills"] - p["deaths"])
        if lead != target and lead["kills"] - lead["deaths"] >= target["kills"] - target["deaths"] + 3:
            facts.append(f'{lead["champion"]} terminó {lead["kills"]}/{lead["deaths"]}/{lead["assists"]}')
            question = f'¿En qué pelea convenía pasar de acompañar a {ally} a jugar con {lead["champion"]}?'
        else:
            question = f"¿Pudiste acompañar a {ally} en las peleas decisivas? Revisá el momento de tu entrada."
    return {"goal": goal, "facts": facts, "question": question}
