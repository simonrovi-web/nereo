"""Pieza 5 · bandeja de revisión, aprobación y poda del feed.

data/bandeja.json guarda:
- `pendientes`: candidatos ya redactados que esperan una decisión humana.
- `vistos`: huellas de notas ya procesadas (pertinentes o no), para no volver a
  gastar el modelo en ellas.
- `historial`: las últimas decisiones, para la bitácora.

Un candidato se publica solo en data/recientes.json (panel «ÚLTIMOS VIDEOS»)
si pasa todos los controles de `autopublicable`; el resto espera una orden
/aprobar del dueño del repo. Cualquier entrada publicada se retira con /retirar.
"""
from __future__ import annotations

import json
import logging
import re
import time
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
_VIDEO = re.compile(r"v[ií]deo|grab|film|footage|clip|c[aá]mara|camera|captad|captur|recorded|timelapse", re.I)


def autopublicable(it: dict, texto: str) -> tuple[bool, str]:
    """¿Puede publicarse sin revisión? Devuelve (sí/no, motivo si no)."""
    if it.get("motor") != "ollama":
        return False, "redactado sin modelo"
    if it.get("verificacion", {}).get("no_verificadas"):
        return False, "cifras que no aparecen en la nota"
    if it.get("rareza") == "montaje" and "desment" not in (it.get("estado") or "").lower() \
            and "falso" not in (it.get("estado") or "").lower():
        return False, "posible montaje sin desmentido atribuido"
    if not _VIDEO.search(f"{it.get('titulo', '')} {texto}"):
        return False, "la nota no menciona video ni grabación"
    if len(it.get("titulo", "")) < 20 or len(it.get("resumen", "")) < 80:
        return False, "redacción demasiado breve"
    return True, ""


_VACIAS = set("""de la el los las un una unos unas y o en del al por para con sin sobre que se su sus
lo como mas más es son fue tras ante entre desde hasta según segun ee uu""".split())


def _palabras(t: str) -> set[str]:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return {w for w in re.findall(r"[a-z0-9]{3,}", t) if w not in _VACIAS}


def _raices(t: str) -> set[str]:
    """Palabras significativas en singular aproximado («fenómenos» → «fenomeno»)."""
    return {re.sub(r"(es|s)$", "", w) if len(w) > 4 else w for w in _palabras(t)}


def resuelto(it: dict) -> bool:
    """¿La entrada trae una explicación o un desmentido (en el título o en el estado)?"""
    return bool(_RESUELTO.search(f"{it.get('titulo', '')} {it.get('estado', '')}"))


def _lugar_principal(it: dict) -> set[str]:
    from .geo import GENERICOS, _plano
    primera = (it.get("lugar") or "").split(",")[0]
    return {w for w in re.findall(r"[a-z0-9]{3,}", _plano(primera)) if w not in GENERICOS | _VACIAS}


def duplicado(it: dict, otros: list[dict], ahora: datetime, dias: int = 10) -> dict | None:
    """Una entrada reciente que cuenta el mismo caso, o None.

    Varios medios replican la misma noticia con titulares distintos. Se compara
    título, lugar y resumen: si al menos la mitad de las palabras significativas
    del texto más corto están en el otro, o los títulos comparten el 45 %, se
    trata como el mismo caso. También es el mismo caso la nota de seguimiento
    que explica un avistamiento: mismo lugar, menos de 4 días de diferencia y
    solo una de las dos trae explicación.
    """
    lim = (ahora - timedelta(days=dias)).strftime(ISO)
    ta = _raices(f"{it.get('titulo', '')} {it.get('lugar', '')}")
    a = ta | _raices(it.get("resumen", ""))
    if len(ta) < 3:
        return None
    la = _lugar_principal(it)
    for o in otros:
        if o.get("id") == it.get("id") or str(o.get("fechaPub", "")) < lim:
            continue
        tb = _raices(f"{o.get('titulo', '')} {o.get('lugar', '')}")
        b = tb | _raices(o.get("resumen", ""))
        if tb and len(ta & tb) / len(ta | tb) >= 0.45:
            return o
        if min(len(a), len(b)) >= 8 and len(a & b) / min(len(a), len(b)) >= 0.5:
            return o
        if la and la == _lugar_principal(o) and resuelto(it) != resuelto(o):
            try:
                d = abs((datetime.fromisoformat(str(it.get("fechaPub")).replace("Z", "+00:00"))
                         - datetime.fromisoformat(str(o.get("fechaPub")).replace("Z", "+00:00"))).days)
            except ValueError:
                d = 99
            if d <= 3:
                return o
    return None


def _publicar(feed: dict, nuevos: list[dict], ahora: datetime):
    ids = {i["id"] for i in nuevos}
    feed["items"] = [x for x in feed["items"] if x.get("id") not in ids] + nuevos
    feed["items"].sort(key=lambda x: str(x.get("fechaPub", "")), reverse=True)
    feed["items"] = feed["items"][:CFG.max_feed]
    feed["alertas"] = oleadas.fusionar(feed["alertas"], oleadas.detectar(feed["items"], ahora), ahora)
    feed["generado"] = ahora.strftime(ISO)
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


