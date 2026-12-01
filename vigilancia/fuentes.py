"""Pieza 2 · ingesta: descubre artículos recientes en RSS y Atom.

Solo devuelve metadatos (título, enlace al original, medio, fecha y extracto).
Nada de esto se publica tal cual: el texto del feed lo redacta el modelo a
partir del artículo original (pieza 3).
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import parse_qs, urlparse, urlunparse

from .config import CFG

log = logging.getLogger(__name__)


def sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn")


def _texto(s: str | None) -> str:
    """Quita etiquetas HTML y espacios sobrantes de un título o descripción."""
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def url_real(u: str) -> str:
    """Los enlaces de Bing Noticias pasan por apiclick.aspx con el destino en ?url=."""
    p = urlparse(u or "")
    if p.netloc.endswith("bing.com") and "apiclick" in p.path:
        dest = parse_qs(p.query).get("url", [""])[0]
        if dest:
            return dest
    return u or ""


def url_clave(u: str) -> str:
    """Forma canónica de una URL para detectar duplicados."""
    p = urlparse(u.strip())
    host = p.netloc.lower().removeprefix("www.").removeprefix("m.").removeprefix("amp.")
    query = "&".join(q for q in p.query.split("&") if q and not q.lower().startswith(("utm_", "fbclid", "gclid", "ocid", "ref=")))
    path = re.sub(r"/(amp/?)?$", "", p.path)
    return urlunparse(("", host, path, "", query, ""))


def _fecha(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)                     # RSS: RFC 822
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))   # Atom: ISO 8601
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _hijo(el, *nombres):
    """Primer hijo cuyo nombre local (sin espacio de nombres) coincide."""
    for h in el:
        local = h.tag.rsplit("}", 1)[-1]
        if local in nombres:
            return h
    return None


def parsear(xml: str | bytes, nombre_fuente: str = "") -> list[dict]:
    """RSS 2.0 o Atom → [{titulo, url, fuente, fechaPub, extracto}]."""
    try:
        raiz = ET.fromstring(xml)
    except ET.ParseError as e:
        log.warning("XML ilegible de %s: %s", nombre_fuente, e)
        return []
    items = [e for e in raiz.iter() if e.tag.rsplit("}", 1)[-1] in ("item", "entry")]
    out = []
    for it in items:
        t = _hijo(it, "title")
        enl = _hijo(it, "link")
        href = (enl.get("href") or enl.text) if enl is not None else ""
        desc = _hijo(it, "description", "summary", "content")
        fecha = _hijo(it, "pubDate", "published", "updated", "date")
        medio = _hijo(it, "Source", "source")
        d = _fecha(fecha.text if fecha is not None else None)
        url = url_real((href or "").strip())
        titulo = _texto(t.text if t is not None else "")
        if not url or not titulo or d is None:
            continue
        out.append({
            "titulo": titulo, "url": url,
            "fuente": _texto(medio.text if medio is not None else "") or urlparse(url).netloc.removeprefix("www."),
            "fechaPub": d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "extracto": _texto(desc.text if desc is not None else "")[:600],
            "via": nombre_fuente,
        })
    return out


def cargar_fuentes() -> dict:
    return json.loads(CFG.fuentes.read_text(encoding="utf-8"))


def pertinente(c: dict, filtro: str) -> bool:
    """Criba barata por palabras clave antes de gastar tiempo de modelo."""
    return re.search(filtro, sin_tildes(c["titulo"] + " " + c.get("extracto", "")).lower(), re.I) is not None


def descubrir(sesion=None, ahora: datetime | None = None) -> list[dict]:
    """Recorre todas las fuentes y devuelve candidatos recientes, sin repetir URL."""
    import requests
    s = sesion or requests
    cfg = cargar_fuentes()
    filtro = sin_tildes(cfg["filtro"])
    ahora = ahora or datetime.now(timezone.utc)
    desde = ahora - timedelta(days=CFG.dias_ingesta)
    vistos, out = set(), []
    for f in cfg["fuentes"]:
        try:
            r = s.get(f["url"], timeout=CFG.http_timeout,
                      headers={"User-Agent": "Mozilla/5.0 (compatible; " + CFG.agente + ")"})
            r.raise_for_status()
        except Exception as e:                                   # una fuente caída no detiene el resto
            log.warning("fuente %s no respondió: %s", f["nombre"], e)
            continue
        for c in parsear(r.content, f["nombre"]):
            k = url_clave(c["url"])
            if k in vistos or _fecha(c["fechaPub"]) < desde or not pertinente(c, filtro):
                continue
            vistos.add(k)
            out.append(c)
    out.sort(key=lambda c: c["fechaPub"], reverse=True)
    return out
