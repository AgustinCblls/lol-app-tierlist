"""Historial local por cuenta. No se almacenan los nombres de otros jugadores."""
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from statistics import mean
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from config import user_data_dir

FIELDS = ("game_id", "played_at", "champion_name", "lane", "win", "kills", "deaths", "assists",
          "kda_ratio", "cs_per_min", "kill_participation", "queue_name", "is_sr")


def database():
    db = sqlite3.connect(Path(user_data_dir()) / "progress.sqlite", timeout=5)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS games(account TEXT,id TEXT,at INTEGER,data TEXT,PRIMARY KEY(account,id));
        CREATE TABLE IF NOT EXISTS ranks(account TEXT,at INTEGER,data TEXT,PRIMARY KEY(account,at));
        CREATE TABLE IF NOT EXISTS usage(day TEXT,provider TEXT,model TEXT,calls INTEGER,
            input INTEGER,output INTEGER,reads INTEGER,writes INTEGER,PRIMARY KEY(day,provider,model));
        CREATE TABLE IF NOT EXISTS usage_tasks(day TEXT,provider TEXT,model TEXT,task TEXT,calls INTEGER,
            input INTEGER,output INTEGER,reads INTEGER,writes INTEGER,PRIMARY KEY(day,provider,model,task));
    """)
    return db


def account_key(profile):
    name = (profile.get("summoner") or {}).get("name", "")
    return profile.get("account_key") or sha256(name.encode()).hexdigest()


def record_profile(profile, now=None):
    account = account_key(profile)
    now = int(now or time.time())
    with closing(database()) as db, db:
        for match in profile.get("matches", []):
            if not match.get("game_id") or match.get("is_remake") or not match.get("played_at"):
                continue
            data = {k: match.get(k) for k in FIELDS}
            db.execute("INSERT OR REPLACE INTO games VALUES(?,?,?,?)",
                       (account, str(match["game_id"]), match["played_at"], json.dumps(data)))
        rank = (profile.get("ranked") or {}).get("soloq") or {}
        if rank.get("tier") not in ("UNRANKED", "", None):
            data = json.dumps({k: rank.get(k) for k in ("tier", "division", "lp")})
            last = db.execute("SELECT at,data FROM ranks WHERE account=? ORDER BY at DESC LIMIT 1", (account,)).fetchone()
            if not last or last[1] != data or now - last[0] >= 86400:
                db.execute("INSERT OR REPLACE INTO ranks VALUES(?,?,?)", (account, now, data))
        for table in ("games", "ranks"):
            db.execute(f"DELETE FROM {table} WHERE at < ?", (now - 366 * 86400,))


def summary(rows):
    def avg(key):
        values = [r[key] for r in rows if r.get(key) is not None]
        return round(mean(values), 2) if values else None
    return {"games": len(rows), "wr": round(100 * sum(bool(r.get("win")) for r in rows) / len(rows), 1) if rows else None,
            "kda": avg("kda_ratio"), "cs": avg("cs_per_min"), "kp": avg("kill_participation"), "deaths": avg("deaths")}


def groups(rows, key):
    buckets = defaultdict(list)
    for row in rows:
        buckets[key(row) or "Sin clasificar"].append(row)
    return sorted([dict(label=k, **summary(v)) for k, v in buckets.items()], key=lambda r: -r["games"])


def recent_report(profile, saved_at):
    # La versión clásica no guardaba la fecha de cada partida. Se conserva su orden original.
    rows = [{k: r.get(k) for k in FIELDS} for r in reversed(profile.get("matches", [])[:20])
            if not r.get("is_remake")]
    rank = (profile.get("ranked") or {}).get("soloq") or {}
    ranks = [dict(rank, at=saved_at)] if rank.get("tier") not in ("UNRANKED", "", None) else []
    return {"current": summary(rows), "previous": {}, "champions": groups(rows, lambda r: r["champion_name"]),
            "roles": groups(rows, lambda r: r["lane"] if r["is_sr"] is not False and r["lane"] else r["queue_name"]),
            "hours": groups([r for r in rows if r["played_at"]], hour_group),
            "games": rows, "ranks": ranks, "days": 0}


def hour_group(r):
    h = datetime.fromtimestamp(r["played_at"]).hour // 6 * 6
    return f"{h:02d}–{h+6:02d} h"


def report(rows, ranks, days, now):
    start = now - days * 86400
    current = [r for r in rows if start <= r["played_at"] <= now]
    previous = [r for r in rows if start - days * 86400 <= r["played_at"] < start]
    champs = groups(current, lambda r: r["champion_name"])
    roles = groups(current, lambda r: r.get("lane") if r.get("is_sr") else r.get("queue_name"))
    return {"current": summary(current), "previous": summary(previous), "champions": champs,
            "roles": roles, "hours": groups(current, hour_group), "games": current,
            "ranks": [r for r in ranks if r["at"] >= start], "days": days}


def progress(profile, days, now=None):
    now = int(now or time.time())
    days = 7 if days == 7 else 30
    params = (account_key(profile), now - days * 172800)
    with closing(database()) as db:
        rows = [json.loads(r[0]) for r in db.execute(
            "SELECT data FROM games WHERE account=? AND at>=? ORDER BY at", params)]
        ranks = [dict(at=at, **json.loads(raw)) for at, raw in db.execute(
            "SELECT at,data FROM ranks WHERE account=? AND at>=? ORDER BY at", params)]
    return report(rows, ranks, days, now)


def usage_event(provider, model, usage, task="other"):
    if usage is None:
        return
    def count(key):
        return int(getattr(usage, key, 0) or 0)
    if provider == "claude":
        values = (count("input_tokens"), count("output_tokens"), count("cache_read_input_tokens"),
                  count("cache_creation_input_tokens"))
    else:
        reads = count("cached_content_token_count")
        values = (max(0, count("prompt_token_count") - reads),
                  count("candidates_token_count") + count("thoughts_token_count"), reads, 0)
    with closing(database()) as db, db:
        db.execute("""INSERT INTO usage_tasks VALUES(?,?,?,?,1,?,?,?,?) ON CONFLICT(day,provider,model,task)
            DO UPDATE SET calls=calls+1,input=input+excluded.input,output=output+excluded.output,
            reads=reads+excluded.reads,writes=writes+excluded.writes""",
                   (datetime.now().date().isoformat(), provider, model, task, *values))


def monthly_usage(rates):
    # Las versiones anteriores solo registraban totales por modelo. No atribuirlos a un tipo de consulta.
    month = datetime.now().strftime("%Y-%m-") + "%"
    with closing(database()) as db:
        rows = db.execute("""
            SELECT provider,model,task,sum(calls),sum(input),sum(output),sum(reads),sum(writes)
            FROM (SELECT day,provider,model,'legacy' AS task,calls,input,output,reads,writes FROM usage WHERE day LIKE ?
                  UNION ALL SELECT day,provider,model,task,calls,input,output,reads,writes FROM usage_tasks WHERE day LIKE ?)
            GROUP BY provider,model,task ORDER BY provider,model,task""", (month, month)).fetchall()
    result = {}
    for provider, model, task, calls, *tokens in rows:
        rate = rates.get(model)
        price = lambda counts: sum(a*b for a,b in zip(counts, rate))/1e6 if rate else None
        entry = result.setdefault((provider, model), dict(provider=provider, model=model, calls=0,
                                                          tokens=[0]*4, tasks=[]))
        entry["calls"] += calls
        entry["tokens"] = [a+b for a,b in zip(entry["tokens"], tokens)]
        entry["cost"] = price(entry["tokens"])
        entry["tasks"].append(dict(task=task, calls=calls, tokens=tokens, cost=price(tokens)))
    return list(result.values())
