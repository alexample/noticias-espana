"""Exporta las noticias a JSON estático para servir la web sin servidor (GitHub Pages).

  docs/data/stories.json  noticias de las últimas horas con sus artículos
  docs/data/status.json   estado de los medios
"""
import html
import logging
import json
import os
import time

import breaking
import config
import intl
import sections


def _write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


log = logging.getLogger("export")

WINDOW_S = 30 * 60   # artículos publicados en la misma media hora forman un único momento
MAX_EVENTS = 30


def build_timeline(articles, updates=(), foreign=(), countries=None, max_events=MAX_EVENTS):
    """Línea de tiempo de una noticia, del momento más reciente al más antiguo.

    Todo sale de los datos (sin IA) salvo la frase 'note' de las actualizaciones,
    que la IA escribe en la misma llamada con la que redacta la noticia.
      media  -> medios que se suman (o publican información nueva) en una media hora
      ai     -> nueva versión redactada
      intl   -> la prensa de otro país empieza a cubrirla
    """
    countries = countries or {}
    events, seen, window = [], set(), []

    def flush():
        if not window:
            return
        new = []
        for a in window:
            if a["source"] not in seen and a["source"] not in new:
                new.append(a["source"])
        lead_art = next((a for a in window if a["source"] in new), window[-1])
        events.append({
            "at": window[0]["published_at"], "kind": "media", "first": not seen,
            "sources": new, "follow": sorted({a["source"] for a in window} - set(new)),
            "source": lead_art["source"], "title": lead_art["title"],
        })
        seen.update(new)
        window.clear()

    for a in sorted(articles, key=lambda x: x["published_at"]):
        if window and a["published_at"] - window[0]["published_at"] > WINDOW_S:
            flush()
        window.append(a)
    flush()

    for i, u in enumerate(sorted(updates, key=lambda x: x["at"])):
        if i > 0 and not u["note"]:
            continue  # la IA no vio nada sustancial nuevo: no es un hito
        events.append({"at": u["at"], "kind": "ai", "first": i == 0, "note": u["note"] or "",
                       "headline": u["headline"], "n_sources": u["n_sources"]})

    by_country = {}
    for f in foreign:
        c = by_country.setdefault(f["country"], {"at": f["fetched_at"], "count": 0})
        c["at"] = min(c["at"], f["fetched_at"])
        c["count"] += 1
    for code, c in by_country.items():
        meta = countries.get(code, {})
        events.append({"at": c["at"], "kind": "intl", "country": code, "name": meta.get("name", code.upper()),
                       "flag": meta.get("flag", ""), "count": c["count"]})

    events.sort(key=lambda e: e["at"], reverse=True)
    if max_events and len(events) > max_events:  # se conservan el origen y lo más reciente
        events = events[:max_events - 3] + events[-3:]
    return events


PAGE = """<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<title>{title} · DobleCheck</title>
<meta name="description" content="{desc}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="DobleCheck">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{desc}">
<meta property="og:image" content="{image}">
<meta property="og:url" content="{url}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{title}">
<meta name="twitter:description" content="{desc}">
<meta name="twitter:image" content="{image}">
<link rel="canonical" href="{url}">
<meta http-equiv="refresh" content="0; url={target}">
<script>location.replace({target_js});</script>
</head><body><p><a href="{target}">{title}</a></p></body></html>
"""


def write_share_pages(conn, pages_dir, site_url, days=7):
    """Una página pequeña por noticia (pages_dir/<id>.html) con las etiquetas Open Graph
    que leen Telegram, WhatsApp o X para mostrar la miniatura; al abrirla redirige a la
    noticia en la web. Se generan las de los últimos días para que los enlaces ya
    compartidos sigan funcionando."""
    os.makedirs(pages_dir, exist_ok=True)
    since = time.time() - days * 86400
    rows = conn.execute(
        """SELECT c.id, c.status, c.merged_into, c.headline, c.lead, c.image, a.title AS rep_title, a.summary AS rep_summary
           FROM clusters c LEFT JOIN articles a ON a.id = c.rep_article_id
           WHERE (c.status NOT IN ('merged', 'stale') AND (c.n_sources >= 2 OR c.breaking_at IS NOT NULL) AND c.last_published >= ?)
              OR (c.status = 'merged' AND c.updated_at >= ?)""", (since, since)).fetchall()
    by_id = {r["id"]: r for r in rows}
    n = 0
    for r in rows:
        target_id = r["id"]
        hops = 0
        while by_id.get(target_id) is not None and by_id[target_id]["status"] == "merged" and hops < 10:
            target_id, hops = by_id[target_id]["merged_into"], hops + 1
        t = by_id.get(target_id) or r
        title = t["headline"] or (breaking.strip_label(t["rep_title"]) if t["rep_title"] else "DobleCheck")
        desc = (t["lead"] or t["rep_summary"] or "Noticias de todos los medios").strip()[:280]
        image = t["image"] if (t["image"] or "").startswith("http") else site_url + "og.png"
        target = f"{site_url}#/noticia/{target_id}"
        page = PAGE.format(
            title=html.escape(title), desc=html.escape(desc), image=html.escape(image),
            url=html.escape(f"{site_url}n/{r['id']}.html"), target=html.escape(target),
            target_js=json.dumps(target))
        _write_text(os.path.join(pages_dir, f"{r['id']}.html"), page)
        n += 1
    return n


