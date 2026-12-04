import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import db  # noqa: E402
import telegram  # noqa: E402
import worker  # noqa: E402

NOW = 1_800_000_000


class FakeSender:
    """Guarda los mensajes nuevos en `sent` y las ediciones en `edits`."""
    def __init__(self):
        self.sent = []
        self.previews = []
        self.edits = []
        self.pinned = []

    def __call__(self, text, reply_to=None, preview_url=None, edit=None):
        if edit:
            self.edits.append((edit, text))
            return edit
        self.sent.append((text, reply_to))
        self.previews.append(preview_url)
        return 100 + len(self.sent)

    def pin(self, msg_id):
        self.pinned.append(msg_id)


class TestTelegram(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(os.path.join(tempfile.mkdtemp(), "t.db"))
        db.init(self.conn)
        orig = telegram.time.sleep
        self.addCleanup(setattr, telegram.time, "sleep", orig)
        telegram.time.sleep = lambda s: None
        config.SITE_URL = "https://ejemplo.github.io/noticias/"
        self.addCleanup(setattr, config, "TELEGRAM_TOP_ENABLED", config.TELEGRAM_TOP_ENABLED)
        config.TELEGRAM_TOP_ENABLED = 0

    def story(self, cid, n_sources, relevance, headline="Titular", written=NOW - 600):
        self.conn.execute(
            """INSERT INTO clusters(id, created_at, updated_at, n_sources, n_articles, relevance, status,
                   first_published, last_published, headline, lead, ai_written_at)
               VALUES (?,?,?,?,?,?, 'active', ?,?,?,?,?)""",
            (cid, NOW, NOW, n_sources, n_sources, relevance, NOW - 3600, NOW - 300, headline, "Entradilla", written))
        for i in range(n_sources):
            self.conn.execute(
                """INSERT INTO articles(url, source, title, title_key, published_at, fetched_at, features, entities, cluster_id)
                   VALUES (?,?,?,?,?,?, '{}', '[]', ?)""",
                (f"https://x/{cid}/{i}", f"Medio {i}", "t", f"{cid}-{i}", NOW - 3000 + i, NOW, cid))
        self.conn.commit()

    def test_activacion_publica_las_3_principales(self):
        for cid in range(1, 6):
            self.story(cid, 5, relevance=cid)
        self.story(9, 2, relevance=99)  # pocos medios: nunca
        f = FakeSender()
        worker.publish_telegram(self.conn, NOW, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 3)
        self.assertIn("ejemplo.github.io/noticias/n/5.html", f.sent[0][0])
        self.assertEqual(f.previews[0], "https://ejemplo.github.io/noticias/n/5.html")
        # siguiente ciclo: nada nuevo
        worker.publish_telegram(self.conn, NOW + 900, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 3)
        # una noticia cruza el umbral -> se publica
        self.story(10, 4, relevance=1, headline="Nueva <b>gorda</b>")
        worker.publish_telegram(self.conn, NOW + 1800, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 4)
        self.assertIn("Nueva &lt;b&gt;gorda&lt;/b&gt;", f.sent[-1][0])
        self.assertIn("✅ Confirmada por 4 medios: Medio 0, Medio 1, Medio 2, Medio 3", f.sent[-1][0])

    def test_actualizacion_edita_el_mensaje_con_su_evolucion(self):
        self.story(1, 5, relevance=5)
        f = FakeSender()
        worker.publish_telegram(self.conn, NOW, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 1)
        self.assertNotIn("Evolución", f.sent[0][0])
        # novedad sin nota -> no cuenta; con nota -> se edita el mensaje original, sin mensaje nuevo
        self.conn.execute("INSERT INTO story_updates(cluster_id, at, note, n_sources) VALUES (1, ?, NULL, 6)", (NOW + 600,))
        self.conn.execute("INSERT INTO story_updates(cluster_id, at, note, n_sources) VALUES (1, ?, ?, 7)",
                          (NOW + 1200, "Dimite el consejero."))
        self.conn.commit()
        worker.publish_telegram(self.conn, NOW + 2400, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 1)
        msg_id, text = f.edits[-1]
        self.assertEqual(msg_id, 101)
        self.assertIn("🕒 <b>Evolución</b>", text)
        self.assertIn("Dimite el consejero. (7 medios)", text)
        self.assertIn("<i>Actualizada</i>", text)
        self.assertLess(text.index("Evolución"), text.index("Leer en DobleCheck"))
        # otra novedad -> se añade debajo de la anterior
        self.conn.execute("INSERT INTO story_updates(cluster_id, at, note, n_sources) VALUES (1, ?, ?, 8)",
                          (NOW + 3000, "El Gobierno convoca una reunión."))
        self.conn.commit()
        worker.publish_telegram(self.conn, NOW + 3600, fresh_db=False, sender=f)
        text = f.edits[-1][1]
        self.assertLess(text.index("Dimite el consejero"), text.index("El Gobierno convoca"))
        # evolución completa: todas las novedades, sin recortar a las últimas
        for k in range(12):
            self.conn.execute("INSERT INTO story_updates(cluster_id, at, note, n_sources) VALUES (1, ?, ?, 8)",
                              (NOW + 3100 + k, f"Novedad número {k}."))
        self.conn.commit()
        worker.publish_telegram(self.conn, NOW + 4000, fresh_db=False, sender=f)
        text = f.edits[-1][1]
        self.assertIn("🟢 Primera información: Medio 0", text)
        self.assertIn("Novedad número 0.", text)
        self.assertIn("Novedad número 11.", text)
        # sin novedades no se vuelve a editar
        n = len(f.edits)
        worker.publish_telegram(self.conn, NOW + 9000, fresh_db=False, sender=f)
        self.assertEqual(len(f.edits), n)
        self.assertEqual(len(f.sent), 1)

    def test_sin_ia_se_publica_con_el_titular_de_un_medio(self):
        self.story(1, 5, relevance=5, headline=None)
        self.conn.execute("INSERT INTO telegram_posts(cluster_id, message_id, posted_at, last_update_at) VALUES (99, 1, 0, 0)")
        self.conn.execute("UPDATE clusters SET created_at=?, rep_article_id=(SELECT MIN(id) FROM articles WHERE cluster_id=1) WHERE id=1", (NOW - 1800,))
        self.conn.commit()
        f = FakeSender()
        worker.publish_telegram(self.conn, NOW, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 0)                 # con la IA bien, se espera a que redacte
        self.conn.execute("INSERT OR REPLACE INTO kv(k, v) VALUES ('ai_down_at', ?)", (str(NOW - 60),))
        self.conn.commit()
        worker.publish_telegram(self.conn, NOW, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 1)
        self.assertIn("Noticia confirmada", f.sent[0][0])
        self.assertIn("Según", f.sent[0][0])

    def test_top_fijado(self):
        config.TELEGRAM_TOP_ENABLED = 1
        self.story(1, 5, relevance=5, headline="Uno")
        self.story(2, 6, relevance=4, headline="Dos")
        f = FakeSender()
        self.conn.execute("INSERT INTO telegram_posts(cluster_id, message_id, posted_at, last_update_at) VALUES (99, 1, 0, 0)")
        self.conn.commit()
        telegram.process(self.conn, NOW, sender=f, countries={}, pinner=f.pin)
        top = [t for t, _ in f.sent if "Lo más actualizado" in t]
        self.assertEqual(len(top), 1)
        self.assertEqual(f.pinned, [103])           # 101 y 102 son las noticias; 103 el top
        self.assertLess(top[0].index("Dos"), top[0].index("Uno"))   # más artículos recientes primero
        self.assertIn("🕒 Actualizado a las", top[0])
        # una novedad en «Uno» -> se edita el top (no se envía otro ni se vuelve a fijar)
        self.conn.execute("INSERT INTO story_updates(cluster_id, at, note, n_sources) VALUES (1, ?, 'Novedad', 5)", (NOW + 60,))
        self.conn.commit()
        telegram.process(self.conn, NOW + 1800, sender=f, countries={}, pinner=f.pin)
        self.assertEqual(len([t for t, _ in f.sent if "Lo más actualizado" in t]), 1)
        self.assertEqual(f.pinned, [103])
        edited = [t for m, t in f.edits if m == 103]
        self.assertTrue(edited)
        self.assertIn("🔄 1 actualización", edited[-1])
        self.assertLess(edited[-1].index("Uno"), edited[-1].index("Dos"))

    def test_espera_a_que_su_pagina_este_publicada(self):
        # modo integrado (sin paso aparte tras el despliegue): espera a la pasada siguiente
        self.story(1, 5, relevance=5, written=NOW + 30)  # redactada en esta misma pasada
        f = FakeSender()
        worker.publish_telegram(self.conn, NOW, fresh_db=False, sender=f, written_before=NOW)
        self.assertEqual(f.sent, [])
        worker.publish_telegram(self.conn, NOW + 900, fresh_db=False, sender=f, written_before=NOW + 900)
        self.assertEqual(len(f.sent), 1)

    def test_paginas_para_compartir(self):
        import export
        self.story(1, 5, relevance=5, headline='Titular con "comillas" <y> etiquetas')
        self.conn.execute("UPDATE clusters SET image='https://img.example/foto.jpg' WHERE id=1")
        self.conn.execute("INSERT INTO clusters(id, created_at, updated_at, status, merged_into) VALUES (2,?,?, 'merged', 1)",
                          (NOW, __import__("time").time()))
        self.conn.execute("UPDATE clusters SET last_published=? WHERE id=1", (__import__("time").time(),))
        self.conn.commit()
        d = os.path.join(tempfile.mkdtemp(), "n")
        self.assertEqual(export.write_share_pages(self.conn, d, "https://ejemplo.github.io/noticias/"), 2)
        page = open(os.path.join(d, "1.html"), encoding="utf-8").read()
        self.assertIn('og:title" content="Titular con &quot;comillas&quot; &lt;y&gt; etiquetas"', page)
        self.assertIn('og:image" content="https://img.example/foto.jpg"', page)
        self.assertIn("#/noticia/1", page)
        merged = open(os.path.join(d, "2.html"), encoding="utf-8").read()
        self.assertIn("#/noticia/1", merged)  # una noticia fusionada lleva a la que la absorbió

    def test_paso_tras_desplegar_publica_lo_recien_redactado(self):
        self.story(1, 5, relevance=5, written=NOW + 30)
        f = FakeSender()
        worker.publish_telegram(self.conn, NOW + 60, sender=f)  # python worker.py --telegram
        self.assertEqual(len(f.sent), 1)

    def test_base_de_datos_nueva_no_inunda_el_canal(self):
        for cid in range(1, 6):
            self.story(cid, 5, relevance=cid)
        f = FakeSender()
        worker.publish_telegram(self.conn, NOW, fresh_db=True, sender=f)
        worker.publish_telegram(self.conn, NOW + 900, fresh_db=False, sender=f)
        self.assertEqual(f.sent, [])

    def test_limite_de_telegram_no_rompe_el_ciclo(self):
        self.story(1, 5, relevance=5)

        def limited(text, reply_to=None, preview_url=None, edit=None):
            raise telegram.RateLimited("retry_after 30")
        self.assertEqual(worker.publish_telegram(self.conn, NOW, fresh_db=False, sender=limited), 0)
        f = FakeSender()
        worker.publish_telegram(self.conn, NOW + 900, fresh_db=False, sender=f)
        self.assertEqual(len(f.sent), 1)  # se publica en el siguiente intento


if __name__ == "__main__":
    unittest.main(verbosity=2)
