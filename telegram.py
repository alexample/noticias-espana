"""Publica en un canal de Telegram las noticias importantes y sus actualizaciones.

No usa IA propia: reutiliza el titular, la entradilla y la frase de "novedad"
que la IA ya escribe al redactar cada noticia.

  - Noticia nueva: cuando alcanza TELEGRAM_MIN_SOURCES medios y ya está redactada.
  - Actualización: no se publica un mensaje nuevo. Se edita el mensaje original con la
    versión más reciente y, debajo, la evolución (historial de actualizaciones).
  - Top fijado: un mensaje fijado en el canal con las noticias que más se han movido
    en las últimas horas; se edita en cada ciclo.
"""
import hashlib
import html
import json
import logging
import time
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import breaking
import config

log = logging.getLogger("telegram")


class RateLimited(Exception):
    pass


TZ = ZoneInfo("Europe/Madrid")


def _api(method, payload):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/{method}",
        data=json.dumps(payload).encode(), method="POST", headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read()[:300].decode(errors="replace")
        if e.code == 429:
            raise RateLimited(body) from None
        if "message is not modified" in body:
            return {"result": {}}
        raise RuntimeError(f"Telegram HTTP {e.code}: {body}") from None


def send(text, reply_to=None, preview_url=None, edit=None):
    """Envía un mensaje al canal (o edita `edit`, el message_id de uno ya enviado).
    Devuelve el message_id."""
    payload = {"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
    if preview_url:  # miniatura grande con el titular y la foto (página n/<id>.html)
        payload["link_preview_options"] = {"url": preview_url, "prefer_large_media": True}
    else:
        payload["link_preview_options"] = {"is_disabled": True}
    if edit:
        payload["message_id"] = edit
        _api("editMessageText", payload)
        return edit
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    return _api("sendMessage", payload)["result"]["message_id"]


def pin(message_id):
    _api("pinChatMessage", {"chat_id": config.TELEGRAM_CHAT_ID, "message_id": message_id,
                            "disable_notification": True})


def enabled():
    return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)


def _e(s):
    return html.escape(s or "", quote=False)


def page_url(cid):
    return f"{config.SITE_URL}n/{cid}.html"


def _link(cid):
    return f'<a href="{page_url(cid)}">Leer en DobleCheck →</a>'


def _media_line(sources):
    n = len(sources)
    names = ", ".join(sources[:4]) + (f" y {n - 4} más" if n > 4 else "")
    if n == 1:
        return f"Fuente: {_e(names)}"
    return f"✅ Confirmada por {n} medios: {_e(names)}"


def _header(label, n_sources):
    ticks = "✓✓" if n_sources >= 2 else "✓"
    return f"{_e(config.TELEGRAM_HEADER)} {ticks}  ·  <i>{label}</i>"


def format_new(story, sources, flags, is_breaking=False, updated=False):
    """Noticia ya redactada por la IA (confirmada por varios medios)."""
    label = "Última hora" if is_breaking else ("Actualizada" if updated else "Noticia confirmada")
    lines = [_header(label, len(sources)), "",
             f"{'🔴' if is_breaking else '🗞'} <b>{_e(story['headline'])}</b>", ""]
    if story["lead"]:
        lines += [_e(story["lead"]), ""]
    lines.append(_media_line(sources))
    if flags:
        lines.append("🌍 También en la prensa de " + " ".join(flags))
    lines += ["", _link(story["id"])]
    return "\n".join(lines)


def format_breaking(story, rep, sources, is_breaking=True):
    """Noticia todavía sin redactar (última hora, o la IA no está disponible): titular
    original citando al medio, sin IA."""
    title = breaking.strip_label(rep["title"])
    lines = [_header("Última hora" if is_breaking else "Noticia confirmada", len(sources)), "",
             f"{'🔴 ' if is_breaking else ''}<b>{_e(title)}</b>", "", f"Según {_e(rep['source'])}."]
    if len(sources) == 1:
        lines.append("☑️ Pendiente de confirmar por otros medios")
    else:
        lines.append(_media_line(sources))
    lines += ["", _link(story["id"])]
    return "\n".join(lines)


