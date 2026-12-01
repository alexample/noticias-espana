"""Resultados de fútbol para el teletexto (páginas 250-253), al estilo de TVE.

Datos de la API pública de ESPN (sin clave): partidos de la jornada en curso con su marcador
y estado, y la clasificación. Sin IA. Se guarda en docs/data/deportes.json; el teletexto,
además, consulta el marcador cada 30 s mientras hay partidos en juego."""
import json
import logging
import os
import statistics
import time
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import config

log = logging.getLogger("deportes")
TZ = ZoneInfo("Europe/Madrid")
API = "https://site.api.espn.com/apis"
UA = {"User-Agent": "Mozilla/5.0 (DobleCheck teletexto)"}

# zonas de la clasificación (colores del teletexto de TVE): puestos de arriba y descenso
ZONES = {"esp.1": {"green": 4, "yellow": 6, "red": 3}, "esp.2": {"green": 2, "yellow": 6, "red": 4}}

LEAGUES = [  # clave ESPN, rótulo, página de resultados, partidos por jornada
    ("esp.1", "LIGA EA SPORTS", 250, 10),
    ("esp.2", "LIGA HYPERMOTION", 252, 11),
]

# nombres cortos como los del teletexto de TVE (máx. 12 caracteres)
SHORT = {
    "Atlético Madrid": "At.Madrid", "Atletico Madrid": "At.Madrid", "Real Madrid": "R.Madrid",
    "Real Sociedad": "R.Sociedad", "Athletic Club": "Athletic C.", "Athletic Bilbao": "Athletic C.",
    "Deportivo Alavés": "Alavés", "Alavés": "Alavés", "Rayo Vallecano": "R.Vallecano", "Real Betis": "Real Betis",
    "Celta Vigo": "Celta", "Celta de Vigo": "Celta", "Racing Santander": "Racing S.", "Real Valladolid": "Valladolid",
    "Deportivo La Coruña": "Deportivo", "Deportivo de La Coruña": "Deportivo", "RC Deportivo": "Deportivo",
    "Sporting Gijón": "Sporting", "Sporting de Gijón": "Sporting", "Real Oviedo": "R.Oviedo", "Real Zaragoza": "R.Zaragoza",
    "Las Palmas": "Las Palmas", "UD Las Palmas": "Las Palmas", "Cultural Leonesa": "C.Leonesa", "Real Sociedad B": "R.Sociedad B",
    "Racing Ferrol": "R.Ferrol", "Burgos CF": "Burgos", "CD Castellón": "Castellón", "Castellón": "Castellón",
    "CD Mirandés": "Mirandés", "SD Huesca": "Huesca", "SD Eibar": "Eibar", "UD Almería": "Almería", "Cádiz CF": "Cádiz",
    "Granada CF": "Granada", "Málaga CF": "Málaga", "Córdoba CF": "Córdoba", "Albacete Balompié": "Albacete",
    "Albacete": "Albacete", "CD Leganés": "Leganés", "Leganés": "Leganés", "Girona FC": "Girona", "Sevilla FC": "Sevilla",
    "Valencia CF": "Valencia", "Villarreal CF": "Villarreal", "Getafe CF": "Getafe", "RCD Mallorca": "Mallorca",
    "RCD Espanyol": "Espanyol", "Espanyol": "Espanyol", "CA Osasuna": "Osasuna", "Elche CF": "Elche", "Levante UD": "Levante",
    "FC Barcelona": "Barcelona", "Barcelona": "Barcelona", "FC Andorra": "Andorra", "Ceuta": "Ceuta", "AD Ceuta FC": "Ceuta",
}
DAYS = "LMXJVSD"


def short(name):
    name = (name or "").strip()
    return SHORT.get(name) or name[:12]


def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def season_label(now):
    d = datetime.fromtimestamp(now, TZ)
    y = d.year if d.month >= 7 else d.year - 1
    return f"{y}/{y + 1}"


def parse_event(ev):
    comp = (ev.get("competitions") or [{}])[0]
    teams = {c.get("homeAway"): c for c in comp.get("competitors", [])}
    home, away = teams.get("home", {}), teams.get("away", {})
    st = (ev.get("status") or comp.get("status") or {})
    typ = st.get("type", {})
    state = typ.get("state", "pre")           # pre / in / post
    when = datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).astimezone(TZ)
    m = {
        "id": str(ev.get("id")), "ts": when.timestamp(),
        "home": short(home.get("team", {}).get("displayName") or home.get("team", {}).get("name")),
        "away": short(away.get("team", {}).get("displayName") or away.get("team", {}).get("name")),
        "state": state, "day": f"{DAYS[when.weekday()]}-{when.day:02d}", "time": when.strftime("%H:%M"),
        "clock": (typ.get("shortDetail") or st.get("displayClock") or "") if state == "in" else "",
        "hs": None, "as": None,
    }
    if typ.get("name") in ("STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_SUSPENDED"):
        m["state"] = "off"
    if state in ("in", "post"):
        m["hs"], m["as"] = str(home.get("score", "")), str(away.get("score", ""))
    return m