_RESUELTO = re.compile(r"explicad|(?<!no )identificad|desmentid|falso", re.I)
SUFIJO = " · redacción automática"


def sanear(feed: dict, bandeja: dict, geo, ahora: datetime) -> dict:
    """Vuelve a aplicar los controles actuales a lo que ya publicó o dejó en espera la búsqueda.

    Así una mejora de los controles corrige también las entradas anteriores sin
    tocar los datos a mano: estado que describa la verificación, coordenadas
    recalculadas con las reglas vigentes y un solo registro por caso. Entre dos
    entradas del mismo caso se queda la que trae una explicación o un desmentido
    y, si ninguna, la más antigua. Solo toca entradas con por == "vigilancia-ia".
    """
    cambios = {"estado": 0, "coordenadas": 0, "retiradas": []}

    def _revisar(it: dict, sufijo: str):
        base = (it.get("estado") or "").replace(SUFIJO, "")
        nuevo = criba.estado_valido(base, it.get("titulo", "")) + sufijo
        if nuevo != it.get("estado"):
            it["estado"] = nuevo
            cambios["estado"] += 1
        lat, lon = geo(it.get("lugar", "")) if it.get("lugar") else (None, None)
        if (lat, lon) != (it.get("lat"), it.get("lon")):
            it["lat"], it["lon"] = lat, lon
            cambios["coordenadas"] += 1

    for it in feed["items"]:
        if it.get("por") == "vigilancia-ia":
            _revisar(it, SUFIJO)
    for it in bandeja["pendientes"]:
        _revisar(it, "")

    auto = sorted((i for i in feed["items"] if i.get("por") == "vigilancia-ia"),
                  key=lambda x: str(x.get("fechaPub", "")))
    quedan: list[dict] = []
    for it in auto:
        gemelo = next((o for o in quedan if duplicado(it, [o], ahora, dias=60)), None)
        if gemelo is None:
            quedan.append(it)
            continue
        sale = gemelo if resuelto(it) and not resuelto(gemelo) else it
        if sale is gemelo:
            quedan[quedan.index(gemelo)] = it
        cambios["retiradas"].append(sale["id"])
        bandeja["historial"].append({"id": sale["id"], "decision": "retirada (duplicado)",
                                     "cuando": ahora.strftime(ISO)})
    if cambios["retiradas"]:
        feed["items"] = [i for i in feed["items"] if i.get("id") not in cambios["retiradas"]]
    if any((cambios["estado"], cambios["coordenadas"], cambios["retiradas"])):
        _publicar(feed, [], ahora)
    return cambios