def _write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def app_feed(stories, merged, now):
    """Versión mínima de stories.json para la app de Android, que la consulta cada pocos
    minutos: solo lo necesario para decidir avisos y seguir noticias (unos pocos KB)."""
    out = []
    for s in stories:
        # solo lo que puede generar un aviso: varios medios o última hora, de las últimas 24 h
        if not (s["n_sources"] >= 2 or s.get("breaking")) or now - (s["last_published"] or 0) > 24 * 3600:
            continue
        notes = [e for e in s.get("timeline", []) if e["kind"] == "ai" and not e.get("first") and e.get("note")]
        last = max(notes, key=lambda e: e["at"]) if notes else None
        out.append({
            "id": s["id"],
            "h": s["headline"],
            "t": s.get("tag") or "",
            "n": s["n_sources"],
            "b": 1 if s.get("breaking") else 0,
            "ai": 1 if s.get("ai_written") else 0,
            "fp": int(s["first_published"] or 0),
            "lp": int(s["last_published"] or 0),
            "src": s["sources"][:5],
            "u": {"at": int(last["at"]), "note": last["note"]} if last else None,
            "i": [c["flag"] for c in s.get("intl", [])],
        })
    return {"v": 1, "g": int(now), "s": out, "m": {k: v for k, v in merged.items()}}


