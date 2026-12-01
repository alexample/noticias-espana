import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import deportes  # noqa: E402

NOW = 1_796_169_600   # 02/12/2026 00:00 Madrid aprox.


def ev(i, home, away, date, state="pre", hs="0", as_="0", detail=""):
    return {"id": str(i), "date": date, "status": {"type": {"state": state, "shortDetail": detail, "name": "X"}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "score": hs, "team": {"displayName": home}},
                {"homeAway": "away", "score": as_, "team": {"displayName": away}}]}]}


def getter(url):
    if "standings" in url:
        return {"children": [{"standings": {"entries": [
            {"team": {"displayName": "Real Madrid"}, "stats": [{"name": "rank", "value": 1}, {"name": "gamesPlayed", "value": 22},
                                                              {"name": "points", "value": 50}, {"name": "wins", "value": 16}]},
            {"team": {"displayName": "Atlético Madrid"}, "stats": [{"name": "rank", "value": 2}, {"name": "gamesPlayed", "value": 22},
                                                                  {"name": "points", "value": 45}]}]}}]}
    return {"events": [
        ev(1, "FC Barcelona", "Atlético Madrid", "2026-12-02T20:00Z", "in", "1", "0", "67'"),
        ev(2, "Real Sociedad", "Real Madrid", "2026-12-02T18:00Z", "post", "0", "2"),
        ev(3, "Real Sociedad", "Celta Vigo", "2026-11-25T18:00Z", "post", "1", "1"),     # jornada anterior
        ev(4, "Real Betis", "Sevilla FC", "2026-12-05T20:00Z"),
    ]}


class TestDeportes(unittest.TestCase):
    def test_jornada_y_json(self):
        d = tempfile.mkdtemp()
        self.assertEqual(deportes.update(out_dir=d, now=NOW, getter=getter), 2)
        lg = json.load(open(os.path.join(d, "deportes.json"), encoding="utf-8"))["leagues"][0]
        self.assertEqual(lg["title"], "LIGA EA SPORTS")
        self.assertEqual(lg["season"], "2026/2027")
        ids = [m["id"] for m in lg["matches"]]
        self.assertNotIn("3", ids)                       # R.Sociedad ya juega en esta jornada
        self.assertEqual(set(ids), {"1", "2", "4"})
        live = next(m for m in lg["matches"] if m["id"] == "1")
        self.assertEqual((live["home"], live["away"], live["hs"], live["as"], live["clock"]),
                         ("Barcelona", "At.Madrid", "1", "0", "67'"))
        pre = next(m for m in lg["matches"] if m["id"] == "4")
        self.assertEqual((pre["hs"], pre["day"]), (None, "S-05"))
        self.assertEqual(lg["jornada"], 23)
        self.assertEqual(lg["table"][0]["team"], "R.Madrid")


if __name__ == "__main__":
    unittest.main(verbosity=2)
