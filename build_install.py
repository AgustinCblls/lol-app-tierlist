"""Aplicación independiente de runas y conjuntos de objetos."""
import logging
from companion import favorite_build

log = logging.getLogger(__name__)


def install_build(lcu, source, name, champion_id, lane, multi, aram, choice=None):
    runes = items = False
    try:
        champion_id = champion_id or lcu.get_champion_id(name)
        if not champion_id:
            raise ValueError("Campeón desconocido")
        build = source.get_aram_build(name) if aram else source.get_champion_build(name, lane=lane)
    except Exception:
        log.exception("No se pudo obtener la build de %s", name)
        return {"ok": False, "runes": False, "items": False, "message": f"No se pudo cargar la build de {name}."}
    build = favorite_build(build, name, "aram" if aram else lane, choice)
    try:
        page = build["most_popular"]["runes"]["lcu_payload"]
        runes = bool(lcu.apply_rune_page(page["name"], page["primaryStyleId"], page["subStyleId"], page["selectedPerkIds"]))
    except Exception:
        log.exception("Error al aplicar las runas de %s", name)
    try:
        if multi and not aram:
            builds = source.get_champion_multi_builds(name, requested_lane=lane)
            builds = {role: favorite_build(data, name, role, choice) for role, data in builds.items()}
            items = bool(builds and lcu.inject_multi_build_item_sets(name, champion_id, builds, active_role=lane or ""))
        else:
            items = bool(lcu.inject_item_set_for_champion(name, champion_id, build, role_name="aram" if aram else lane or ""))
    except Exception:
        log.exception("Error al guardar los objetos de %s", name)
    message = [name, "Runas aplicadas." if runes else "Runas sin aplicar. Revisá el cliente y el espacio para páginas.",
               "Objetos guardados en la tienda." if items else "No se guardaron los objetos en la tienda."]
    return {"ok": runes and items, "runes": runes, "items": items, "message": " · ".join(message)}
