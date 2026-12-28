"""Pieza 2 · ingesta: notas recientes desde fuentes abiertas que no piden clave.

Fuentes:
- Google News RSS (búsquedas en español, inglés y portugués). Sirve para
  descubrir, pero sus enlaces pasan por news.google.com y la descripción solo
  repite el titular.
- Bing News RSS. Su enlace trae la URL real de la nota en el parámetro `url`,
  así que de esas sí se puede leer el texto del artículo.

Todo es tolerante a fallos: una fuente que no responde se anota y se sigue.
"""
from __future__ import annotations

import html
import logging
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, quote_plus, urlparse

from .config import CFG

log = logging.getLogger(__name__)

# (consulta, idioma). Se buscan con la restricción de recencia de cada motor.
CONSULTAS = [
    ("ovni video", "es"), ("avistamiento ovni", "es"), ("objeto no identificado cielo", "es"),
    ("luces extrañas en el cielo", "es"), ("bólido cielo video", "es"), ("fenómeno aéreo anómalo", "es"),
    ("UFO sighting video", "en"), ("UAP footage", "en"), ("unidentified object sky", "en"),
    ("mysterious lights sky", "en"), ("fireball meteor video", "en"), ("drone sightings airport", "en"),
    ("óvni vídeo", "pt"), ("luz misteriosa no céu", "pt"),
]

_GN = {"es": "hl=es-419&gl=CL&ceid=CL:es-419", "en": "hl=en-US&gl=US&ceid=US:en",
       "pt": "hl=pt-BR&gl=BR&ceid=BR:pt-419"}
_BING = {"es": "es-cl", "en": "en-us", "pt": "pt-br"}


def url_google(q: str, idioma: str) -> str:
    return f"https://news.google.com/rss/search?q={quote_plus(q + f' when:{CFG.dias_noticia}d')}&{_GN[idioma]}"


def url_bing(q: str, idioma: str) -> str:
    return f"https://www.bing.com/news/search?q={quote_plus(q)}&format=rss&mkt={_BING[idioma]}&qft=sortbydate%3d%221%22"


# ─────────────────────────────────────────────────────────────── utilidades
def limpiar(t: str) -> str:
    """Quita etiquetas HTML y entidades, y compacta espacios."""
    t = re.sub(r"<[^>]+>", " ", t or "")
    t = html.unescape(html.unescape(t))
    return re.sub(r"\s+", " ", t).strip()


def clave(titulo: str) -> str:
    """Huella de un titular para no procesar dos veces la misma nota replicada."""
    t = unicodedata.normalize("NFKD", (titulo or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\s[-–|]\s[^-–|]{2,40}$", "", t)          # « - Nombre del medio» al final
    return re.sub(r"[^a-z0-9]+", " ", t).strip()[:90]


def url_real(enlace: str) -> str:
    """El enlace de Bing trae la URL del medio en `url=`; los demás se dejan igual."""
    try:
        p = urlparse(enlace)
        if p.netloc.endswith("bing.com"):
            u = parse_qs(p.query).get("url", [""])[0]
            if u.startswith("http"):
                return u
    except ValueError:
        pass
    return enlace


def _fecha(s: str) -> str:
    try:
        d = parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return ""


# ─────────────────────────────────────────────────────────────── parseo
def parsear_rss(xml: str, motor: str, idioma: str) -> list[dict]:
    """Convierte un RSS 2.0 en notas {titulo, url, fuente, fechaPub, descripcion, motor, idioma}."""
    try:
        raiz = ET.fromstring(xml)
    except ET.ParseError as e:
        log.warning("RSS ilegible (%s): %s", motor, e)
        return []
    out = []
    for it in raiz.iter("item"):
        g = lambda tag: (it.findtext(tag) or "").strip()
        titulo = limpiar(g("title"))
        enlace = g("link")
        if not titulo or not enlace.startswith("http"):
            continue
        fuente_el = it.find("source")
        fuente = (fuente_el.text or "").strip() if fuente_el is not None else ""
        if not fuente:                                   # Bing: <News:Source>
            for hijo in it:
                if hijo.tag.lower().endswith("source") and (hijo.text or "").strip():
                    fuente = hijo.text.strip()
        desc = limpiar(g("description"))
        if motor == "google":
            titulo = re.sub(rf"\s+-\s+{re.escape(fuente)}$", "", titulo) if fuente else titulo
            if clave(desc).startswith(clave(titulo)[:40]):
                desc = ""                                # Google solo repite el titular
        out.append({"titulo": titulo, "url": url_real(enlace), "fuente": fuente,
                    "fechaPub": _fecha(g("pubDate")), "descripcion": desc[:600],
                    "motor": motor, "idioma": idioma})
    return out


def texto_articulo(pagina: str) -> str:
    """Texto aproximado de un artículo: descripción Open Graph más los párrafos."""
    m = re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:)?description["\'][^>]+content=["\']([^"\']+)', pagina, re.I)
    partes = [html.unescape(m.group(1))] if m else []
    for p in re.findall(r"<p[^>]*>(.*?)</p>", pagina, re.S | re.I):
        t = limpiar(p)
        if len(t) > 60:
            partes.append(t)
    return re.sub(r"\s+", " ", " ".join(partes)).strip()[:6000]


# ─────────────────────────────────────────────────────────────── red
def _sesion(sesion=None):
    if sesion is not None:
        return sesion
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = CFG.agente
    return s


def recolectar(sesion=None, ahora: datetime | None = None) -> tuple[list[dict], list[str]]:
    """Baja todas las búsquedas y devuelve (notas únicas y recientes, notas de error)."""
    s = _sesion(sesion)
    ahora = ahora or datetime.now(timezone.utc)
    limite = (ahora - timedelta(days=CFG.dias_noticia)).strftime("%Y-%m-%dT%H:%M:%SZ")
    notas, errores, vistas = [], [], set()
    for q, idioma in CONSULTAS:
        for motor, url in (("google", url_google(q, idioma)), ("bing", url_bing(q, idioma))):
            try:
                r = s.get(url, timeout=CFG.http_timeout)
                r.raise_for_status()
                items = parsear_rss(r.text, motor, idioma)
            except Exception as e:                        # noqa: BLE001 — una fuente caída no detiene nada
                errores.append(f"{motor} «{q}»: {str(e)[:120]}")
                continue
            for n in items:
                k = clave(n["titulo"])
                if not k or k in vistas or (n["fechaPub"] and n["fechaPub"] < limite):
                    continue
                vistas.add(k)
                n["clave"] = k
                n["consulta"] = q
                notas.append(n)
    return notas, errores


def leer_articulo(nota: dict, sesion=None) -> str:
    """Texto del artículo si la URL es la del medio; si no, titular y descripción."""
    base = f"{nota['titulo']}. {nota.get('descripcion', '')}".strip()
    if "news.google.com" in nota["url"]:
        return base
    try:
        r = _sesion(sesion).get(nota["url"], timeout=CFG.http_timeout)
        r.raise_for_status()
        cuerpo = texto_articulo(r.text)
        return f"{nota['titulo']}. {cuerpo}" if len(cuerpo) > 200 else base
    except Exception as e:                                # noqa: BLE001
        log.info("no se pudo leer %s: %s", nota["url"], e)
        return base
