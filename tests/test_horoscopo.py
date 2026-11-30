import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db  # noqa: E402
import horoscopo  # noqa: E402

LUNES = 1_795_996_800   # 30/11/2026 (lunes) 00:00 UTC


def fake(prompt, system, max_tokens=0):
    fake.calls += 1
    return json.dumps({k: {"general": f"Semana tranquila para {n}. Aprovecha para descansar.", "amor": "Sorpresas.",
                           "trabajo": "Orden.", "salud": "Camina más.", "numero": 7, "color": "azul"}
                       for k, n, _ in horoscopo.SIGNS})


class TestHoroscopo(unittest.TestCase):
    def test_una_vez_por_semana(self):
        fake.calls = 0
        conn = db.connect(os.path.join(tempfile.mkdtemp(), "t.db")); db.init(conn)
        self.assertTrue(horoscopo.update(conn, LUNES + 3600 * 12, caller=fake))
        self.assertFalse(horoscopo.update(conn, LUNES + 86400 * 3, caller=fake))     # misma semana
        self.assertTrue(horoscopo.update(conn, LUNES + 86400 * 7 + 3600 * 12, caller=fake))
        self.assertEqual(fake.calls, 2)
        h = horoscopo.current(conn)
        self.assertEqual((h["from"], h["to"]), ("07/12/2026", "13/12/2026"))
        self.assertEqual(len(h["signs"]), 12)
        self.assertEqual(h["signs"][0]["numero"], "7")


if __name__ == "__main__":
    unittest.main(verbosity=2)
