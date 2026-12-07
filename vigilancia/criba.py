"""Pieza 3 · criba y redacción con un modelo abierto (Ollama, en local o en Actions).

Por cada candidato se descarga el artículo original y el modelo decide si es un
caso para el feed y lo redacta en español. Todo lo que devuelve se valida antes
de publicarse; lo que no pasa la validación se corrige a vacío o se descarta,
nunca se completa con suposiciones.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from html.parser import HTMLParser

from .config import CFG
from .fuentes import sin_tildes

log = logging.getLogger(__name__)

CLASES = ("prensa", "oficial", "redes")
RAREZAS = ("", "mar", "montaje", "cielo", "natural")

SISTEMA = """Eres editor de NEREO, un registro público de fenómenos anómalos aéreos y submarinos.
Recibes un artículo de prensa. Decides si es un caso para el feed de registros recientes y, si lo es, lo redactas.

Es pertinente SOLO si informa de un avistamiento, registro (video, foto, radar) o documento oficial concreto y reciente sobre un objeto o fenómeno aéreo, espacial o submarino no identificado, o de su explicación (bólido, cohete, Starlink, globo, dron, montaje con IA).
NO es pertinente: columnas de opinión, entrevistas sin un caso concreto, películas, series, juegos, libros, horóscopos, marcas o lugares que se llaman "Ovni", política general sin un registro nuevo, avistamientos de animales.

