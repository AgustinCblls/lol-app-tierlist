"""Preferencias, progreso y controles de la aplicación de escritorio."""
import logging
import math
import re
import threading
import webbrowser

import requests

from config import get_setting, set_setting, user_data_dir
from ddragon import DDRAGON_URL, get_ddragon
from progress import monthly_usage, progress, recent_report
from snapshots import SnapshotStore

VERSION = "2.2.1"
REPO = "AgustinCblls/lol-app-tierlist"
log = logging.getLogger(__name__)
_lock = threading.RLock()


def favorite_build(data, name, lane, choice=None):
    pref = choice if isinstance(choice, dict) else get_setting("favorites", {}).get(name, {})
    if not pref or pref.get("role") != (lane or "all"):
        return data
    popular = data["most_popular"]
    alt = data.get("highest_winrate") or popular
    chosen = alt if pref.get("items") else popular
    runes = alt if pref.get("runes") else popular
    return {**data, "most_popular": {**chosen, **{k: runes[k] for k in ("runes", "games", "winrate")}}}


def patch_delta(data):
    if not data.get("patch") or data.get("stale_at"):
        return data
    with _lock:
        store = SnapshotStore("patch_meta")
        saved = (store.load() or {}).get("data", {})
        old = saved.get("previous", {}) if saved.get("patch") == data["patch"] else saved
        rows = {f"{c['name']}|{c.get('lane')}": c.get("winrate") for c in data.get("champions", [])}
        previous = {"patch": old.get("patch"), "rates": old.get("rates", {})}
        snapshot = {"patch": data["patch"], "rates": rows, "previous": previous}
        if rows and snapshot != saved:
            store.save(snapshot)
        changes = {k: round(v - previous["rates"][k], 2) for k, v in rows.items()
                   if isinstance(v, (float, int)) and isinstance(previous["rates"].get(k), (float, int))}
        return {**data, "comparison": previous["patch"], "changes": changes}


def localized_catalog(locale, champion):
    dd = get_ddragon()
    ver = dd.version
    if not ver or locale not in ("es_MX", "en_US"):
        return {}
    folder = dd.champion_folder(champion) if champion else None
    def fetch(resource):
        key = f"{ver}_{locale}_{resource.replace('/', '_')}"
        store = SnapshotStore(key, directory=user_data_dir("translations"))
        with _lock:
            cache = store.load()
            if cache:
                return cache["data"]
            url = f"{DDRAGON_URL}/cdn/{ver}/data/{locale}/{resource}.json"
            response = requests.get(url, timeout=7)
            response.raise_for_status()
            if resource == "runesReforged":
                styles = response.json()
                values = {str(s["id"]): s["name"] for s in styles}
                values.update({str(r["id"]): r["name"] for s in styles for slot in s["slots"] for r in slot["runes"]})
                store.save(values)
                return values
            data = response.json()["data"]
            if resource == "item":
                values = {k: i["name"] for k, i in data.items()}
            elif resource == "summoner":
                values = {str(i["key"]): i["name"] for i in data.values()}
            else:
                values = {k: v["name"] for k, v in zip("QWER", data[folder]["spells"])}
            store.save(values)
            return values
    if folder:
        return fetch("champion/" + folder)
    catalog = {}
    for section, resource in (("items", "item"), ("spells", "summoner"), ("runes", "runesReforged")):
        try:
            catalog[section] = fetch(resource)
        except (requests.RequestException, ValueError, KeyError, TypeError, OSError):
            log.warning("No se pudo traducir %s", section)
    return catalog


class CompanionViews:
    def get_preferences(self):
        return {"favorites": get_setting("favorites", {}), "locale": get_setting("locale", "es_MX"),
                "version": VERSION}

    def save_favorite(self, name, role, items, runes, remove=False):
        if not isinstance(name, str) or not 1 <= len(name) <= 60 or role not in (
                "all", "top", "jungle", "middle", "bottom", "support", "aram"):
            return False
        with _lock:
            favorites = get_setting("favorites", {})
            if remove:
                favorites.pop(name, None)
            else:
                favorites[name] = {"role": role, "items": bool(items), "runes": bool(runes)}
            return set_setting("favorites", favorites)

    def set_locale(self, locale):
        return locale in ("es_MX", "en_US") and set_setting("locale", locale)

    def get_catalog(self, locale, champion=""):
        try:
            return localized_catalog(locale, champion)
        except (requests.RequestException, ValueError, KeyError, TypeError, OSError):
            return {}

    def get_progress(self, days=7):
        snapshot = self._profile_snapshot.load() or {}
        profile = snapshot.get("data", {})
        if days == 0:
            return recent_report(profile, snapshot.get("saved_at"))
        return progress(profile, days)

    def get_coaching(self, days=7):
        report = self.get_progress(days)
        if report["current"]["games"] < 3:
            return {"error": "Se necesitan al menos tres partidas en este período."}
        try:
            return self._game_plan.coach(report)
        except Exception:
            log.exception("Falló la consulta de entrenamiento")
            return {"error": "No se obtuvo un análisis. Revisá la clave y la cuota en Ajustes."}

    def get_usage(self):
        rates = get_setting("usage_rates", {})
        return {"rows": monthly_usage(rates), "rates": rates, "models": self._game_plan.model_choices()}

    def save_rates(self, model, rates):
        if not re.fullmatch(r"[a-zA-Z0-9_./:-]{1,120}", model) or len(rates) != 4:
            return False
        if not all(isinstance(n, (int, float)) and math.isfinite(n) and 0 <= n < 100000 for n in rates):
            return False
        with _lock:
            return set_setting("usage_rates", {**get_setting("usage_rates", {}), model: rates})

    def check_update(self):
        try:
            response = requests.get(f"https://api.github.com/repos/{REPO}/releases/latest", timeout=7)
            if response.status_code == 404:
                return {"message": "No se encontró una versión pública en GitHub."}
            response.raise_for_status()
            tag = str(response.json()["tag_name"]).lstrip("v")
            if not re.fullmatch(r"[0-9]+(?:[.][0-9]+){2}", tag):
                return {"message": "La versión publicada tiene un formato desconocido."}
            later = tuple(map(int, tag.split("."))) > tuple(map(int, VERSION.split(".")))
            return {"available": later, "message": f"Versión {tag} disponible." if later else "Ya tenés la última versión."}
        except (requests.RequestException, ValueError, KeyError):
            return {"message": "No se pudo consultar GitHub. Probá más tarde."}

    def open_releases(self):
        return webbrowser.open(f"https://github.com/{REPO}/releases/latest")

    def set_compact(self, enabled):
        def resize(form, winforms):
            normal = winforms.WinForms.FormWindowState.Normal
            if enabled and not getattr(self, "_original_geometry", None):
                state = form.WindowState
                form.WindowState = normal
                self._original_geometry = (form.Bounds, form.MinimumSize, state)
                scale = form._scale
                form.MinimumSize = winforms.Size(int(440 * scale), int(420 * scale))
                form.Size = winforms.Size(int(550 * scale), min(form.Height, int(690 * scale)))
            elif not enabled and getattr(self, "_original_geometry", None):
                bounds, minimum, state = self._original_geometry
                form.WindowState = normal
                form.MinimumSize = minimum
                form.Bounds = bounds
                form.WindowState = state
                self._original_geometry = None
        return self._on_ui_thread(resize)
