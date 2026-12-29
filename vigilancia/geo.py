"""Geocodificación aproximada (Nominatim de OpenStreetMap) y distancias.

Nominatim pide como máximo una petición por segundo y un User-Agent propio. Las
respuestas se cachean en data/descarte/geocache.json para no repetir consultas.
Las coordenadas que salen de aquí son las de la localidad nombrada, no las del
punto exacto del avistamiento: cada entrada lo dice.

Dos controles evitan poner un punto en el lugar equivocado:
- coherencia: cada parte del lugar («San Martín, Mendoza») tiene que aparecer
  en el nombre completo que devuelve Nominatim; así «San Martín, Mendoza» no
  cae en la región peruana de San Martín;
- precisión: solo se aceptan resultados entre departamento y localidad
  (place_rank de 12 a 20). El centro de un país o de un estado no dice dónde
  ocurrió nada, y una calle o un barrio con el mismo nombre es un falso
  positivo («Pacífico» devolvía un barrio de Madrid);
- ambigüedad: el lugar tiene que traer al menos dos partes («localidad,
  región o país»). Un nombre suelto como «Washington» o «San Martín» es
  demasiado ambiguo y se deja sin coordenadas.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
import unicodedata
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


GENERICOS = set("""departamento provincia region condado estado ciudad municipio distrito comuna
localidad pueblo zona area norte este oeste centro cerca costa island isla county state city
district province region republic republica del las los the""".split())
RANGO_MIN, RANGO_MAX = 12, 20        # de departamento a localidad; nada de países, estados ni calles


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def coherente(lugar: str, nombre: str) -> bool:
    """¿Cada parte del lugar tiene al menos una palabra significativa en el nombre devuelto?"""
    n = _plano(nombre)
    partes = [p for p in (lugar or "").split(",") if p.strip()]
    vistas = 0
    for p in partes:
        toks = [w for w in re.findall(r"[a-z0-9]{3,}", _plano(p)) if w not in GENERICOS]
        if not toks:
            continue
        vistas += 1
        if not any(re.search(rf"\b{re.escape(w)}", n) for w in toks):
            return False
    return vistas > 0


def _partes(lugar: str) -> list[str]:
    return [p for p in (lugar or "").split(",")
            if [w for w in re.findall(r"[a-z0-9]{3,}", _plano(p)) if w not in GENERICOS]]


def elegir(lugar: str, resultados: list[dict]) -> dict | None:
    if len(_partes(lugar)) < 2:
        return None
    for r in resultados or []:
        try:
            rango = int(r.get("place_rank", 0))
        except (TypeError, ValueError):
            rango = 0
        if RANGO_MIN <= rango <= RANGO_MAX and coherente(lugar, r.get("display_name", "")):
            return {"lat": round(float(r["lat"]), 4), "lon": round(float(r["lon"]), 4),
                    "nombre": r.get("display_name", "")[:160]}
    return None


class Geocodificador:
    def __init__(self, sesion=None, cache: Path | None = None):
        self.cache_path = cache or CFG.geocache
        try:
            crudo = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            crudo = {}
        # las entradas antiguas eran [lat, lon] sin controles: se descartan
        self.cache = {k: v for k, v in crudo.items() if v is None or isinstance(v, dict)}
        self.sesion = sesion
        self._ultima = 0.0

    def __call__(self, lugar: str) -> tuple[float | None, float | None]:
        lugar = (lugar or "").strip()
        if len(lugar) < 3:
            return None, None
        k = lugar.lower()
        if len(_partes(lugar)) < 2:
            return None, None
        if k in self.cache:
            v = self.cache[k]
            return (v["lat"], v["lon"]) if v else (None, None)
        try:
            if self.sesion is None:
                import requests
                self.sesion = requests.Session()
                self.sesion.headers["User-Agent"] = CFG.agente
            espera = 1.1 - (time.monotonic() - self._ultima)
            if espera > 0:
                time.sleep(espera)
            r = self.sesion.get(CFG.nominatim, params={"q": lugar, "format": "jsonv2", "limit": 5,
                                                       "accept-language": "es"}, timeout=CFG.http_timeout)
            self._ultima = time.monotonic()
            r.raise_for_status()
            v = elegir(lugar, r.json())
        except Exception as e:                            # noqa: BLE001 — sin coordenadas, no es fatal
            log.info("geocodificación fallida para %r: %s", lugar, e)
            return None, None
        self.cache[k] = v
        return (v["lat"], v["lon"]) if v else (None, None)

    def guardar(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=1, sort_keys=True),
                                   encoding="utf-8")