Reglas de redacción:
- Español neutro y sobrio. Nada de "impactante", "aterrador" ni signos de exclamación.
- Usa SOLO datos que estén en el artículo. Si algo no aparece (fecha del evento, lugar), déjalo vacío.
- Atribuye cada afirmación: "según el medio", "el testigo dice", "la base confirmó".
- Nunca afirmes origen extraterrestre. Un reporte es un testimonio, no un hecho verificado.
- titulo: frase informativa de hasta 110 caracteres.
- resumen: 2 o 3 frases (hasta 450 caracteres): qué se vio, dónde, quién lo registró y qué explicación se ha dado.
- fechaEvento: AAAA-MM-DD del avistamiento si el artículo la da o se deduce sin duda; si no, "".
- lugar: lo más preciso que diga el artículo, en español, como "Ciudad, Región, País". pais: el país en español.
- lugarTexto: el mismo lugar copiado tal como aparece escrito en el artículo, en su idioma; "" si no hay lugar.
- clase: "oficial" si la fuente es un organismo del Estado o un documento oficial; "redes" si el material circula en redes sin respaldo de un medio que lo haya contrastado; si no, "prensa".
- estado: frase corta, por ejemplo "sin verificar", "explicado como bólido", "en discusión", "material oficial publicado".
- agua: true si el objeto está sobre el mar o un lago, entra o sale del agua, o se vio desde una embarcación.
- duplicaDe: si el artículo cuenta el mismo hecho que uno de los "casos ya registrados" (el mismo avistamiento, el mismo bólido, el mismo documento o la misma publicación oficial, aunque lo cuente otro medio o con otras palabras), el número de ese caso; si no, -1.
- rareza: "mar" (fenómeno marino natural), "montaje" (video falso o hecho con IA), "cielo" (fenómeno atmosférico u óptico raro), "natural" (otro fenómeno natural) o "" si no aplica.
Responde exclusivamente con el JSON pedido."""

ESQUEMA = {
    "type": "object",
    "properties": {
        "pertinente": {"type": "boolean"},
        "motivo": {"type": "string"},
        "titulo": {"type": "string"},
        "resumen": {"type": "string"},
        "fechaEvento": {"type": "string"},
        "lugar": {"type": "string"},
        "pais": {"type": "string"},
        "lugarTexto": {"type": "string"},
        "clase": {"type": "string", "enum": list(CLASES)},
        "estado": {"type": "string"},
        "agua": {"type": "boolean"},
        "rareza": {"type": "string", "enum": list(RAREZAS)},
        "duplicaDe": {"type": "integer"},
    },
    "required": ["pertinente", "motivo", "titulo", "resumen", "fechaEvento", "lugar", "pais",
                 "lugarTexto", "clase", "estado", "agua", "rareza", "duplicaDe"],
}


# ─────────────────────────────────────────────────────────── artículo
class _Parrafos(HTMLParser):
    """Extrae el texto de los <p> y los metadatos og/article del HTML."""
    SALTAR = {"script", "style", "nav", "header", "footer", "aside", "form", "noscript", "figure"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parrafos, self.meta, self._p, self._saltar, self._buf = [], {}, 0, 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            k = a.get("property") or a.get("name") or ""
            if k in ("og:title", "og:description", "article:published_time", "og:site_name") and a.get("content"):
                self.meta[k] = a["content"]
        elif tag in self.SALTAR:
            self._saltar += 1
        elif tag == "p" and not self._saltar:
            self._p, self._buf = 1, []

    def handle_endtag(self, tag):
        if tag in self.SALTAR and self._saltar:
            self._saltar -= 1
        elif tag == "p" and self._p:
            t = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if len(t) > 40:
                self.parrafos.append(t)
            self._p = 0

    def handle_data(self, data):
        if self._p and not self._saltar:
            self._buf.append(data)


def extraer(html: str) -> dict:
    p = _Parrafos()
    try:
        p.feed(html)
    except Exception:                       # HTML roto: nos quedamos con lo que se alcanzó a leer
        pass
    return {"texto": "\n".join(p.parrafos), "meta": p.meta}


def articulo(url: str, sesion=None) -> dict | None:
    import requests
    s = sesion or requests
    try:
        r = s.get(url, timeout=CFG.http_timeout,
                  headers={"User-Agent": "Mozilla/5.0 (compatible; " + CFG.agente + ")",
                           "Accept-Language": "es,en;q=0.8,pt;q=0.6"})
        r.raise_for_status()
    except Exception as e:
        log.warning("artículo inaccesible %s: %s", url, e)
        return None
    a = extraer(r.text[:3_000_000])
    return a if len(a["texto"]) >= 300 else None


# ─────────────────────────────────────────────────────────── modelo
def preguntar(cand: dict, art: dict, registrados: list[str] | None = None, sesion=None) -> dict:
    """Llama a Ollama con salida estructurada. Lanza excepción si no responde.

    `registrados` son los títulos de los casos recientes del feed y de los ya
    aceptados en esta ejecución: el modelo indica en duplicaDe si es el mismo hecho."""
    import requests
    s = sesion or requests
    lista = "\n".join(f"{i}. {t}" for i, t in enumerate(registrados or [])) or "(ninguno)"
    entrada = (f"Casos ya registrados:\n{lista}\n\nArtículo nuevo\nMedio: {cand['fuente']}\nPublicado: {cand['fechaPub']}\nTítulo: {cand['titulo']}\n"
               f"URL: {cand['url']}\n\nTexto del artículo:\n{art['texto'][:7000]}")
    cuerpo = {
        "model": CFG.ollama_modelo,
        "messages": [{"role": "system", "content": SISTEMA}, {"role": "user", "content": entrada}],
        "format": ESQUEMA, "stream": False,
        "options": {"temperature": 0.1, "num_ctx": 8192, "seed": 42},
    }
    r = s.post(f"{CFG.ollama_url}/api/chat", json=cuerpo, timeout=CFG.ollama_timeout)
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])


MISMO = """Compara dos noticias sobre fenómenos aéreos o submarinos. Responde si cuentan el MISMO hecho:
el mismo avistamiento o bólido, el mismo video, o la misma publicación de documentos oficiales,
aunque las escriban medios distintos, con otras palabras o con detalles diferentes.
No es el mismo hecho si son avistamientos distintos que solo se parecen. Responde solo con el JSON pedido."""


def _ficha(x: dict) -> str:
    return (f"Título: {x.get('titulo', '')}\nLugar: {x.get('lugar', '')}\n"
            f"Fecha: {x.get('fechaEvento') or str(x.get('fechaPub', ''))[:10]}\nResumen: {x.get('resumen', '')}")


def mismo_hecho(a: dict, b: dict, sesion=None) -> bool:
    """Pregunta de sí o no: para un modelo pequeño es mucho más fiable que elegir de una lista."""
    import requests
    s = sesion or requests
    cuerpo = {
        "model": CFG.ollama_modelo,
        "messages": [{"role": "system", "content": MISMO},
                     {"role": "user", "content": f"Noticia A\n{_ficha(a)}\n\nNoticia B\n{_ficha(b)}"}],
        "format": {"type": "object", "properties": {"mismo": {"type": "boolean"}}, "required": ["mismo"]},
        "stream": False, "options": {"temperature": 0, "num_ctx": 4096, "seed": 42},
    }
    r = s.post(f"{CFG.ollama_url}/api/chat", json=cuerpo, timeout=CFG.ollama_timeout)
    r.raise_for_status()
    return bool(json.loads(r.json()["message"]["content"]).get("mismo"))


def disponible(sesion=None) -> bool:
    import requests
    s = sesion or requests
    try:
        s.get(f"{CFG.ollama_url}/api/tags", timeout=5).raise_for_status()
        return True
    except Exception:
        return False


# ─────────────────────────────────────────────────────────── validación
def _norm(s: str) -> str:
    return sin_tildes(s or "").lower()


def validar(r: dict, cand: dict, texto: str, n_registrados: int = 0) -> tuple[dict | None, str]:
    """Devuelve (campos limpios, "") o (None, motivo del rechazo). Función pura."""
    if not isinstance(r, dict):
        return None, "respuesta no es un objeto"
    if not r.get("pertinente"):
        return None, "no pertinente: " + str(r.get("motivo", ""))[:120]
    titulo = re.sub(r"\s+", " ", str(r.get("titulo", ""))).strip().rstrip(".")
    resumen = re.sub(r"\s+", " ", str(r.get("resumen", ""))).strip()
    if not 12 <= len(titulo) <= 140:
        return None, "título fuera de medida"
    if not 60 <= len(resumen) <= 700:
        return None, "resumen fuera de medida"
    if "!" in titulo:
        titulo = titulo.replace("¡", "").replace("!", "")

    # fecha del evento: válida, no posterior a la publicación y de este último año
    fev = str(r.get("fechaEvento", "")).strip()[:10]
    try:
        d = date.fromisoformat(fev)
        pub = datetime.fromisoformat(cand["fechaPub"].replace("Z", "+00:00")).date()
        if d > pub or d < pub - timedelta(days=365):
            fev = ""
    except ValueError:
        fev = ""

    # El lugar tiene que estar en el artículo: el modelo copia cómo aparece escrito
    # (lugarTexto) y eso se comprueba contra el texto. Si no está, el caso entra sin
    # lugar ni coordenada en vez de con unos inventados.
    lugar = re.sub(r"\s+", " ", str(r.get("lugar", ""))).strip()[:120]
    pais = str(r.get("pais", "")).strip()[:60]
    lugar_texto = re.sub(r"\s+", " ", str(r.get("lugarTexto", ""))).strip()[:120]
    nt = _norm(texto + " " + cand["titulo"])
    partes = [_norm(x).strip() for x in lugar_texto.split(",") if len(x.strip()) >= 3]
    if not partes or not any(x in nt for x in partes):
        lugar, lugar_texto = "", ""

    try:
        dup = int(r.get("duplicaDe", -1))
    except (TypeError, ValueError):
        dup = -1
    if not 0 <= dup < n_registrados:
        dup = -1

    clase = r.get("clase") if r.get("clase") in CLASES else "prensa"
    rareza = r.get("rareza") if r.get("rareza") in RAREZAS else ""
    estado = re.sub(r"\s+", " ", str(r.get("estado", ""))).strip()[:200] or "sin verificar"
    return {"titulo": titulo, "resumen": resumen, "fechaEvento": fev, "lugar": lugar, "pais": pais, "lugarTexto": lugar_texto,
            "clase": clase, "estado": estado, "agua": bool(r.get("agua")), "rareza": rareza,
            "duplicaDe": dup}, ""
