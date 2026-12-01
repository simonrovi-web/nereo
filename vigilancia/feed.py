"""Pieza 5 · fusión con data/recientes.json, poda y duplicados.

Todo aquí es puro salvo leer y escribir el archivo, para poder probarlo sin red.
Las entradas automáticas llevan "por": "auto"; las que hizo una persona o la
tarea de Claude no se modifican nunca.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from .config import CFG
from .fuentes import sin_tildes, url_clave


def _titulo_clave(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", sin_tildes(t).lower())


def es_duplicado(cand: dict, items: list[dict], umbral: float = 0.72) -> bool:
    """Mismo artículo (URL canónica, también entre los enlaces) o título casi igual."""
    k = url_clave(cand["url"])
    t = _titulo_clave(cand["titulo"])
    for it in items:
        urls = [it.get("url") or ""] + [e[1] for e in it.get("enlaces", []) if len(e) > 1]
        if any(u and url_clave(u) == k for u in urls):
            return True
        if t and SequenceMatcher(None, t, _titulo_clave(it.get("titulo", ""))).ratio() >= umbral:
            return True
    return False


def recientes(items: list[dict], ahora: datetime, dias: int = 14, maximo: int = 40) -> list[dict]:
    """Las entradas publicadas en los últimos `dias`, de la más nueva a la más vieja."""
    desde = (ahora - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = [it for it in items if str(it.get("fechaPub", "")) >= desde and it.get("titulo")]
    return sorted(r, key=lambda it: it["fechaPub"], reverse=True)[:maximo]


def _dia(it: dict):
    f = str(it.get("fechaEvento") or it.get("fechaPub") or "")[:10]
    try:
        return datetime.fromisoformat(f).date()
    except ValueError:
        return None


def parecidos(nueva: dict, pais: str, otros: list[dict], dias: int = 3, maximo: int = 6) -> list[dict]:
    """Entradas que podrían contar el mismo hecho que `nueva`: mismo país (o sin lugar) y fechas a
    `dias` o menos. Solo a estas se les hace la pregunta de sí o no al modelo. Función pura."""
    d0, p = _dia(nueva), sin_tildes(pais).lower()
    out = []
    for o in otros:
        d1 = _dia(o)
        if d0 is None or d1 is None or abs((d0 - d1).days) > dias:
            continue
        lugar = sin_tildes(o.get("lugar", "")).lower()
        if p and lugar and lugar not in ("no declarado", "varios paises") and p not in lugar:
            continue
        out.append(o)
    return out[:maximo]


def slug(texto: str, fecha: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", sin_tildes(texto).lower()).strip("-")
    return "auto-" + "-".join(s.split("-")[:6]) + "-" + fecha[:10].replace("-", "")


def entrada(cand: dict, campos: dict, coord, desc: dict, ahora: datetime) -> dict:
    it = {
        "id": slug(campos["titulo"], cand["fechaPub"]),
        "titulo": campos["titulo"], "resumen": campos["resumen"],
        "fechaEvento": campos["fechaEvento"], "fechaPub": cand["fechaPub"],
        "lugar": campos["lugar"] or campos.get("pais", "") or "No declarado",
        "lat": coord[0] if coord else None, "lon": coord[1] if coord else None,
        "fuente": cand["fuente"], "url": cand["url"],
        "clase": campos["clase"], "estado": campos["estado"], "enlaces": [],
        "agua": campos["agua"],
        "creado": ahora.strftime("%Y-%m-%dT%H:%M:%SZ"), "por": "auto",
        "descarte": desc.get("descarte", []), "descarteRevisado": desc.get("descarteRevisado", False),
    }
    if campos.get("rareza"):
        it["rareza"] = campos["rareza"]
    return dict(sorted(it.items()))


def leer() -> dict:
    return json.loads(CFG.feed.read_text(encoding="utf-8"))


def fusionar(feed: dict, nuevas: list[dict], ahora: datetime | None = None) -> tuple[dict, int]:
    """Agrega las nuevas que no estén ya, ordena, poda y sella la fecha. Devuelve (feed, agregadas)."""
    ahora = ahora or datetime.now(timezone.utc)
    items = list(feed.get("items", []))
    ids = {it.get("id") for it in items}
    agregadas = 0
    for n in nuevas:
        if n["id"] in ids or es_duplicado(n, items):
            continue
        items.append(n)
        ids.add(n["id"])
        agregadas += 1
    items.sort(key=lambda it: str(it.get("fechaPub", "")), reverse=True)
    # la poda empieza por las automáticas más antiguas; las manuales se tocan solo si no queda otra
    while len(items) > CFG.max_items:
        autos = [i for i, it in enumerate(items) if it.get("por") == "auto"]
        items.pop(autos[-1] if autos else len(items) - 1)
    out = dict(feed)
    out["items"] = items
    if agregadas:
        out["generado"] = ahora.strftime("%Y-%m-%dT%H:%M:%SZ")
    return out, agregadas


def escribir(feed: dict) -> None:
    # mismo formato que deja la tarea de Claude (sangría de 1, sin salto final), para que los diffs sean limpios
    CFG.feed.write_text(json.dumps(feed, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
