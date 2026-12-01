"""Geocodificación con Nominatim (OpenStreetMap, datos abiertos).

La política de uso pide como mucho una petición por segundo, un User-Agent que
identifique la aplicación y guardar en caché los resultados. Todo eso se cumple:
la caché vive en data/descarte/geocache.json y se versiona con el repo.

Ante la duda, sin coordenada: un caso que solo dice el país no se pinta en el
centro geográfico de ese país, y un resultado que cae en otro país que el que
dice el artículo se descarta.
"""
from __future__ import annotations

import json
import logging
import time

from .config import CFG
from .fuentes import sin_tildes

log = logging.getLogger(__name__)
_ultima = [0.0]

# resultados demasiado gruesos para ubicar un avistamiento
GRUESOS = {"continent", "country", "country_code"}


def _cache() -> dict:
    try:
        return json.loads(CFG.geocache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def guardar_cache(c: dict) -> None:
    CFG.geocache.parent.mkdir(parents=True, exist_ok=True)
    CFG.geocache.write_text(json.dumps(c, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="\n")


def _n(s: str) -> str:
    return sin_tildes(s or "").lower().strip()


def aceptable(res: dict, pais: str) -> bool:
    """¿Sirve este resultado de Nominatim? Función pura, para poder probarla."""
    if (res.get("addresstype") or res.get("type")) in GRUESOS:
        return False
    pais_res = _n((res.get("address") or {}).get("country", ""))
    return not (pais and pais_res and _n(pais) not in pais_res and pais_res not in _n(pais))


def _buscar(consulta: str, pais: str, cache: dict, sesion=None):
    clave = (consulta.strip() + " | " + pais.strip()).lower()
    if clave in cache:
        return cache[clave], True
    import requests
    s = sesion or requests
    espera = 1.1 - (time.monotonic() - _ultima[0])
    if espera > 0:
        time.sleep(espera)
    try:
        r = s.get(CFG.nominatim, params={"q": consulta, "format": "jsonv2", "addressdetails": 1, "limit": 1,
                                         "accept-language": "es"},
                  headers={"User-Agent": CFG.agente}, timeout=CFG.http_timeout)
        _ultima[0] = time.monotonic()
        r.raise_for_status()
        res = r.json()
    except Exception as e:
        log.warning("Nominatim falló para %r: %s", consulta, e)
        return None, False                # un fallo de red no se cachea: se reintenta la próxima vez
    v = [round(float(res[0]["lat"]), 2), round(float(res[0]["lon"]), 2)] if res and aceptable(res[0], pais) else None
    cache[clave] = v
    return v, True


def ubicar(lugar: str, pais: str, cache: dict, alternativa: str = "", sesion=None) -> tuple[float, float] | None:
    """Lugar en español ('Ciudad, Región, País') → (lat, lon) con 2 decimales, o None.

    Si no se encuentra, prueba con el lugar tal como lo escribió el artículo."""
    if not lugar or _n(lugar) == _n(pais):
        return None
    for consulta in dict.fromkeys(x for x in (lugar, alternativa) if x and _n(x) != _n(pais)):
        v, _ = _buscar(consulta, pais, cache, sesion)
        if v:
            return tuple(v)
    return None