def export_static(conn, out_dir=None, hours=48, limit=400):
    out_dir = out_dir or config.EXPORT_DIR
    os.makedirs(out_dir, exist_ok=True)
    now = time.time()
    clusters = conn.execute(
        """SELECT * FROM clusters WHERE status IN ('active','closed') AND last_published >= ?
           ORDER BY relevance DESC LIMIT ?""", (now - hours * 3600, limit)).fetchall()
    ids = [c["id"] for c in clusters]
    arts = {}
    if ids:
        q = ",".join("?" * len(ids))
        for a in conn.execute(
                f"""SELECT id, cluster_id, source, title, summary, url, image, published_at, fetched_at
                    FROM articles WHERE cluster_id IN ({q}) ORDER BY published_at DESC""", ids):
            arts.setdefault(a["cluster_id"], []).append(a)
    foreign, updates, readers = {}, {}, {}
    if ids:
        vids = {}
        for v in conn.execute(f"""SELECT cluster_id, video_id, channel, title, platform, url FROM yt_videos
                                  WHERE cluster_id IN ({q}) AND disabled=0 AND comment_count > 0
                                  ORDER BY comment_count DESC""", ids):
            is_mnm = v["platform"] == "meneame"
            vids.setdefault(v["cluster_id"], []).append({
                "channel": v["channel"], "title": v["title"],
                "platform": "Menéame" if is_mnm else "YouTube",
                "url": v["url"] if is_mnm else f"https://www.youtube.com/watch?v={v['video_id']}"})
        for c in clusters:
            if c["readers_summary"]:
                vs = vids.get(c["id"], [])
                readers[c["id"]] = {"summary": c["readers_summary"], "count": c["readers_count"],
                                    "at": c["readers_at"], "videos": vs[:4],
                                    "platforms": sorted({v["platform"] for v in vs}) or ["YouTube"]}
        for u in conn.execute(f"SELECT * FROM story_updates WHERE cluster_id IN ({q}) ORDER BY at", ids):
            updates.setdefault(u["cluster_id"], []).append(u)
        foreign_rows = conn.execute(
            f"SELECT cluster_id, country, fetched_at FROM intl_articles WHERE cluster_id IN ({q})", ids).fetchall()
    else:
        foreign_rows = []
    foreign_by_cluster = {}
    for f in foreign_rows:
        foreign_by_cluster.setdefault(f["cluster_id"], []).append(f)
    if ids:
        for f in conn.execute(
                f"""SELECT cluster_id, country, source, title, url, published_at FROM intl_articles
                    WHERE cluster_id IN ({q}) ORDER BY published_at DESC""", ids):
            foreign.setdefault(f["cluster_id"], {}).setdefault(f["country"], []).append(f)
    try:
        countries = intl.load_countries()
    except (OSError, ValueError):
        countries = {}
    stories = []
    for c in clusters:
        items = arts.get(c["id"], [])
        rep = next((a for a in items if a["id"] == c["rep_article_id"]), items[0] if items else None)
        ai_at = c["ai_written_at"] or 0
        sources = []
        for a in sorted(items, key=lambda a: a["published_at"]):
            if a["source"] not in sources:
                sources.append(a["source"])
        recent = [a for a in items if a["fetched_at"] >= now - 2 * 3600]
        stories.append({
            "id": c["id"],
            "tag": c["tag"],
            "section": c["section"] or sections.classify(
                f"{c['headline'] or ''} {c['tag'] or ''} " + " ".join(a["title"] for a in items[:6]),
                c["intl_countries"]),
            "tt": c["tt"] or sections.short_headline(
                c["headline"] or (breaking.strip_label(rep["title"]) if rep else "")),
            "breaking": bool(c["breaking_at"]) and now - c["breaking_at"] <= breaking.BREAKING_TTL_S,
            "recent_articles": len(recent),               # artículos llegados en las últimas 2 h
            "recent_sources": len({a["source"] for a in recent}),
            "headline": c["headline"] or (breaking.strip_label(rep["title"]) if rep else ""),
            "lead": c["lead"] or ((rep["summary"] or "")[:300] if rep else ""),
            "body": c["body"] or "",
            "ai_written": c["headline"] is not None,
            "ai_written_at": c["ai_written_at"],
            "ai_sources_count": c["ai_sources_count"],
            "image": c["image"],
            "n_sources": c["n_sources"],
            "n_articles": c["n_articles"],
            "relevance": c["relevance"],
            "first_published": c["first_published"],
            "last_published": c["last_published"],
            "sources": sources,
            "readers": readers.get(c["id"]),
            "timeline": build_timeline(items, updates.get(c["id"], []), foreign_by_cluster.get(c["id"], []), countries),
            "intl": [{
                "country": code, "name": countries.get(code, {}).get("name", code.upper()),
                "flag": countries.get(code, {}).get("flag", ""),
                "articles": [{"source": f["source"], "title": f["title"], "url": f["url"],
                              "published_at": f["published_at"]} for f in fs[:8]],
            } for code, fs in foreign.get(c["id"], {}).items()],
            "articles": [{
                "source": a["source"], "title": a["title"], "url": a["url"],
                "summary": (a["summary"] or "")[:240], "published_at": a["published_at"],
                "new_since_ai": bool(c["headline"]) and a["fetched_at"] > ai_at,
            } for a in items[:40]],
        })
    # ids antiguos que se fusionaron en otra noticia, para que los enlaces viejos sigan funcionando
    merged = {str(r["id"]): r["merged_into"] for r in conn.execute(
        "SELECT id, merged_into FROM clusters WHERE status='merged' AND updated_at >= ?", (now - hours * 3600,))}
    payload = {"generated_at": now, "stories": stories, "merged": merged}
    horo = conn.execute("SELECT v FROM kv WHERE k='horoscope'").fetchone()
    if horo:
        payload["horoscopo"] = json.loads(horo[0])
    _write(os.path.join(out_dir, "stories.json"), payload)
    with_readers = [s["id"] for s in stories if s.get("readers")]
    log.info("Exportadas %d noticias; con «Qué dicen los lectores»: %s", len(stories),
             ", ".join(map(str, with_readers)) or "ninguna")
    _write(os.path.join(out_dir, "feed.json"), app_feed(stories, merged, now))
    write_share_pages(conn, os.path.join(os.path.dirname(os.path.abspath(out_dir)), "n"), config.SITE_URL)

    srcs = [dict(r) for r in conn.execute(
        "SELECT name, last_fetch, last_status, last_items FROM sources WHERE enabled=1 ORDER BY name")]
    _write(os.path.join(out_dir, "status.json"), {
        "generated_at": now, "sources": srcs, "ai_enabled": bool(config.ANTHROPIC_API_KEY),
        "multi": sum(1 for s in stories if s["n_sources"] >= 2)})
    return len(stories)


def prune(conn, days=7):
    """Borra datos antiguos para que la base de datos no crezca sin límite."""
    cutoff = time.time() - days * 86400
    conn.execute("DELETE FROM articles WHERE published_at < ? AND cluster_id IN "
                 "(SELECT id FROM clusters WHERE status != 'active')", (cutoff,))
    conn.execute("DELETE FROM intl_articles WHERE cluster_id NOT IN (SELECT id FROM clusters WHERE status='active') "
                 "AND fetched_at < ?", (cutoff,))
    for t in ("yt_comments", "yt_videos"):
        conn.execute(f"DELETE FROM {t} WHERE cluster_id NOT IN (SELECT id FROM clusters WHERE status='active')")
    conn.execute("DELETE FROM story_updates WHERE cluster_id NOT IN (SELECT id FROM clusters WHERE status='active') "
                 "AND at < ?", (cutoff,))
    conn.execute("DELETE FROM telegram_posts WHERE cluster_id NOT IN (SELECT id FROM clusters WHERE status='active') "
                 "AND posted_at < ?", (cutoff,))
    conn.execute("""DELETE FROM clusters WHERE status != 'active' AND updated_at < ?
                    AND id NOT IN (SELECT DISTINCT cluster_id FROM articles WHERE cluster_id IS NOT NULL)""",
                 (cutoff,))
    conn.commit()
