"""Sección de cada noticia y titular corto para el teletexto, sin IA.

La IA ya devuelve ambos al redactar (claves «seccion» y «teletexto»); esto es el
respaldo para las noticias redactadas antes o sin IA: palabras clave para la sección y
un recorte por palabras para el titular.
"""
import json
import re

from textproc import fold

SECTIONS = ["nacional", "internacional", "economia", "sociedad", "deportes", "ciencia"]

KEYWORDS = {
    "deportes": """liga laliga futbol gol goles partido partidos champions copa del rey selección seleccion entrenador
        jugador jugadora fichaje real madrid barca barcelona fc atletico sevilla betis valencia cf athletic osasuna
        villarreal mundial eurocopa tenis davis alcaraz nadal formula 1 f1 alonso sainz motogp nba acb baloncesto
        balonmano ciclismo vuelta tour olimpicos juegos olimpicos medalla estadio arbitro var derbi remontada""",
    "economia": """ibex bolsa inflacion ipc paro empleo afiliacion pib deuda deficit impuesto impuestos irpf iva hacienda
        bce tipos euribor hipoteca hipotecas salario salarios smi pensiones banco bancos empresa empresas beneficios
        aranceles exportaciones precio precios gasolina luz electricidad autonomos vivienda alquiler presupuestos
        mercado mercados inversion""",
    "ciencia": """ciencia cientificos estudio investigacion universidad nasa esa espacio satelite telescopio
        inteligencia artificial ia chatgpt openai google apple microsoft meta tecnologia ciberataque hackers
        algoritmo movil smartphone clima cambio climatico especie fosil vacuna cancer medicina salud virus""",
    "sociedad": """sucesos detenido detenidos muere muerto muertos fallece accidente incendio dana lluvias temporal
        aemet tiempo nieve calor ola de calor trafico dgt colegio colegios educacion sanidad hospital juicio
        tribunal condena violencia machista asesinato policia guardia civil cine musica festival concierto libro
        premio actor actriz serie museo arte cultura loteria navidad""",
    "nacional": """gobierno congreso senado pp psoe vox sumar podemos junts erc pnv bildu sanchez feijoo abascal
        diaz ayuso illa puigdemont ministro ministra moncloa elecciones campaña votos generalitat xunta junta
        parlamento comunidad ayuntamiento alcalde rey felipe constitucion amnistia""",
    "internacional": """trump putin zelenski ucrania rusia gaza israel hamas palestina iran china eeuu estados unidos
        casa blanca otan onu ue union europea bruselas francia macron alemania merz reino unido starmer italia
        meloni portugal mexico sheinbaum argentina milei venezuela maduro marruecos siria libano corea japon
        india brasil lula papa vaticano""",
}
_PHRASES = {"real madrid", "copa del rey", "formula 1", "juegos olimpicos", "inteligencia artificial",
            "cambio climatico", "violencia machista", "guardia civil", "ola de calor", "casa blanca",
            "estados unidos", "union europea", "reino unido", "valencia cf", "fc barcelona"}


def _terms(sec):
    words = fold(KEYWORDS[sec]).split()
    out, skip = [], 0
    for i, w in enumerate(words):
        if skip:
            skip -= 1
            continue
        for n in (3, 2):
            p = " ".join(words[i:i + n])
            if p in _PHRASES:
                out.append(p)
                skip = n - 1
                break
        else:
            out.append(w)
    return out


_TERMS = {sec: [re.compile(r"\b" + re.escape(t) + r"\b") for t in _terms(sec)] for sec in KEYWORDS}


def classify(text, intl_countries=None):
    """Sección más probable de una noticia a partir de su texto."""
    t = fold(text)
    scores = {sec: sum(1 for rx in rxs if rx.search(t)) for sec, rxs in _TERMS.items()}
    if intl_countries:
        try:
            if json.loads(intl_countries) if isinstance(intl_countries, str) else intl_countries:
                scores["internacional"] += 2
        except ValueError:
            pass
    best = max(scores, key=lambda s: (scores[s], s == "sociedad"))
    return best if scores[best] > 0 else "sociedad"


_LEADING = re.compile(r"^(el|la|los|las|un|una|unos|unas)\s+", re.I)


def short_headline(headline, width=32):
    """Titular recortado por palabras para una línea de teletexto."""
    h = re.sub(r"\s+", " ", (headline or "").strip()).rstrip(".")
    if len(h) <= width:
        return h
    h = _LEADING.sub("", h)
    h = h[0].upper() + h[1:] if h else h
    out = ""
    for w in h.split(" "):
        if len(out) + len(w) + (1 if out else 0) > width:
            break
        out += (" " if out else "") + w
    for _ in range(3):   # no terminar en «de», «la», «por»… ni en signos
        out = re.sub(r"(\s+(de|del|en|a|y|o|e|que|con|por|para|la|el|los|las|su|sus|al|un|una|ha|han|he|es|son|fue|ser|se|le|lo|les|no|muy|mas|más|sobre|tras|ante|dice|dicen|asegura|afirma))+$|[\s,:;\-–—]+$",
                     "", out, flags=re.I)
    return out or h[:width]