def buscar(sesion=None, usar_modelo: bool | None = None, ahora: datetime | None = None,
           bandeja_p: Path | None = None, feed_p: Path | None = None, geo=None, cal=None,
           autopublicar: bool | None = None) -> dict:
    """Recolecta, criba y redacta; publica lo que pasa los controles y deja el resto en la bandeja."""
    from . import descarte as _desc
    from .geo import Geocodificador
    ahora = ahora or _ahora()
    bandeja, feed = leer_bandeja(bandeja_p), leer_feed(feed_p)
    geo = geo or Geocodificador(sesion)
    saneo = sanear(feed, bandeja, geo, ahora)
    notas, errores = ingesta.recolectar(sesion, ahora)
    nuevas = [n for n in notas if not _ya_conocida(n, feed, bandeja)]
    elegidas = criba.preseleccionar(nuevas)
    if usar_modelo is None:
        usar_modelo = criba.ollama_disponible()
    cal = cal if cal is not None else (_desc.calendarios(ahora.date()) if elegidas else None)

    autopublicar = CFG.autopublicar if autopublicar is None else autopublicar
    agregadas, publicadas, rechazadas, reemplazos = [], [], 0, []
    hoy = ahora.strftime("%Y-%m-%d")
    # Se recuerda lo que no pasó la criba previa y lo que el modelo revisó. Lo
    # que quedó fuera por tope o por tiempo no se marca: entra en la próxima.
    ids_elegidas = {n["clave"] for n in elegidas}
    for n in nuevas:
        if n["clave"] not in ids_elegidas and criba.puntaje(n) < 2:
            bandeja["vistos"][n["clave"]] = hoy
    inicio, pendientes_tiempo = time.monotonic(), 0
    for n in elegidas:
        if time.monotonic() - inicio > CFG.minutos_modelo * 60:
            pendientes_tiempo += 1                      # se acabó el presupuesto: queda para la próxima
            continue
        bandeja["vistos"][n["clave"]] = hoy
        texto = ingesta.leer_articulo(n, sesion)
        red = criba.redactar(n, texto, usar_modelo)
        if not red.get("pertinente") or not red.get("titulo"):
            rechazadas += 1
            continue
        lat, lon = geo(red.get("lugar", "")) if red.get("lugar") else (None, None)
        desc = _desc.revisar(cal, red.get("fechaEvento"), None, lat, lon, red.get("rareza") or None) if cal \
            else {"descarte": [], "descarteRevisado": False}
        it = entrada(n, red, lat, lon, desc, ahora)
        if any(x["id"] == it["id"] for x in bandeja["pendientes"] + feed["items"] + publicadas):
            continue
        ok, motivo = autopublicable(it, texto) if autopublicar else (False, "publicación automática apagada")
        gemelo = duplicado(it, feed["items"] + publicadas + bandeja["pendientes"], ahora)
        if ok and gemelo:
            publicado = any(gemelo is x for x in feed["items"] + publicadas)
            if publicado and resuelto(it) and not resuelto(gemelo):
                reemplazos.append(gemelo["id"])       # la nota que explica el caso reemplaza a la anterior
            else:
                ok, motivo = False, f"posible duplicado de «{gemelo.get('titulo', '')}»"
        if ok and len(publicadas) < CFG.max_auto:
            it["aprobado"] = "automático"
            it["estado"] = it["estado"] + " · redacción automática"
            publicadas.append(it)
            bandeja["historial"].append({"id": it["id"], "decision": "publicada automáticamente",
                                         "cuando": ahora.strftime(ISO)})
        else:
            it["espera"] = motivo or "tope de publicaciones automáticas por ejecución"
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
    if reemplazos:
        feed["items"] = [i for i in feed["items"] if i.get("id") not in reemplazos]
        publicadas = [i for i in publicadas if i["id"] not in reemplazos]
        for i in reemplazos:
            bandeja["historial"].append({"id": i, "decision": "reemplazada por una nota que la explica",
                                         "cuando": ahora.strftime(ISO)})
        _escribir(bandeja_p or CFG.bandeja, bandeja)
    if publicadas:
        _publicar(feed, publicadas, ahora)
    if publicadas or reemplazos or any((saneo["estado"], saneo["coordenadas"], saneo["retiradas"])):
        _escribir(feed_p or CFG.recientes, feed)
    try:
        geo.guardar()
    except Exception:                                    # noqa: BLE001
        pass
    return {"notas": len(notas), "nuevas": len(nuevas), "al_modelo": len(elegidas), "agregadas": agregadas,
            "publicadas": [{"id": i["id"], "titulo": i["titulo"], "url": i["url"]} for i in publicadas],
            "rechazadas": rechazadas, "sin_tiempo": pendientes_tiempo, "saneo": saneo, "reemplazos": reemplazos, "caducadas": caducadas, "errores": errores,
            "motor": "ollama" if usar_modelo else "plantilla"}


# ─────────────────────────────────────────────────────────────── decidir
def interpretar_comentario(texto: str) -> list[tuple[str, list[str]]]:
    """Órdenes '/aprobar id1 id2', '/aprobar todo', '/descartar id', '/retirar id' (una por línea)."""
    out = []
    for linea in (texto or "").splitlines():
        m = re.match(r"\s*/(aprobar|descartar|retirar)\b(.*)", linea, re.I)
        if m:
            ids = re.findall(r"[a-z0-9][a-z0-9-]{2,80}", m.group(2).lower().replace("`", " "))
            out.append((m.group(1).lower(), ids))
    return out


def decidir(orden: str, ids: list[str], ahora: datetime | None = None,
            bandeja_p: Path | None = None, feed_p: Path | None = None) -> dict:
    ahora = ahora or _ahora()
    bandeja, feed = leer_bandeja(bandeja_p), leer_feed(feed_p)
    if orden == "retirar":                          # quita del visor entradas ya publicadas
        quitar = [i for i in ids if any(x.get("id") == i for x in feed["items"])]
        feed["items"] = [x for x in feed["items"] if x.get("id") not in quitar]
        for i in quitar:
            bandeja["historial"].append({"id": i, "decision": "retirada", "cuando": ahora.strftime(ISO)})
        if quitar:
            feed["alertas"] = oleadas.fusionar(feed["alertas"], oleadas.detectar(feed["items"], ahora), ahora)
            feed["generado"] = ahora.strftime(ISO)
            _escribir(feed_p or CFG.recientes, feed)
        _escribir(bandeja_p or CFG.bandeja, bandeja)
        return {"orden": orden, "aplicados": quitar, "desconocidos": [i for i in ids if i not in quitar],
                "quedan": len(bandeja["pendientes"])}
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
        _publicar(feed, [], ahora)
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
           "La IA publica sola en «ÚLTIMOS VIDEOS» los casos que pasan todos los controles; aquí quedan los dudosos. "
           "Para publicarlos, comenta `/aprobar id1 id2` (o `/aprobar todo`); para quitarlos, `/descartar id1`. "
           "Para retirar del visor algo ya publicado, `/retirar id`. Solo cuentan los comentarios del dueño del repositorio.",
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
             f"Motor: {it.get('motor')}" + (f" ({it['modelo']})" if it.get("modelo") else "")
             + (f" · En espera porque: {it['espera']}" if it.get("espera") else ""),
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
