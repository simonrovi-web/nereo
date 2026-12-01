"""Geocodificación con Nominatim (OpenStreetMap, datos abiertos).

La política de uso pide como mucho una petición por segundo, un User-Agent que
identifique la aplicación y guardar en caché los resultados. Todo eso se cumple:
la caché vive en data/descarte/geocache.json y se versiona con el repo.
"""
from __future__ import annotations

import json
import logging
import time

from .config import CFG

log = logging.getLogger(__name__)
_ultima = [0.0]


def _cache() -> dict:
    try:
        return json.loads(CFG.geocache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def guardar_cache(c: dict) -> None:
    CFG.geocache.parent.mkdir(parents=True, exist_ok=True)
    CFG.geocache.write_text(json.dumps(c, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="\n")


def ubicar(consulta: str, cache: dict, sesion=None) -> tuple[float, float] | None:
    """'Ciudad, Región, País' → (lat, lon) con 2 decimales (~1 km), o None."""
    clave = (consulta or "").strip().lower()
    if not clave:
        return None
    if clave in cache:
        v = cache[clave]
        return tuple(v) if v else None
    import requests
    s = sesion or requests
    espera = 1.1 - (time.monotonic() - _ultima[0])
    if espera > 0:
        time.sleep(espera)
    try:
        r = s.get(CFG.nominatim, params={"q": consulta, "format": "json", "limit": 1, "accept-language": "es"},
                  headers={"User-Agent": CFG.agente}, timeout=CFG.http_timeout)
        _ultima[0] = time.monotonic()
        r.raise_for_status()
        res = r.json()
    except Exception as e:
        log.warning("Nominatim falló para %r: %s", consulta, e)
        return None                       # no se cachea un fallo de red: se reintenta la próxima vez
    v = [round(float(res[0]["lat"]), 2), round(float(res[0]["lon"]), 2)] if res else None
    cache[clave] = v
    return tuple(v) if v else None
