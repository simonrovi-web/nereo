"""Informe semanal del feed, gratis y sin sesión de Claude.

Las cifras y la escaleta se calculan en Python a partir de data/recientes.json:
así no hay nada que el modelo pueda inventar. El modelo abierto (Ollama) solo
redacta un párrafo de DESTACADO, y cada cifra que escribe se comprueba contra
los datos; si no cuadra o el modelo no responde, el párrafo se omite.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from . import criba
from .config import CFG
from .geo import en_zona

log = logging.getLogger(__name__)
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre"]
VISOR = "https://simonrovi-web.github.io/nereo/"
TIPOS = {"lanzamiento": "lanzamiento o reentrada", "starlink": "Starlink", "meteoros": "lluvia de meteoros",
         "bolido": "bólido", "globo": "globo", "dron": "dron", "fuegos": "fuegos artificiales",
         "avion": "aeronave", "otro": "otra explicación"}


def _fecha_larga(d: datetime) -> str:
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def _rango(desde: datetime, hasta: datetime) -> str:
    if desde.year == hasta.year and desde.month == hasta.month:
        return f"{desde.day} al {hasta.day} de {MESES[hasta.month - 1]} de {hasta.year}"
    if desde.year == hasta.year:
        return f"{desde.day} de {MESES[desde.month - 1]} al {_fecha_larga(hasta)}"
    return f"{_fecha_larga(desde)} al {_fecha_larga(hasta)}"


def _n(k: int, sing: str, plur: str) -> str:
    return f"{k} {sing if k == 1 else plur}"


def _corta(t: str, n: int) -> str:
    t = (t or "").strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def semana(feed: dict, ahora: datetime) -> tuple[list[dict], list[dict]]:
    lim = (ahora - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    items = [i for i in feed.get("items", []) if str(i.get("fechaPub", "")) >= lim]
    alertas = [a for a in feed.get("alertas", []) if str(a.get("creado", "")) >= lim]
    return items, alertas


def ordenar(items: list[dict], zonas: list[dict]) -> list[dict]:
    orden = {"oficial": 0, "prensa": 1, "redes": 2}
    return sorted(items, key=lambda u: (0 if en_zona(u, zonas) else 1, orden.get(u.get("clase"), 3),
                                        -datetime.fromisoformat(str(u.get("fechaPub", "1970-01-01T00:00:00Z"))
                                                                .replace("Z", "+00:00")).timestamp()))


def cifras(items: list[dict], alertas: list[dict], zonas: list[dict]) -> dict:
    explicados = [i for i in items if "explicad" in (i.get("estado") or "").lower()]
    coinc = [i for i in items if i.get("descarte")]
    return {
        "registros": len(items),
        "oficial": sum(i.get("clase") == "oficial" for i in items),
        "prensa": sum(i.get("clase") == "prensa" for i in items),
        "redes": sum(i.get("clase") == "redes" for i in items),
        "explicados": len(explicados), "con_coincidencias": len(coinc),
        "explicados_o_coincidencias": len({i["id"] for i in explicados + coinc}),
        "en_zona": sum(1 for i in items if en_zona(i, zonas)),
        "redaccion_automatica": sum(i.get("por") == "vigilancia-ia" for i in items),
        "alertas": len(alertas),
    }


def _descarte(u: dict) -> str:
    ds = [d for d in (u.get("descarte") or []) if d.get("tipo")]
    if ds:
        return "; ".join(f"{TIPOS.get(d['tipo'], d['tipo'])}: {_corta(d.get('detalle', ''), 160)}" for d in ds[:3])
    return "revisado sin coincidencias" if u.get("descarteRevisado") else "sin revisar"


def destacado(items: list[dict], c: dict, usar_modelo: bool, sesion=None) -> str:
    """Un párrafo editorial redactado por el modelo abierto, o '' si no es fiable."""
    if not usar_modelo or not items:
        return ""
    import requests
    datos = {"cifras": c, "casos": [{"titulo": i.get("titulo"), "estado": _corta(i.get("estado", ""), 200),
                                     "clase": i.get("clase"), "lugar": i.get("lugar")} for i in items[:40]]}
    sistema = ("Eres editor de NEREO. Con la lista de casos de la semana, escribe en español un solo párrafo de "
               "3 o 4 frases con lo más relevante para el equipo editorial: qué casos merecen seguimiento porque "
               "siguen sin explicación, cuáles ya tienen explicación convencional y qué patrón se repite. Usa solo "
               "lo que dicen los datos; no inventes cifras ni nombres; nunca afirmes origen extraterrestre. "
               "Responde con el JSON pedido.")
    cuerpo = {"model": CFG.ollama_modelo, "stream": False,
              "format": {"type": "object", "properties": {"parrafo": {"type": "string"}}, "required": ["parrafo"]},
              "messages": [{"role": "system", "content": sistema},
                           {"role": "user", "content": json.dumps(datos, ensure_ascii=False)}],
              "options": {"temperature": 0.2, "num_ctx": 8192, "seed": 7}}
    try:
        r = (sesion or requests).post(f"{CFG.ollama_url}/api/chat", json=cuerpo, timeout=CFG.ollama_timeout)
        r.raise_for_status()
        p = json.loads(r.json()["message"]["content"]).get("parrafo", "").strip()
    except Exception as e:                               # noqa: BLE001
        log.warning("sin destacado: %s", e)
        return ""
    if criba.verificar({"resumen": p}, json.dumps(datos, ensure_ascii=False)):
        log.warning("destacado descartado: cifras no verificadas")
        return ""
    return p


def armar(feed: dict, ahora: datetime | None = None, usar_modelo: bool = False,
          pendientes: int = 0, sesion=None) -> tuple[str, str]:
    """Devuelve (título, cuerpo en Markdown) del informe semanal."""
    ahora = ahora or datetime.now(timezone.utc)
    zonas = feed.get("zonas", [])
    items, alertas = semana(feed, ahora)
    rango = _rango(ahora - timedelta(days=7), ahora)
    titulo = f"NEREO · informe semanal · {rango}"
    pie = ("### CIERRE\nRecordatorio editorial: un registro difundido no es un hecho verificado; "
           f"citar siempre fuente y estado.\nVisor: {VISOR}")
    if not items and not alertas:
        return titulo, (f"**NEREO · INFORME SEMANAL · {rango.upper()}**\n\nSin registros nuevos ni alertas esta semana."
                        f"\nVisor: {VISOR}")
    c = cifras(items, alertas, zonas)
    partes = [f"**NEREO · INFORME SEMANAL · {rango.upper()}**", "", "### PANORAMA",
              f"{_n(c['registros'], 'registro nuevo', 'registros nuevos')}: {c['oficial']} con material oficial, "
              f"{c['prensa']} de prensa y {c['redes']} de redes. "
              f"{_n(c['explicados'], 'figura como explicado', 'figuran como explicados')} y "
              f"{_n(c['con_coincidencias'], 'tiene', 'tienen')} coincidencias en el descarte "
              f"({c['explicados_o_coincidencias']} con una cosa o la otra). "
              f"{_n(c['en_zona'], 'en zona de vigilancia', 'en zonas de vigilancia')}."
              + (f" {c['redaccion_automatica']} los redactó la búsqueda automática con IA abierta y fueron aprobados a mano."
                 if c["redaccion_automatica"] else "")
              + (f" Quedan {pendientes} candidatos esperando revisión en la bandeja." if pendientes else "")]
    p = destacado(ordenar(items, zonas), c, usar_modelo, sesion)
    if p:
        partes += ["", "### DESTACADO", p, f"_Párrafo redactado por {CFG.ollama_modelo}, modelo abierto; "
                                            "sus cifras se comprobaron contra los datos._"]
    partes += ["", "### ALERTAS DE OLEADA"]
    if alertas:
        for a in alertas:
            partes.append(f"**{a.get('lugar', '')}** · {a.get('n', 0)} reportes · ventana {a.get('ventana', '')}\n"
                          f"{_corta(a.get('resumen', ''), 500)}\nDescarte: {_descarte(a)}")
    else:
        partes.append("Sin alertas esta semana.")
    partes += ["", "### ESCALETA"]
    for n, u in enumerate(ordenar(items, zonas), 1):
        z = en_zona(u, zonas)
        partes.append("\n".join([
            f"**{n}. {u.get('titulo', '')}**",
            f"Qué: {_corta(u.get('resumen', ''), 450)}",
            f"Dónde y cuándo: {u.get('lugar') or 'no declarado'} · {u.get('fechaEvento') or 'sin fecha de evento'}",
            f"Estado: {_corta(u.get('estado') or 'sin verificar', 300)} · {u.get('clase', '')}"
            + (f" · EN ZONA ({z['n']})" if z else "")
            + (" · redacción automática" if u.get("por") == "vigilancia-ia" else ""),
            f"Descarte: {_descarte(u)}",
            f"Fuente: {_corta(u.get('fuente', ''), 200)} · {u.get('url', '')}",
            "Imagen: enlazar o licenciar antes de usar el registro original.", ""]))
    cuerpo = "\n".join(partes)
    if len(cuerpo) > 60000:                              # límite de un issue de GitHub
        cuerpo = cuerpo[:59000].rsplit("\n**", 1)[0] + "\n\n_Escaleta recortada por longitud; el resto está en el visor._\n"
    return titulo, cuerpo + "\n" + pie
