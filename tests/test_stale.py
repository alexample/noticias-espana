import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import db  # noqa: E402
import worker  # noqa: E402
import writer  # noqa: E402


class TestCaducadas(unittest.TestCase):
    def test_fecha_en_la_url(self):
        self.assertIsNotNone(worker.url_date("https://elpais.com/espana/2024-03-12/dimite.html"))
        self.assertIsNotNone(worker.url_date("https://www.elmundo.es/espana/2024/03/12/abc.html"))
        self.assertIsNotNone(worker.url_date("https://www.abc.es/x-20240312123456_noticia.html"))
        self.assertIsNone(worker.url_date("https://www.rtve.es/noticias/16843210/"))

    def test_pieza_antigua_refechada_se_ignora(self):
        now = time.time()
        res = [{"name": "Medio", "items": [
            {"title": "Pieza vieja", "url": "https://m.es/2023/05/02/vieja.html", "summary": "", "published": now - 600},
            {"title": "Pieza nueva", "url": "https://m.es/n/1.html", "summary": "", "published": now - 600}]}]
        conn = db.connect(os.path.join(tempfile.mkdtemp(), "t.db")); db.init(conn)
        self.assertEqual([i["title"] for i in worker.new_items(conn, res, now)], ["Pieza nueva"])

    def test_la_ia_descarta_caducadas(self):
        conn = db.connect(os.path.join(tempfile.mkdtemp(), "t.db")); db.init(conn)
        now = time.time()
        cid = conn.execute("INSERT INTO clusters(created_at, updated_at, n_sources, status, last_published) "
                           "VALUES (?,?,2,'active',?)", (now, now, now)).lastrowid
        for src in ("A", "B"):
            conn.execute("INSERT INTO articles(url, source, title, summary, published_at, fetched_at, cluster_id, title_key, features, entities) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?)", (f"https://{src}.es/1", src, "Guía de rebajas", "", now, now, cid, src, "{}", "[]"))
        conn.commit()
        self.addCleanup(setattr, writer, "call_claude", writer.call_claude)
        self.addCleanup(setattr, writer, "ai_enabled", writer.ai_enabled)
        writer.ai_enabled = lambda: True
        writer.call_claude = lambda p, s, max_tokens=2000: (
            '{"titular":"T","entradilla":"E","cuerpo":"C","vigente":false}')
        worker.write_pending(conn, now)
        self.assertEqual(conn.execute("SELECT status FROM clusters WHERE id=?", (cid,)).fetchone()[0], "stale")


if __name__ == "__main__":
    unittest.main(verbosity=2)