def _fp(text):
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def _hm(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


MAX_LEN = 4000   # Telegram admite 4096 caracteres por mensaje


def _names(xs, k=4):
    return ", ".join(xs[:k]) + (f" y {len(xs) - k} más" if len(xs) > k else "")


def timeline_lines(conn, cid, countries, stored=()):
    """Evolución completa de la noticia, la misma que en la web (sin IA salvo las notas),
    de lo más antiguo a lo más reciente."""
    import export
    arts = [dict(r) for r in conn.execute(
        "SELECT source, title, published_at FROM articles WHERE cluster_id=?", (cid,))]
    ups = [dict(r) for r in conn.execute(
        "SELECT at, headline, note, n_sources FROM story_updates WHERE cluster_id=?", (cid,))]
    foreign = [dict(r) for r in conn.execute(
        "SELECT country, fetched_at FROM intl_articles WHERE cluster_id=?", (cid,))]
    lines = []
    for ev in reversed(export.build_timeline(arts, ups, foreign, countries, max_events=0)):
        if ev["kind"] == "media":
            if ev["first"]:
                t = f"🟢 Primera información: {_e(ev['source'])}"
                rest = [x for x in ev["sources"] if x != ev["source"]]
                if rest:
                    t += f" · enseguida {_e(_names(rest))}"
            elif ev["sources"]:
                t = f"➕ Se suma{'n' if len(ev['sources']) > 1 else ''} {_e(_names(ev['sources']))}"
            else:
                t = f"📰 Nueva información de {_e(_names(ev['follow']))}"
            if not ev["first"] and ev.get("title"):     # qué aporta: el titular de la pieza nueva
                title = breaking.strip_label(ev["title"])
                t += f"\n      <i>«{_e(title if len(title) <= 110 else title[:107].rsplit(' ', 1)[0] + '…')}»</i>"
        elif ev["kind"] == "ai":
            n = ev.get("n_sources")
            if ev["first"]:
                t = f"✍️ Noticia redactada{f' con {n} medios' if n else ''}"
            else:
                t = f"🔄 {_e(ev['note'])}{f' ({n} medios)' if n else ''}"
        else:
            t = f"{ev.get('flag') or '🌍'} Eco en la prensa de {_e(ev['name'])}"
        lines.append((ev["at"], f"<code>{_hm(ev['at'])}</code> {t}"))
    for at, text in stored:   # hitos del canal: cómo se publicó y cuándo quedó confirmada
        if text.startswith("Última hora"):
            lines.append((at, f"<code>{_hm(at)}</code> 🔴 Publicada como última hora"))
        elif text.startswith("Confirmada"):
            lines.append((at, f"<code>{_hm(at)}</code> ✅ {_e(text)}"))
    lines.sort(key=lambda x: x[0])
    return [ln for _, ln in lines]


def format_timeline(lines, omitted=0):
    if len(lines) < 2:
        return ""
    out = ["", "🕒 <b>Evolución</b>", lines[0]]
    if omitted:
        out.append(f"<i>… {omitted} momentos más en la web</i>")
    return "\n".join(out + lines[1:])


def render(conn, c, countries, events=None):
    """Texto completo del mensaje de una noticia: versión actual + evolución completa."""
    srcs = _sources(conn, c["id"])
    is_breaking = c["breaking_at"] is not None
    tl = timeline_lines(conn, c["id"], countries, events or ())
    updated = any("🔄" in ln for ln in tl)
    if c["headline"]:
        text = format_new(c, srcs, _flags(conn, c["id"], countries), is_breaking, updated=updated)
    else:
        rep = conn.execute("SELECT title, source FROM articles WHERE id=?", (c["rep_article_id"],)).fetchone()
        if not rep:
            return None
        text = format_breaking(c, rep, srcs, is_breaking)
    link = "\n\n" + _link(c["id"])
    base = text[:-len(link)] if text.endswith(link) else text
    omitted = 0
    while True:   # si no cabe, se quitan los momentos más antiguos tras el origen
        full = base + ("\n" + format_timeline(tl, omitted) if len(tl) > 1 else "") + link
        if len(full) <= MAX_LEN or len(tl) <= 3:
            return full
        tl.pop(1)
        omitted += 1


def _sources(conn, cid):
    return [r[0] for r in conn.execute(
        "SELECT source FROM articles WHERE cluster_id=? GROUP BY source ORDER BY MIN(published_at)", (cid,))]


def _flags(conn, cid, countries):
    codes = [r[0] for r in conn.execute("SELECT DISTINCT country FROM intl_articles WHERE cluster_id=?", (cid,))]
    return [countries.get(c, {}).get("flag", c.upper()) for c in codes]


def mark_existing(conn, now, keep=0):
    """Marca como vistas, sin publicarlas, las noticias que ya cumplen el criterio,
    salvo las `keep` más relevantes.

    Se usa al activar el canal (keep=3: arranca con las 3 noticias principales) y
    cuando la base de datos es nueva por haberse perdido la caché (keep=0), para no
    inundar el canal con todo lo acumulado."""
    conn.execute(
        """INSERT OR IGNORE INTO telegram_posts(cluster_id, message_id, posted_at, last_update_at)
           SELECT id, NULL, ?, ? FROM clusters WHERE status='active' AND (n_sources >= ? OR breaking_at IS NOT NULL)
             AND id NOT IN (SELECT id FROM clusters WHERE status='active' AND n_sources >= ?
                            AND headline IS NOT NULL ORDER BY relevance DESC LIMIT ?)""",
        (now, now, config.TELEGRAM_MIN_SOURCES, config.TELEGRAM_MIN_SOURCES, keep))
    conn.commit()


def _events(row):
    try:
        return json.loads(row["tl"]) if row["tl"] else []
    except ValueError:
        return []


def process(conn, now, sender=None, countries=None, written_before=None, pinner=None):
    """Publica noticias nuevas, edita las ya publicadas con su evolución y mantiene el top
    fijado. Devuelve (nuevas, ediciones)."""
    if not enabled() and sender is None:
        return 0, 0
    sender = sender or send
    if countries is None:
        try:
            import intl
            countries = intl.load_countries()
        except Exception:
            countries = {}
    new = updates = 0
    try:
        # 1) noticias que acaban de cruzar el umbral, o de última hora (aunque tengan un solo medio)
        # si la IA no puede redactar (sin saldo) se publica igual con el titular de un medio
        # en cuanto la noticia lleva 20 min en la web; si la IA va bien pero tarda, a las 2 h
        down = conn.execute("SELECT v FROM kv WHERE k='ai_down_at'").fetchone()
        ai_down = bool(down and float(down[0] or 0) > now - 3 * 3600)
        wait = 20 * 60 if ai_down else 2 * 3600
        rows = conn.execute(
            """SELECT c.* FROM clusters c LEFT JOIN telegram_posts t ON t.cluster_id = c.id
               WHERE t.cluster_id IS NULL AND c.status='active' AND c.last_published >= ?
                 AND ((c.n_sources >= ? AND c.headline IS NOT NULL
                       AND (? IS NULL OR c.ai_written_at < ?))       -- su página ya está en la web
                      OR (c.breaking_at IS NOT NULL AND c.breaking_at >= ?
                          AND (? IS NULL OR c.breaking_at < ?))
                      OR (c.n_sources >= ? AND c.headline IS NULL AND c.created_at < ?))
               ORDER BY (c.breaking_at IS NOT NULL) DESC, c.relevance DESC LIMIT ?""",
            (now - 6 * 3600, config.TELEGRAM_MIN_SOURCES, written_before, written_before,
             now - breaking.BREAKING_TTL_S, written_before, written_before,
             config.TELEGRAM_MIN_SOURCES, now - wait,
             config.TELEGRAM_MAX_NEW_PER_CYCLE)).fetchall()
        for c in rows:
            n = c["n_sources"]
            first = (f"Publicada · confirmada por {n} medios" if n >= 2 and not c["breaking_at"]
                     else f"Última hora · {'1 medio' if n == 1 else f'{n} medios'}")
            events = [[now, first]]
            text = render(conn, c, countries, events)
            if not text:
                continue
            msg_id = sender(text, preview_url=page_url(c["id"]))
            # last_update_at = ai_written_at: las novedades anteriores ya están en el mensaje
            conn.execute(
                """INSERT INTO telegram_posts(cluster_id, message_id, posted_at, last_update_at, posted_ai, tl,
                                              text_hash, edited_at) VALUES (?,?,?,?,?,?,?,?)""",
                (c["id"], msg_id, now, c["ai_written_at"] or now, 1 if (c["headline"] or (n >= 2 and not c["breaking_at"])) else 0,
                 json.dumps(events, ensure_ascii=False), _fp(text), now))
            conn.commit()
            new += 1
            log.info("Telegram: publicada noticia %s%s", c["id"], " (última hora)" if c["breaking_at"] else "")
            time.sleep(1)

        # 2) noticias ya publicadas: se edita el mensaje con la versión actual y su evolución
        rows = conn.execute(
            """SELECT c.*, t.message_id, t.posted_at, t.last_update_at, t.posted_ai, t.tl, t.text_hash, t.edited_at
               FROM telegram_posts t JOIN clusters c ON c.id = t.cluster_id
               WHERE t.message_id IS NOT NULL AND c.status='active' AND c.last_published >= ?
               ORDER BY c.relevance DESC""", (now - 48 * 3600,)).fetchall()
        for r in rows:
            if updates >= config.TELEGRAM_MAX_UPDATES_PER_CYCLE:
                break
            events, cursor, changed = _events(r), r["last_update_at"], False
            if not events:
                events = [[r["posted_at"], "Publicada"]]
            confirmed = not r["posted_ai"] and r["headline"] and r["n_sources"] >= 2
            if confirmed:
                events.append([now, f"Confirmada por {r['n_sources']} medios"])
                changed = True
            for u in conn.execute(
                    """SELECT note, at, n_sources FROM story_updates WHERE cluster_id=? AND at > ?
                         AND note IS NOT NULL AND note != '' ORDER BY at""", (r["id"], cursor)):
                events.append([u["at"], u["note"] + (f" ({u['n_sources']} medios)" if u["n_sources"] else "")])
                cursor, changed = max(cursor, u["at"]), True
            text = render(conn, r, countries, events)
            if not text or _fp(text) == r["text_hash"]:
                continue
            # sin novedades en la evolución solo cambia el recuento de medios: se espera un poco
            if not changed and now - (r["edited_at"] or 0) < config.TELEGRAM_UPDATE_EVERY_MIN * 60:
                continue
            try:
                sender(text, preview_url=page_url(r["id"]), edit=r["message_id"])
            except RuntimeError as e:
                log.warning("Telegram: no se pudo editar la noticia %s: %s", r["id"], e)
                if "not found" in str(e) or "MESSAGE_ID_INVALID" in str(e):
                    conn.execute("UPDATE telegram_posts SET message_id=NULL WHERE cluster_id=?", (r["id"],))
                    conn.commit()
                continue
            conn.execute(
                """UPDATE telegram_posts SET tl=?, text_hash=?, edited_at=?, last_update_at=?, posted_ai=?
                   WHERE cluster_id=?""",
                (json.dumps(events, ensure_ascii=False), _fp(text), now, cursor,
                 1 if (r["posted_ai"] or confirmed) else 0, r["id"]))
            conn.commit()
            updates += 1
            log.info("Telegram: editada noticia %s (%d en su evolución)", r["id"], len(events))
            time.sleep(1)

        # 3) top fijado
        if config.TELEGRAM_TOP_ENABLED:
            update_top(conn, now, sender, pinner or (pin if sender is send else None))
    except RateLimited as e:
        log.warning("Telegram pide esperar; se sigue en el próximo ciclo: %s", e)
    return new, updates


def _msg_link(cid, message_id):
    chat = str(config.TELEGRAM_CHAT_ID)
    if chat.startswith("@") and message_id:
        return f"https://t.me/{chat[1:]}/{message_id}"
    return page_url(cid)


def format_top(items, now, breaking_items=()):
    h = config.TELEGRAM_TOP_HOURS
    lines = [f"📌 <b>{_e(config.TELEGRAM_HEADER)} · Lo más actualizado</b>",
             f"🕒 Actualizado a las <b>{_hm(now)}</b> · últimas {h} h", ""]
    if breaking_items:
        lines.append("🔴 <b>ÚLTIMA HORA</b>")
        for it in breaking_items:
            ticks = "✓✓" if it["n_sources"] >= 2 else "✓"
            lines.append(f"<code>{_hm(it['at'])}</code> {ticks} <a href=\"{_msg_link(it['id'], it['message_id'])}\">"
                         f"{_e(it['headline'])}</a>")
        lines.append("")
    lines.append("🔥 <b>MÁS ACTUALIZADAS</b>")
    if not items:
        lines.append("Sin movimiento en las últimas horas.")
    for i, it in enumerate(items, 1):
        ticks = "✓✓" if it["n_sources"] >= 2 else "✓"
        lines.append(f"{i}. <code>{_hm(it['last'])}</code> {ticks} "
                     f"<a href=\"{_msg_link(it['id'], it['message_id'])}\">{_e(it['headline'])}</a>")
        bits = [f"🕒 actualizada a las {_hm(it['last'])}"]
        if it["updates"]:
            bits.append(f"🔄 {it['updates']} {'actualización' if it['updates'] == 1 else 'actualizaciones'}")
        bits.append(f"{it['n_sources']} medios")
        if it["recent"]:
            bits.append(f"+{it['recent']} artículos")
        lines.append("    " + " · ".join(bits))
    lines += ["", f'<a href="{config.SITE_URL}">Todas las noticias en DobleCheck →</a>']
    return "\n".join(lines)


def breaking_items(conn, now, limit=5):
    out = []
    for r in conn.execute(
            """SELECT c.id, c.headline, c.n_sources, c.breaking_at, c.rep_article_id, t.message_id
               FROM telegram_posts t JOIN clusters c ON c.id = t.cluster_id
               WHERE t.message_id IS NOT NULL AND c.status='active' AND c.breaking_at >= ?
               ORDER BY c.breaking_at DESC LIMIT ?""", (now - breaking.BREAKING_TTL_S, limit)):
        headline = r["headline"] or (conn.execute("SELECT title FROM articles WHERE id=?", (r["rep_article_id"],))
                                     .fetchone() or [""])[0]
        if headline:
            out.append({"id": r["id"], "headline": breaking.strip_label(headline), "n_sources": r["n_sources"],
                        "message_id": r["message_id"], "at": r["breaking_at"]})
    return out


def top_items(conn, now):
    since = now - config.TELEGRAM_TOP_HOURS * 3600
    items = []
    for r in conn.execute(
            """SELECT c.id, c.headline, c.n_sources, c.rep_article_id, c.last_published, t.message_id, t.tl,
                      (SELECT COUNT(*) FROM articles a WHERE a.cluster_id=c.id AND a.published_at >= ?) AS recent
               FROM telegram_posts t JOIN clusters c ON c.id = t.cluster_id
               WHERE t.message_id IS NOT NULL AND c.status='active' AND c.last_published >= ?""", (since, since)):
        evs = _events(r)[1:]
        ups = sum(1 for at, _ in evs if at >= since)
        last = max([r["last_published"] or 0] + [at for at, _ in evs])
        headline = r["headline"] or (conn.execute("SELECT title FROM articles WHERE id=?", (r["rep_article_id"],))
                                     .fetchone() or [""])[0]
        if not headline or not (ups or r["recent"]):
            continue
        items.append({"id": r["id"], "headline": breaking.strip_label(headline), "n_sources": r["n_sources"],
                      "message_id": r["message_id"], "updates": ups, "recent": r["recent"], "last": last})
    items.sort(key=lambda x: (x["updates"] * 3 + x["recent"], x["n_sources"]), reverse=True)
    return items[:config.TELEGRAM_TOP_N]


def _kv(conn, k, v=None):
    if v is None:
        row = conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return row[0] if row else None
    conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?, ?)", (k, str(v)))
    conn.commit()


