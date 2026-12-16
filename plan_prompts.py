"""Instrucciones y esquemas de salida del asistente."""
from copy import deepcopy
from roles import LANES

PLAN_KINDS = ["route", "lane", "rival", "win_condition", "teamfight", "objectives", "alert"]

# Vista nueva: resumen de 3 líneas, línea de tiempo por fases y curva de fuerza de los dos equipos.
# Sale de la misma consulta que el plan clásico (la interfaz permite volver a la vista clásica).
TIMELINE_PHASES = ["0-3", "3-14", "14-25", "25+"]
_POWER = {"type": "object", "properties": {k: {"type": "integer"} for k in ("early", "mid", "late")},
          "required": ["early", "mid", "late"], "additionalProperties": False}
_ITEM_WITH_REASON = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "reason": {"type": "string"}},
    "required": ["name", "reason"],
    "additionalProperties": False,
}
_SITUATIONAL_ITEM = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "reason": {"type": "string"}, "replaces": {"type": "string"}},
    "required": ["name", "reason", "replaces"],
    "additionalProperties": False,
}

# La vista clásica y el titular se componen localmente con las fases y el resumen.
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "timeline": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "phase": {"type": "string", "enum": TIMELINE_PHASES},
                    "edge": {"type": "string", "enum": ["ally", "enemy", "even"]},
                    "team": {"type": "string"},
                    "text": {"type": "string"},
                },
                "required": ["phase", "edge", "team", "text"],
                "additionalProperties": False,
            },
        },
        "power": {
            "type": "object",
            "properties": {"ally": _POWER, "enemy": _POWER},
            "required": ["ally", "enemy"],
            "additionalProperties": False,
        },
        "items": {
            "type": "object",
            "properties": {
                "starting": {"type": "array", "items": {"type": "string"}},
                # Orden de compra: la build completa (botas incluidas), en el orden en que se compran
                "build_order": {"type": "array", "items": _ITEM_WITH_REASON},
                # Alternativas según la partida, con el objeto de la build al que reemplazan
                "situational": {"type": "array", "items": _SITUATIONAL_ITEM},
                "skills": {"type": "object", "properties": {"order": {"type": "string"}, "reason": {"type": "string"}},
                           "required": ["order", "reason"], "additionalProperties": False},
            },
            "required": ["starting", "build_order", "situational", "skills"],
            "additionalProperties": False,
        },
        "priority": {
            "type": "object",
            "properties": {"ally": {"type": "string"}, "threat": {"type": "string"}},
            "required": ["ally", "threat"], "additionalProperties": False,
        },
        "summary": {
            "type": "object",
            "properties": {"do": {"type": "string"}, "avoid": {"type": "string"}, "goal": {"type": "string"}},
            "required": ["do", "avoid", "goal"],
            "additionalProperties": False,
        },
    },
    "required": ["timeline", "power", "items", "priority", "summary"],
    "additionalProperties": False,
}
# En ARAM y Arena solo se piden la lectura de equipo y la acción personal.
PLAN_NO_LANES_SCHEMA = deepcopy(PLAN_SCHEMA)
_STEP = PLAN_SCHEMA["properties"]["timeline"]["items"]
_LANE_FORECAST = {
    "type": "object",
    "properties": {"edge": {"type": "string", "enum": ["ally", "even", "enemy", "unknown"]},
                   "text": {"type": "string"}},
    "required": ["edge", "text"], "additionalProperties": False,
}
_STEP["properties"]["lanes"] = {"type": "object", "properties": {role: _LANE_FORECAST for role in LANES},
                                "required": list(LANES), "additionalProperties": False}
_STEP["required"].append("lanes")

LANE_INSTRUCTIONS = """
En CADA fase completa lanes para los cinco duelos de la tabla. edge por rol desde nuestro lado: ally si tiene ventaja, enemy si cede, even si parejo. Sin pareja identificada usa unknown y texto vacío. text: pronóstico concreto de hasta 10 palabras, con causa o condición, sin repetir ambos nombres. Distingue ADC (daño y recursos) y soporte (control, visión y rotaciones) en el 2v2. En mid y late compara impacto en el mapa o peleas, no supongas que siguen en línea. El porcentaje histórico no predice una fase."""

