"""Horóscopo semanal para el teletexto (páginas 656-668), como el de toda la vida.

Se redacta con IA una sola vez por semana (de lunes a domingo, hora de Madrid), en una
única llamada, y se guarda en la tabla kv. Es entretenimiento: no es una noticia."""
import json
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import config
import writer

log = logging.getLogger("horoscopo")
TZ = ZoneInfo("Europe/Madrid")
RETRY_S = 3600

SIGNS = [  # clave, nombre, fechas
    ("aries", "Aries", "21/3-19/4"), ("tauro", "Tauro", "20/4-20/5"), ("geminis", "Géminis", "21/5-20/6"),
    ("cancer", "Cáncer", "21/6-22/7"), ("leo", "Leo", "23/7-22/8"), ("virgo", "Virgo", "23/8-22/9"),
    ("libra", "Libra", "23/9-22/10"), ("escorpio", "Escorpio", "23/10-21/11"), ("sagitario", "Sagitario", "22/11-21/12"),
    ("capricornio", "Capricornio", "22/12-19/1"), ("acuario", "Acuario", "20/1-18/2"), ("piscis", "Piscis", "19/2-20/3"),
]

SYSTEM = ("Escribes el horóscopo semanal de un teletexto español, en tono amable, ligero y algo "
          "pícaro, como entretenimiento. Español de España. Sin predicciones de salud graves, "
          "dinero concreto ni consejos médicos o financieros.")

PROMPT = """Escribe el horóscopo de la semana del {desde} al {hasta} para los 12 signos.
Devuelve SOLO un objeto JSON cuyas claves sean: {claves}.
Cada valor es un objeto con:
- "general": 2 frases, 220 caracteres como máximo.
- "amor": 1 frase, 90 caracteres como máximo.
- "trabajo": 1 frase, 90 caracteres como máximo.
- "salud": 1 frase, 90 caracteres como máximo.
- "numero": un número de la suerte del 1 al 49.
- "color": un color en una palabra.
"""


def week_bounds(now):
    d = datetime.fromtimestamp(now, TZ).date()
    start = d - timedelta(days=d.weekday())
    return start, start + timedelta(days=6)


def _kv(conn, k):
    row = conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return row[0] if row else None


def current(conn):
    raw = _kv(conn, "horoscope")
    return json.loads(raw) if raw else None


def update(conn, now=None, caller=None):
    """Redacta el horóscopo si aún no está el de esta semana. Devuelve True si lo ha escrito."""
    now = now or time.time()
    if not config.HOROSCOPE_ENABLED or not (writer.ai_enabled() or caller):
        return False
    start, end = week_bounds(now)
    week = start.isoformat()
    cur = current(conn)
    if cur and cur.get("week") == week:
        return False
    last_try = float(_kv(conn, "horoscope_try") or 0)
    if now - last_try < RETRY_S:
        return False
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES ('horoscope_try', ?)", (str(now),))
    conn.commit()
    prompt = PROMPT.format(desde=start.strftime("%d/%m/%Y"), hasta=end.strftime("%d/%m/%Y"),
                           claves=", ".join(k for k, _, _ in SIGNS))
    try:
        raw = (caller or writer.call_claude)(prompt, SYSTEM, max_tokens=4000)
        obj = json.loads(raw[raw.find("{"):raw.rfind("}") + 1], strict=False)
        signs = []
        for key, name, dates in SIGNS:
            s = obj.get(key) or {}
            signs.append({"key": key, "name": name, "dates": dates,
                          **{f: str(s.get(f, "")).strip()[:300] for f in ("general", "amor", "trabajo", "salud", "color")},
                          "numero": str(s.get("numero", "")).strip()[:3]})
        if sum(1 for s in signs if s["general"]) < 10:
            raise ValueError("faltan signos en la respuesta")
    except Exception as e:
        log.warning("Horóscopo: %s", e)
        return False
    data = {"week": week, "from": start.strftime("%d/%m/%Y"), "to": end.strftime("%d/%m/%Y"), "signs": signs}
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES ('horoscope', ?)", (json.dumps(data, ensure_ascii=False),))
    conn.commit()
    log.info("Horóscopo de la semana del %s redactado", data["from"])
    return True