def _pinned_top():
    try:
        pm = (_api("getChat", {"chat_id": config.TELEGRAM_CHAT_ID})["result"].get("pinned_message") or {})
    except Exception:
        return None
    return pm.get("message_id") if (pm.get("text") or "").startswith("📌") else None


def update_top(conn, now, sender, pinner):
    """Mensaje fijado con las noticias que más se han movido. Se envía y fija una vez; luego se edita."""
    last = float(_kv(conn, "tg_top_at") or 0)
    if now - last < config.TELEGRAM_TOP_EVERY_MIN * 60:
        return
    items, brk = top_items(conn, now), breaking_items(conn, now)
    text = format_top(items, now, brk)
    body_hash = _fp(text)
    msg_id = _kv(conn, "tg_top_msg")
    if not msg_id and sender is send:      # BD nueva (caché perdida): reutilizar el top ya fijado
        msg_id = _pinned_top()
        if msg_id:
            _kv(conn, "tg_top_msg", msg_id)
    if not msg_id and not items and not brk:
        return
    if msg_id:
        try:
            sender(text, edit=int(msg_id))
        except RuntimeError as e:
            log.warning("Telegram: el top fijado no se pudo editar (%s); se publica otro", e)
            msg_id = None
    if not msg_id:
        msg_id = sender(text)
        if pinner:
            try:
                pinner(msg_id)
            except RuntimeError as e:
                log.warning("Telegram: no se pudo fijar el top (¿el bot puede fijar mensajes?): %s", e)
        _kv(conn, "tg_top_msg", msg_id)
    _kv(conn, "tg_top_hash", body_hash)
    _kv(conn, "tg_top_at", now)
    log.info("Telegram: top fijado actualizado")
