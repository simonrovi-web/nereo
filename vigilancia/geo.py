"""Geocodificación aproximada (Nominatim de OpenStreetMap) y distancias.

Nominatim pide como máximo una petición por segundo y un User-Agent propio. Las
respuestas se cachean en data/descarte/geocache.json para no repetir consultas.
Las coordenadas que salen de aquí son las de la localidad nombrada, no las del
punto exacto del avistamiento: cada entrada lo dice.
"""
from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path

from .config import CFG

log = logging.getLogger(__name__)


def distancia_km(lat1, lon1, lat2, lon2) -> float:
    p = math.radians
    a = math.sin(p(lat2 - lat1) / 2) ** 2 + math.cos(p(lat1)) * math.cos(p(lat2)) * math.sin(p(lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def en_zona(item: dict, zonas: list[dict]) -> dict | None:
    """La primera zona de vigilancia {n, km, lat, lon} que contiene la entrada, o None."""
    la, lo = item.get("lat"), item.get("lon")
    if not isinstance(la, (int, float)) or not isinstance(lo, (int, float)):
        return None
    for z in zonas or []:
        if isinstance(z.get("lat"), (int, float)) and isinstance(z.get("lon"), (int, float)) \
                and distancia_km(la, lo, z["lat"], z["lon"]) <= float(z.get("km", 0)):
            return z
    return None


class Geocodificador:
    def __init__(self, sesion=None, cache: Path | None = None):
        self.cache_path = cache or CFG.geocache
        try:
            self.cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.cache = {}
        self.sesion = sesion
        self._ultima = 0.0

    def __call__(self, lugar: str) -> tuple[float | None, float | None]:
        lugar = (lugar or "").strip()
        if len(lugar) < 3:
            return None, None
        k = lugar.lower()
        if k in self.cache:
            v = self.cache[k]
            return (v[0], v[1]) if v else (None, None)
        try:
            if self.sesion is None:
                import requests
                self.sesion = requests.Session()
                self.sesion.headers["User-Agent"] = CFG.agente
            espera = 1.1 - (time.monotonic() - self._ultima)
            if espera > 0:
                time.sleep(espera)
            r = self.sesion.get(CFG.nominatim, params={"q": lugar, "format": "json", "limit": 1,
                                                       "accept-language": "es"}, timeout=CFG.http_timeout)
            self._ultima = time.monotonic()
            r.raise_for_status()
            res = r.json()
            v = [round(float(res[0]["lat"]), 4), round(float(res[0]["lon"]), 4)] if res else None
        except Exception as e:                            # noqa: BLE001 — sin coordenadas, no es fatal
            log.info("geocodificación fallida para %r: %s", lugar, e)
            return None, None
        self.cache[k] = v
        return (v[0], v[1]) if v else (None, None)

    def guardar(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=1, sort_keys=True),
                                   encoding="utf-8")