def pick_round(matches, per_round, now):
    """Los partidos de la jornada en curso: alrededor del partido en juego (o del más
    cercano), sin repetir equipo."""
    if not matches:
        return []
    live = [m for m in matches if m["state"] == "in"]
    anchor = live[0] if live else min(matches, key=lambda m: abs(m["ts"] - now) + (0 if m["ts"] <= now + 86400 else 0))
    chosen, teams = [], set()
    for m in sorted(matches, key=lambda m: abs(m["ts"] - anchor["ts"])):
        if abs(m["ts"] - anchor["ts"]) > 5 * 86400 or m["home"] in teams or m["away"] in teams:
            continue
        chosen.append(m)
        teams.update((m["home"], m["away"]))
        if len(chosen) >= per_round:
            break
    return sorted(chosen, key=lambda m: (m["ts"], m["home"]))


def parse_table(data):
    rows = []
    groups = data.get("children") or [data]
    for g in groups:
        for e in (g.get("standings") or {}).get("entries", []):
            stats = {s.get("name"): s.get("value") for s in e.get("stats", [])}
            rows.append({
                "team": short(e.get("team", {}).get("displayName")),
                "pos": int(stats.get("rank") or 0), "pj": int(stats.get("gamesPlayed") or 0),
                "g": int(stats.get("wins") or 0), "e": int(stats.get("ties") or 0),
                "p": int(stats.get("losses") or 0), "pts": int(stats.get("points") or 0),
                "dg": int(stats.get("pointDifferential") or 0),
                "gf": int(stats.get("pointsFor") or 0), "gc": int(stats.get("pointsAgainst") or 0),
            })
    rows.sort(key=lambda r: (r["pos"] or 99, -r["pts"]))
    for i, r in enumerate(rows, 1):
        r["pos"] = r["pos"] or i
    return rows


def fetch_league(key, now, getter=_get):
    d = datetime.fromtimestamp(now, TZ).date()
    base = f"{API}/site/v2/sports/soccer/{key}/scoreboard"
    events, errors = [], 0          # ESPN no acepta rangos de fechas en fútbol: día a día
    for k in range(-4, 5):
        try:
            events += getter(f"{base}?dates={(d + timedelta(days=k)):%Y%m%d}").get("events", [])
        except Exception:
            errors += 1
    if errors == 9:
        events = getter(base).get("events", [])          # al menos lo de hoy
    seen, matches = set(), []
    for ev in events:
        if ev.get("id") not in seen:
            seen.add(ev.get("id"))
            matches.append(parse_event(ev))
    try:
        table = parse_table(getter(f"{API}/v2/sports/soccer/{key}/standings"))
    except Exception as e:
        log.warning("Clasificación %s: %s", key, e)
        table = []
    return matches, table


def jornada(table, rnd):
    if not table:
        return None
    gp = statistics.median(r["pj"] for r in table)
    done = sum(1 for m in rnd if m["state"] == "post")
    return int(gp if done * 2 >= len(rnd) else gp + 1) or None


def update(out_dir=None, now=None, getter=_get):
    """Descarga resultados y clasificación y escribe deportes.json. Devuelve nº de ligas."""
    if not config.SPORTS_ENABLED:
        return 0
    now = now or time.time()
    out_dir = out_dir or config.EXPORT_DIR
    leagues = []
    for key, title, page, per in LEAGUES:
        try:
            matches, table = fetch_league(key, now, getter)
        except Exception as e:
            log.warning("Resultados %s: %s", key, e)
            continue
        rnd = pick_round(matches, per, now)
        leagues.append({"key": key, "title": title, "page": page, "season": season_label(now),
                        "jornada": jornada(table, rnd), "date": datetime.fromtimestamp(now, TZ).strftime("%d-%m-%Y"),
                        "matches": rnd, "table": table, "zones": ZONES.get(key, {})})
    if not leagues:
        return 0
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "deportes.json"), "w", encoding="utf-8") as f:
        json.dump({"generated_at": now, "leagues": leagues}, f, ensure_ascii=False, separators=(",", ":"))
    log.info("Resultados: %s", ", ".join(f"{lg['title']} ({len(lg['matches'])} partidos)" for lg in leagues))
    return len(leagues)
