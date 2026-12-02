"""Una noticia no debe ir tragándose otras solo porque compartan un lugar (p. ej. Euskadi)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from clustering import Corpus, Matcher, vectorize  # noqa: E402
from textproc import article_features  # noqa: E402
from tests.fixtures_data import STORIES  # noqa: E402

H = 3600
RESP = [
    ("Cadena SER", "Las enfermedades respiratorias, segunda causa de hospitalización en Euskadi en 2025",
     "Los hospitales públicos concentraron el 85% de los 243.325 ingresos registrados en Euskadi."),
    ("El Correo", "Las enfermedades respiratorias ya son la segunda causa de ingreso en los hospitales vascos",
     "Osakidetza registró 243.325 ingresos hospitalarios en 2025, la mayoría en la red pública."),
    ("EITB", "Los ingresos hospitalarios por enfermedades respiratorias crecen en Euskadi",
     "Las patologías respiratorias son ya la segunda causa de hospitalización tras las circulatorias."),
    ("elDiario.es", "Las enfermedades respiratorias se disparan como causa de hospitalización en Euskadi",
     "Los datos de 2025 reflejan 243.325 ingresos, el 85% en hospitales públicos."),
]
OTROS = [
    ("El Correo", "La pizza bilbaína que se ha coronado como la mejor de Euskadi de este año",
     "Un local de Bilbao gana el certamen de pizzerías de Euskadi."),
    ("elDiario.es", "El Gobierno de PNV y PSE-EE rechaza de plano la petición del PP de suprimir la \"prioridad\" para el alquiler en Euskadi",
     "El Ejecutivo vasco mantiene la prioridad de los empadronados en Euskadi para el alquiler protegido."),
    ("El Correo", "Osakidetza abre una nueva unidad de ictus en el hospital de Cruces",
     "La unidad atenderá a pacientes de Bizkaia con ictus agudo."),
    ("EITB", "Bilbao acoge este fin de semana la feria de Navidad con 120 puestos en Euskadi",
     "La feria estará en el Arenal hasta el domingo."),
    ("Cadena SER", "Huelga en el Metro de Bilbao: servicios mínimos del 40% en Euskadi",
     "Los sindicatos convocan paros parciales durante la semana."),
]


class TestCadena(unittest.TestCase):
    def test_no_se_encadenan_noticias_por_compartir_lugar(self):
        items = RESP + OTROS
        feats = [article_features(t, s) for _, t, s in items]
        corpus = Corpus()
        for f, _ in feats:
            corpus.add(f)
        for arts in STORIES.values():          # corpus variado: «Euskadi» es poco frecuente
            for _, t, s in arts:
                corpus.add(article_features(t, s)[0])
        m = Matcher(0.24, 0.50, 72)
        ids = iter(range(1, 100))
        got = []
        for i, ((src, t, s), (f, ents)) in enumerate(zip(items, feats)):
            ts = 1_000_000 + i * 6 * H          # a lo largo de varios días
            cl, sc, _ = m.assign(i, vectorize(f, corpus), ents, src, ts, lambda: next(ids))
            got.append(cl.id)
        m.merge_pass()
        resp = {got[i] for i in range(len(RESP))}
        self.assertEqual(len(resp), 1, "las cuatro piezas de la noticia deben ir juntas")
        for k in range(len(RESP), len(items)):
            self.assertNotIn(got[k], resp, f"se ha colado: {items[k][1]}")


    def test_se_expulsa_lo_que_se_coló(self):
        items = RESP + OTROS[:2]
        feats = [article_features(t, s) for _, t, s in items]
        corpus = Corpus()
        for f, _ in feats:
            corpus.add(f)
        for arts in STORIES.values():
            for _, t, s in arts:
                corpus.add(article_features(t, s)[0])
        m = Matcher(0.24, 0.50, 72)
        cl = None
        for i, ((src, t, s), (f, ents)) in enumerate(zip(items, feats)):
            if cl is None:
                cl, _, _ = m.assign(i, vectorize(f, corpus), ents, src, 1_000_000, lambda: 1)
            else:                                  # se fuerza la mezcla, como en la BD actual
                cl.add(i, vectorize(f, corpus), ents, src, 1_000_000 + i)
        out = m.outliers()
        self.assertEqual(sorted(a for a, _ in out), [4, 5])
        self.assertEqual(sorted(a for a, _ in cl.members), [0, 1, 2, 3])


if __name__ == "__main__":
    unittest.main(verbosity=2)
