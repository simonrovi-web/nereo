"""Pieza 4 · oleadas: concentraciones de registros del feed en poco tiempo y espacio.

Regla determinista y explicable: al menos CFG.oleada_min entradas con
coordenadas, a menos de CFG.oleada_km del centro del grupo y dentro de
CFG.oleada_horas. Una oleada no es un hallazgo: es una invitación a revisar el
descarte, que suele tener una causa común.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

from .config import CFG
from .geo import distancia_km


def _momento(it: dict) -> datetime | None:
    for campo in ("fechaEvento", "fechaPub"):
        s = (it.get(campo) or "").strip()
        if not s:
            continue
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00")) if "T" in s else \
                datetime.fromisoformat(s[:10] + "T12:00:00+00:00")
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _slug(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40]


def detectar(items: list[dict], ahora: datetime | None = None, dias: int = 7) -> list[dict]:
    ahora = ahora or datetime.now(timezone.utc)
    pts = []
    for it in items:
        m = _momento(it)
        if m and isinstance(it.get("lat"), (int, float)) and isinstance(it.get("lon"), (int, float)) \
                and ahora - timedelta(days=dias) <= m <= ahora + timedelta(hours=12):
            pts.append((m, it))
    pts.sort(key=lambda x: x[0])
    usados, out = set(), []
    for m, it in pts:
        if it["id"] in usados:
            continue
        grupo = [(m2, o) for m2, o in pts
                 if o["id"] not in usados and abs((m2 - m).total_seconds()) <= CFG.oleada_horas * 3600
                 and distancia_km(it["lat"], it["lon"], o["lat"], o["lon"]) <= CFG.oleada_km]
        if len(grupo) < CFG.oleada_min:
            continue
        usados |= {o["id"] for _, o in grupo}
        ms = [g[0] for g in grupo]
        horas = max(1, round((max(ms) - min(ms)).total_seconds() / 3600))
        tipos = sorted({d["tipo"] for _, o in grupo for d in (o.get("descarte") or []) if d.get("tipo")})
        lat = round(sum(o["lat"] for _, o in grupo) / len(grupo), 3)
        lon = round(sum(o["lon"] for _, o in grupo) / len(grupo), 3)
        lugar = it.get("lugar") or "zona sin nombre"
        out.append({
            "id": f"oleada-{_slug(lugar)}-{min(ms):%Y%m%d}",
            "lugar": lugar, "n": len(grupo), "km": CFG.oleada_km, "ventana": f"{horas} h",
            "lat": lat, "lon": lon, "creado": max(ms).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "resumen": f"{len(grupo)} registros del feed a menos de {int(CFG.oleada_km)} km entre sí en {horas} h: "
                       + "; ".join(o["titulo"] for _, o in grupo[:5]),
            "descarte": [{"tipo": t, "detalle": "Coincidencia anotada en al menos uno de los registros del grupo.",
                          "fuente": ""} for t in tipos],
            "descarteRevisado": any(o.get("descarteRevisado") for _, o in grupo),
            "ids": [o["id"] for _, o in grupo], "por": "vigilancia-ia",
        })
    return out


def fusionar(previas: list[dict], nuevas: list[dict], ahora: datetime | None = None, dias: int = 30) -> list[dict]:
    """Conserva las alertas recientes de otras fuentes y reemplaza las propias por las recalculadas."""
    ahora = ahora or datetime.now(timezone.utc)
    lim = (ahora - timedelta(days=dias)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids = {a["id"] for a in nuevas}
    keep = [a for a in previas if a.get("por") != "vigilancia-ia" and a.get("id") not in ids
            and str(a.get("creado", "")) >= lim]
    return sorted(keep + nuevas, key=lambda a: str(a.get("creado", "")), reverse=True)