# Build completa: 6 huecos (unas botas y 5 objetos, o 6 objetos si el campeón no compra botas)
SYSTEM_PROMPT = """Eres coach de League of Legends. Analiza ambos equipos en español y orienta al jugador según su rol, mapa y parche.
Usa solo datos recibidos. Posiciones deducidas son hipótesis. Considera hechizos, rachas y experiencia. Solo cita habilidades y efectos documentados. No inventes estadísticas ni una primera línea si falta. Evita repetir consejos entre campos.

timeline: exactamente cuatro fases en orden. En cada una, team = qué equipo puede tomar la iniciativa, por qué y cómo aprovecharlo o responder (máximo 22 palabras). Conecta varias líneas y objetivos. text = acción personal distinta para TÚ (máximo 14 palabras). Proyecta escenarios probables, sin asegurar resultados. En la Grieta:
0-3: niveles 1 a 3, primera oleada o ruta inicial de jungla y primer gank. Sin definitivas de nivel 6.
3-14: intercambio contra el rival, primera rotación u objetivo. Si requiere R, indica desde nivel 6.
14-25: cómo agruparse y disputar objetivos. 25+: posición y objetivo prioritario en la pelea decisiva.
En otros mapas adapta las fases a sus reglas. power: fuerza relativa de ambos equipos de 1 a 5 en early, mid y late. Alinea edge con esa curva.

items: usa nombres ingleses exactos del catálogo sin marcas SOLO en name, starting y replaces. Motivos de hasta 12 palabras en español. Qué amenaza concreta resuelve y cuándo priorizarlo. Omite estadísticas y efectos no verificados.
- starting: repite nombres por unidad, máximo 500 de oro salvo que el modo indique otro presupuesto.
- build_order: seis huecos en orden de compra, incluye botas salvo incompatibilidad. Prioriza la base y el pool de tu rol. Cambia solo por amenazas concretas. Support en Grieta conserva una mejora de misión. Respeta clase, tipo de daño, exclusiones y una sola anticuración.
- Armadura contra AD y RM contra AP, nombra al rival relevante. Con 3 o más AD prioriza Plated Steelcaps, con 3 o más AP Mercury's Treads.
- situational: tres alternativas distintas, cada una con condición concreta y replaces exacto de build_order. Botas por botas, mejora de misión solo por otra mejora.
- skills.order: prioridad Q > E > W adaptada al campeón y a la base, con motivo breve.
priority: nombres exactos. ally = aliado a proteger o acompañar, threat = rival peligroso en peleas. Vacío si faltan datos.
Usa condición → acción concreta → motivo. Diferencia aliado y rival. En bot considera ambos dúos. Evita mandar al soporte a gankear top sin justificación.
summary: hasta 12 palabras por campo. do: táctica de línea o ruta. avoid: peligro principal y respuesta. goal: condición de victoria del equipo."""


PICKS_SYSTEM_PROMPT = """Eres un coach de draft de League of Legends. Estoy en la selección de campeones de una ranked \
y tengo pocos segundos para elegir. Con el draft actual y las listas de candidatos, recomiéndame qué pickear.

Responde en el orden de los campos: primero lo que necesita el draft y las dos listas, y al final tu recomendación \
("best"), que sale de comparar los candidatos.

- "summary": hasta 14 palabras sobre el draft para mí (qué necesita mi equipo o qué evitar).
- "meta": hasta 3 campeones de la lista "Mejores picks del meta", del mejor al peor.
- "pool": hasta 3 campeones de la lista "Mi pool", del mejor al peor.
- "best": tu recomendación final, UN solo campeón de cualquiera de las listas: el que elegirías tú en mi lugar. \
Pesa sobre todo el matchup contra mi rival de línea (o, si aún no eligió, que no me puedan counterear fácil), \
luego lo que necesita mi equipo y mi experiencia con el campeón. "reason": por qué, en una frase.
- Usa SOLO campeones de las listas, con el nombre exacto.
- Cada "reason" en español, máximo 12 palabras: contra qué rival gana, qué aporta a la composición \
o qué riesgo tiene. Usa los datos de las listas, no inventes porcentajes. "pick de nicho" significa que casi \
nadie lo juega en ese rol y su winrate es de especialistas.
- Los winrates de matchups ya combinan el parche actual con los anteriores: cita el combinado. Lo de cada parche \
es para ver si el matchup cambió; "↑ mejor en" o "↓ peor en" marca un cambio claro en el parche actual."""

