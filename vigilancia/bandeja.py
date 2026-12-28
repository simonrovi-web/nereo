"""Pieza 5 · bandeja de revisión, aprobación y poda del feed.

data/bandeja.json guarda:
- `pendientes`: candidatos ya redactados que esperan una decisión humana.
- `vistos`: huellas de notas ya procesadas (pertinentes o no), para no volver a
  gastar el modelo en ellas.
- `historial`: las últimas decisiones, para la bitácora.

Nada pasa a data/recientes.json sin una orden /aprobar del dueño del repo.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import criba, ingesta, oleadas
from .config import CFG

log = logging.getLogger(__name__)
ISO = "%Y-%m-%dT%H:%M:%SZ"


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _leer(p: Path, defecto: dict) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return json.loads(json.dumps(defecto))


def _escribir(p: Path, d: dict):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def leer_bandeja(p: Path | None = None) -> dict:
    b = _leer(p or CFG.bandeja, {"pendientes": [], "vistos": {}, "historial": []})
    b.setdefault("pendientes", []); b.setdefault("vistos", {}); b.setdefault("historial", [])
    return b


def leer_feed(p: Path | None = None) -> dict:
    f = _leer(p or CFG.recientes, {"items": [], "zonas": [], "alertas": []})
    f.setdefault("items", []); f.setdefault("zonas", []); f.setdefault("alertas", [])
    return f


def slug(t: str, n: int = 50) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:n].strip("-")


def _ya_conocida(nota: dict, feed: dict, bandeja: dict) -> bool:
    if nota["clave"] in bandeja["vistos"]:
        return True
    urls = {i.get("url") for i in feed["items"]} | {i.get("url") for i in bandeja["pendientes"]}
    for i in feed["items"]:
        urls |= {e[1] for e in i.get("enlaces", []) if isinstance(e, (list, tuple)) and len(e) > 1}
    claves = {ingesta.clave(i.get("titulo", "")) for i in bandeja["pendientes"]}
    return nota["url"] in urls or nota["clave"] in claves


# ─────────────────────────────────────────────────────────────── buscar
def entrada(nota: dict, red: dict, lat, lon, desc: dict, ahora: datetime) -> dict:
    """Arma una entrada con el esquema del feed a partir de la nota y su redacción."""
    fpub = nota.get("fechaPub") or ahora.strftime(ISO)
    it = {
        "id": f"{slug(red['titulo'])}-{fpub[:10].replace('-', '')}",
        "titulo": red["titulo"].strip(), "resumen": red["resumen"].strip(),
        "lugar": red.get("lugar", "").strip() or "no declarado",
        "fechaEvento": red.get("fechaEvento", ""), "fechaPub": fpub, "creado": ahora.strftime(ISO),
        "clase": red["clase"], "estado": red["estado"], "agua": bool(red.get("agua")),
        "fuente": nota.get("fuente") or "medio no identificado por el agregador",
        "url": nota["url"], "enlaces": [[f"{nota['titulo']} ({nota.get('fuente') or 'nota original'})", nota["url"]]],
        "lat": lat, "lon": lon,
        "descarte": desc.get("descarte", []), "descarteRevisado": bool(desc.get("descarteRevisado")),
        "por": "vigilancia-ia", "motor": red["motor"], "modelo": red.get("modelo"),
        "verificacion": red["verificacion"], "motivo": red.get("motivo", ""),
        "nota_ia": ("Entrada redactada automáticamente por un modelo abierto a partir de una sola nota. "
                    "Las coordenadas, si las hay, son las de la localidad nombrada."),
    }
    if red.get("rareza"):
        it["rareza"] = red["rareza"]
    return it


def buscar(sesion=None, usar_modelo: bool | None = None, ahora: datetime | None = None,
           bandeja_p: Path | None = None, feed_p: Path | None = None, geo=None, cal=None) -> dict:
    """Recolecta, criba, redacta y deja los candidatos pertinentes en la bandeja."""
    from . import descarte as _desc
    from .geo import Geocodificador
    ahora = ahora or _ahora()
    bandeja, feed = leer_bandeja(bandeja_p), leer_feed(feed_p)
    notas, errores = ingesta.recolectar(sesion, ahora)
    nuevas = [n for n in notas if not _ya_conocida(n, feed, bandeja)]
    elegidas = criba.preseleccionar(nuevas)
    if usar_modelo is None:
        usar_modelo = criba.ollama_disponible()
    geo = geo or Geocodificador(sesion)
    cal = cal if cal is not None else (_desc.calendarios(ahora.date()) if elegidas else None)

    agregadas, rechazadas = [], 0
    hoy = ahora.strftime("%Y-%m-%d")
    for n in nuevas:                                    # todo lo visto se recuerda, pase o no
        bandeja["vistos"][n["clave"]] = hoy
    for n in elegidas:
        texto = ingesta.leer_articulo(n, sesion)
        red = criba.redactar(n, texto, usar_modelo)
        if not red.get("pertinente") or not red.get("titulo"):
            rechazadas += 1
            continue
        lat, lon = geo(red.get("lugar", "")) if red.get("lugar") else (None, None)
        desc = _desc.revisar(cal, red.get("fechaEvento"), None, lat, lon, red.get("rareza") or None) if cal \
            else {"descarte": [], "descarteRevisado": False}
        it = entrada(n, red, lat, lon, desc, ahora)
        if any(p["id"] == it["id"] for p in bandeja["pendientes"]) or any(i["id"] == it["id"] for i in feed["items"]):
            continue
        bandeja["pendientes"].append(it)
        agregadas.append(it["id"])

    # caducidad de pendientes sin revisar y poda de la memoria
    lim_p = (ahora - timedelta(days=CFG.dias_bandeja)).strftime(ISO)
    caducadas = [p["id"] for p in bandeja["pendientes"] if p.get("creado", "") < lim_p]
    bandeja["pendientes"] = [p for p in bandeja["pendientes"] if p["id"] not in caducadas]
    lim_v = (ahora - timedelta(days=CFG.dias_vistos)).strftime("%Y-%m-%d")
    bandeja["vistos"] = {k: v for k, v in bandeja["vistos"].items() if v >= lim_v}
    for i in caducadas:
        bandeja["historial"].append({"id": i, "decision": "caducada", "cuando": ahora.strftime(ISO)})
    bandeja["historial"] = bandeja["historial"][-200:]
    bandeja["generado"] = ahora.strftime(ISO)
    _escribir(bandeja_p or CFG.bandeja, bandeja)
    try:
        geo.guardar()
    except Exception:                                    # noqa: BLE001
        pass
    return {"notas": len(notas), "nuevas": len(nuevas), "al_modelo": len(elegidas), "agregadas": agregadas,
            "rechazadas": rechazadas, "caducadas": caducadas, "errores": errores,
            "motor": "ollama" if usar_modelo else "plantilla"}


# ─────────────────────────────────────────────────────────────── decidir
def interpretar_comentario(texto: str) -> list[tuple[str, list[str]]]:
    """Órdenes '/aprobar id1 id2', '/aprobar todo', '/descartar id' (una por línea)."""
    out = []
    for linea in (texto or "").splitlines():
        m = re.match(r"\s*/(aprobar|descartar)\b(.*)", linea, re.I)
        if m:
            ids = re.findall(r"[a-z0-9][a-z0-9-]{2,80}", m.group(2).lower().replace("`", " "))
            out.append((m.group(1).lower(), ids))
    return out


def decidir(orden: str, ids: list[str], ahora: datetime | None = None,
            bandeja_p: Path | None = None, feed_p: Path | None = None) -> dict:
    ahora = ahora or _ahora()
    bandeja, feed = leer_bandeja(bandeja_p), leer_feed(feed_p)
    pend = {p["id"]: p for p in bandeja["pendientes"]}
    sel = list(pend) if ids == ["todo"] or ids == ["todos"] else [i for i in ids if i in pend]
    desconocidos = [i for i in ids if i not in pend and i not in ("todo", "todos")]
    for i in sel:
        it = pend.pop(i)
        bandeja["historial"].append({"id": i, "decision": orden, "cuando": ahora.strftime(ISO)})
        if orden == "aprobar":
            it["aprobado"] = ahora.strftime(ISO)
            feed["items"] = [x for x in feed["items"] if x.get("id") != i] + [it]
    bandeja["pendientes"] = list(pend.values())
    bandeja["historial"] = bandeja["historial"][-200:]
    if orden == "aprobar" and sel:
        feed["items"].sort(key=lambda x: str(x.get("fechaPub", "")), reverse=True)
        feed["items"] = feed["items"][:CFG.max_feed]
        feed["alertas"] = oleadas.fusionar(feed["alertas"], oleadas.detectar(feed["items"], ahora), ahora)
        feed["generado"] = ahora.strftime(ISO)
        _escribir(feed_p or CFG.recientes, feed)
    _escribir(bandeja_p or CFG.bandeja, bandeja)
    return {"orden": orden, "aplicados": sel, "desconocidos": desconocidos, "quedan": len(bandeja["pendientes"])}


# ─────────────────────────────────────────────────────────────── issue
def _corta(t: str, n: int) -> str:
    t = (t or "").strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def markdown_bandeja(bandeja: dict, limite: int = 60000) -> str:
    p = sorted(bandeja["pendientes"], key=lambda x: x.get("fechaPub", ""), reverse=True)
    cab = [f"**Bandeja de revisión del feed de NEREO** · {len(p)} pendientes · actualizada {bandeja.get('generado', '')}",
           "",
           "Para publicar en el visor, comenta `/aprobar id1 id2` (o `/aprobar todo`). "
           "Para quitar de la bandeja, `/descartar id1 id2`. Solo cuentan los comentarios del dueño del repositorio.",
           "",
           "> Redacción automática con un modelo abierto a partir de una sola nota. Revisa la nota original antes "
           "de aprobar: un registro difundido no es un hecho verificado.", ""]
    if not p:
        return "\n".join(cab + ["_Sin candidatos pendientes._"])
    bloques = []
    for it in p:
        desc = ", ".join(sorted({d["tipo"] for d in it.get("descarte", [])})) or \
            ("revisado sin coincidencias" if it.get("descarteRevisado") else "sin revisar")
        nv = it.get("verificacion", {}).get("no_verificadas") or []
        b = [f"---", f"### `{it['id']}`",
             f"**{it['titulo']}**",
             f"{it['fuente']} · publicada {it['fechaPub'][:16].replace('T', ' ')} UTC · {it['clase']}"
             + (f" · {it['rareza']}" if it.get("rareza") else ""),
             f"Dónde y cuándo: {it['lugar']}" + (f" · {it['fechaEvento']}" if it.get("fechaEvento") else "")
             + ("" if it.get("lat") is not None else " · sin coordenadas"),
             f"Qué: {_corta(it['resumen'], 700)}",
             f"Estado: {it['estado']} · Descarte: {desc}",
             f"Motor: {it.get('motor')}" + (f" ({it['modelo']})" if it.get("modelo") else ""),
             ]
        if nv:
            b.append(f"⚠️ Cifras que no aparecen en la nota: {', '.join(nv)}")
        b.append(f"Nota original: {it['url']}")
        bloques.append("\n".join(b))
    cuerpo, usados = "\n".join(cab), 0
    for b in bloques:
        if len(cuerpo) + len(b) + 200 > limite:
            break
        cuerpo += "\n" + b + "\n"
        usados += 1
    if usados < len(bloques):
        cuerpo += f"\n_…y {len(bloques) - usados} candidatos más que no caben aquí (ver data/bandeja.json)._"
    return cuerpo