_PICK_ITEM = {"type": "object", "properties": {"champion": {"type": "string"}, "reason": {"type": "string"}},
              "required": ["champion", "reason"], "additionalProperties": False}

# La recomendación final va al final: el modelo la escribe después de repasar las dos listas
PICKS_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "meta": {"type": "array", "items": _PICK_ITEM},
        "pool": {"type": "array", "items": _PICK_ITEM},
        "best": _PICK_ITEM,
    },
    "required": ["summary", "meta", "pool", "best"],
    "additionalProperties": False,
}
PICKS_PROMPT_LIST_SIZE = 8   # candidatos de cada lista que ve la IA


DRAFT_SYSTEM_PROMPT = """Eres un coach de draft de League of Legends. Los 10 campeones de una ranked ya están elegidos y la partida empieza en segundos. Con los matchups por línea (datos de Lolalytics), las composiciones y las definitivas de cada campeón, explícame en español, de forma breve y concreta, cómo es el draft para MI equipo.

Responde en el orden de los campos: primero el análisis (líneas, sinergias, curva de poder y amenaza), después la \
condición de victoria y el veredicto ("headline"), que salen de ese análisis, y al final las runas.

- "lanes": una acción de hasta 12 palabras por línea (nombre exacto). Omite porcentajes, muestras y etiquetas que ya muestra la interfaz.
- "synergies": la sinergia o combo más importante de cada equipo (engage, follow-up, protección...).
- "power_curve": quién es más fuerte al principio y quién escala mejor, y en qué momento conviene pelear.
- "danger": solo un ENEMIGO y cómo responder a su acción. Nunca nombres a un aliado como amenaza.
- "win_condition": cómo gana mi equipo (qué fase, qué tipo de pelea o de mapa).
- "headline": una frase con el veredicto (quién tiene mejor draft y por qué).
- Máximo 16 palabras por campo, sin repetir ideas, cifras ni el veredicto por línea. No inventes números. Las posiciones marcadas como deducidas no están \
confirmadas: no las des por seguras. No recomiendes dodgear: solo describe el draft.
- Si recibes la lista de definitivas, nombra solo esas: no le atribuyas a un campeón una definitiva que no es la suya.

Runas ("runes") para MI campeón contra este equipo rival:
- Parte de la página base de Lolalytics que te doy. Cámbiala solo si la composición rival lo justifica (por ejemplo, \
otra rama secundaria contra mucho control o mucho poke); si la base sirve, devuélvela igual.
- "primary_style" y "secondary_style": nombres de árbol exactos del catálogo, distintos entre sí.
- "keystone": una piedra angular (fila 0) del árbol principal. "primary": 3 runas del árbol principal, una de \
cada fila 1, 2 y 3. "secondary": 2 runas del árbol secundario, de dos filas distintas entre la 1 y la 3.
- Nombres EXACTOS del catálogo (en inglés). "reason": una frase en español con el porqué del cambio (o por qué \
la base ya sirve), nombrando a los rivales."""

# Primero el análisis línea por línea, después la condición de victoria y el veredicto, y al final las runas
DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "lanes": {"type": "array", "items": {"type": "object", "properties": {
            "lane": {"type": "string"}, "note": {"type": "string"}},
            "required": ["lane", "note"], "additionalProperties": False}},
        "synergies": {"type": "string"},
        "power_curve": {"type": "string"},
        "danger": {"type": "string"},
        "win_condition": {"type": "string"},
        "headline": {"type": "string"},
        "runes": {"type": "object", "properties": {
            "primary_style": {"type": "string"}, "keystone": {"type": "string"},
            "primary": {"type": "array", "items": {"type": "string"}},
            "secondary_style": {"type": "string"},
            "secondary": {"type": "array", "items": {"type": "string"}},
            "reason": {"type": "string"}},
            "required": ["primary_style", "keystone", "primary", "secondary_style", "secondary", "reason"],
            "additionalProperties": False},
    },
    "required": ["lanes", "synergies", "power_curve", "danger", "win_condition", "headline", "runes"],
    "additionalProperties": False,
}
