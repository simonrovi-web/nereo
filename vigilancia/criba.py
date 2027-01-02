"""Pieza 3 · criba y redacción con un modelo abierto (Ollama, gemma4 por defecto).

Principios, los mismos del módulo ia/:
1. El modelo solo ve una nota a la vez y redacta con lo que esa nota dice.
2. Cada cifra que escribe se busca en el texto original; las que no aparecen
   quedan anotadas en `verificacion.no_verificadas` y se muestran al revisor.
3. Si Ollama no responde se usa una criba por palabras clave y el titular
   original: la entrada sale marcada con `motor: "plantilla"`.
4. Nada llega al visor sin pasar por la bandeja de revisión humana.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import date, timedelta

from .config import CFG

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────── criba previa
TERMINOS = [
    "ovni", "ufo", "uap", "uaps", "ufos", "ovnis", "óvni", "ovnis", "no identificad", "unidentified",
    "avistamiento", "sighting", "luces", "lights", "luz misteriosa", "mysterious light", "objeto luminoso",
    "bólido", "bolido", "fireball", "meteor", "meteoro", "reentrada", "reentry", "re-entry",
    "dron", "drone", "fenómeno", "phenomen", "anomal", "extraño", "strange", "misterios", "myster",
    "cielo", "sky", "céu", "objeto", "object", "pursue", "aaro", "nuforc",
]
RUIDO = [
    "película", "pelicula", "movie", "film ", "trailer", "tráiler", "serie ", "netflix", "videojuego",
    "video game", "horóscopo", "horoscope", "concierto", "concert", "fútbol", "football", "nba", "nfl",
    "crypto", "bitcoin", "lego", "juguete", "toy ", "halloween costume", "disfraz",
]


def _plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def puntaje(nota: dict) -> int:
    """Cuántos términos del dominio aparecen, menos el ruido evidente. Sin red ni modelo."""
    t = _plano(f"{nota.get('titulo', '')} {nota.get('descripcion', '')}")
    s = sum(1 for k in {_plano(x) for x in TERMINOS} if k in t)
    s -= 3 * sum(1 for k in RUIDO if _plano(k) in t)
    return s


def preseleccionar(notas: list[dict], n: int | None = None) -> list[dict]:
    """Las notas con señal suficiente, ordenadas por puntaje y recencia, hasta n."""
    n = CFG.max_candidatos if n is None else n
    buenas = [x for x in notas if puntaje(x) >= 2]
    buenas.sort(key=lambda x: (puntaje(x), x.get("fechaPub", "")), reverse=True)
    return buenas[:n]


# ─────────────────────────────────────────────────────────────── modelo
SISTEMA = """Eres editor del feed de NEREO, un visor OSINT de fenómenos aéreos y submarinos anómalos.
Recibes UNA nota de prensa o publicación. Decide si es pertinente para el feed y, si lo es, redacta la entrada en español.

Es pertinente si informa de un caso concreto y reciente de: un avistamiento de luces u objetos no identificados en el cielo o en el mar, con o sin video; un bólido, reentrada de restos espaciales o fenómeno luminoso inusual; incursiones de drones no identificados; la publicación de material oficial sobre UAP/ovnis; un fenómeno natural raro filmado (trombas, auroras inusuales, animales marinos extraños); o el desmentido de un video viral de este tipo.
NO es pertinente: películas, series, juegos, opinión general sobre ovnis, cultura popular, horóscopos, casos antiguos sin novedad, ni notas donde el tema solo se menciona de pasada.

Reglas de redacción:
- Usa SOLO lo que dice la nota. No inventes lugares, fechas, cifras, nombres ni explicaciones. Si la nota no lo dice, deja el campo vacío.
- Habla de lo que se reportó, se vio o se grabó; nunca afirmes que algo es extraterrestre.
- "estado" describe la verificación, nunca la fuente: "sin verificar"; o "explicado como <explicación> según <autor o institución>"; o "desmentido por <verificador>"; o "material oficial publicado por <organismo>". Si la nota no atribuye una explicación a alguien con nombre o institución, "estado" es exactamente "sin verificar".
- "titulo": una frase informativa, sin signos de exclamación ni clickbait.
- "resumen": de 2 a 4 frases con qué se vio, dónde, cuándo, quién lo informa y qué falta por establecer.
- "lugar": localidad, región y país separados por comas, tal como los nombra la nota (por ejemplo "San Martín, Mendoza, Argentina"). Si la nota solo da el país o una zona amplia, pon solo eso.
- "fechaEvento": AAAA-MM-DD solo si la nota da la fecha del hecho; si no, "".
- "clase": "oficial" si la fuente principal es un organismo del Estado, "redes" si el material viene de redes sociales sin medio que lo respalde, "prensa" en los demás casos.
- "rareza": "mar" (fauna o hallazgo marino), "natural" (fenómeno natural identificado), "montaje" (video falso o generado con IA), "cielo" (fenómeno del cielo ya identificado), o "" si no aplica.
- Responde exclusivamente con el JSON del esquema pedido."""

ESQUEMA = {
    "type": "object",
    "properties": {
        "pertinente": {"type": "boolean"},
        "motivo": {"type": "string"},
        "titulo": {"type": "string"},
        "resumen": {"type": "string"},
        "lugar": {"type": "string"},
        "fechaEvento": {"type": "string"},
        "clase": {"type": "string", "enum": ["prensa", "redes", "oficial"]},
        "rareza": {"type": "string", "enum": ["", "mar", "natural", "montaje", "cielo"]},
        "agua": {"type": "boolean"},
        "estado": {"type": "string"},
    },
    "required": ["pertinente", "motivo", "titulo", "resumen", "lugar", "fechaEvento", "clase", "rareza", "agua", "estado"],
}


def _ollama(nota: dict, texto: str, sesion=None) -> dict:
    import requests
    s = sesion or requests
    entrada = {"titular": nota["titulo"], "medio": nota.get("fuente", ""), "publicada": nota.get("fechaPub", ""),
               "url": nota["url"], "texto": texto[:5000]}
    cuerpo = {
        "model": CFG.ollama_modelo,
        "messages": [{"role": "system", "content": SISTEMA},
                     {"role": "user", "content": "Nota:\n" + json.dumps(entrada, ensure_ascii=False)}],
        "format": ESQUEMA, "stream": False,
        "options": {"temperature": 0.1, "num_ctx": 8192, "seed": 7},
    }
    r = s.post(f"{CFG.ollama_url}/api/chat", json=cuerpo, timeout=CFG.ollama_timeout)
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])


def ollama_disponible(sesion=None) -> bool:
    try:
        import requests
        r = (sesion or requests).get(f"{CFG.ollama_url}/api/tags", timeout=5)
        return r.ok
    except Exception:                                    # noqa: BLE001
        return False


# ─────────────────────────────────────────────────────────────── verificación
_NUM = re.compile(r"(?<![\w-])(\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)(?![\w])")


def _valores(t: str) -> set[float]:
    out = set()
    for m in _NUM.findall(t or ""):
        for cand in {m.replace(".", "").replace(",", ""), m.replace(",", "."), m.replace(".", "").replace(",", ".")}:
            try:
                out.add(float(cand))
            except ValueError:
                pass
    for a, me, d in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", t or ""):
        out |= {float(a), float(me), float(d)}
    return out


def verificar(redaccion: dict, fuente: str) -> list[str]:
    """Cifras de título, resumen y lugar que no aparecen en el texto de la nota."""
    base = _valores(fuente)
    malos = []
    for campo in ("titulo", "resumen", "lugar"):
        for m in _NUM.findall(redaccion.get(campo, "")):
            vals = _valores(m)
            if any(v <= 12 and v == int(v) for v in vals):      # cantidades pequeñas y meses
                continue
            if not any(abs(v - b) < 1e-6 for v in vals for b in base):
                malos.append(m)
    return sorted(set(malos))


def fecha_valida(f: str, publicada: str) -> str:
    """AAAA-MM-DD entre 60 días antes de la publicación y el día de publicación; si no, ''."""
    try:
        d = date.fromisoformat((f or "").strip()[:10])
        p = date.fromisoformat(publicada[:10]) if publicada else date.today()
    except ValueError:
        return ""
    return d.isoformat() if p - timedelta(days=60) <= d <= p else ""


_ESTADO_OK = re.compile(r"sin verificar|explicad|explicaci|(?<!no )identificad|atribu|seg[uú]n|desmentid|falso|confirmad|"
                        r"descartad|en an[aá]lisis|investiga|publicad|liberad|desclasificad", re.I)


def estado_valido(e: str, titulo: str = "") -> str:
    """El modelo a veces pone en «estado» el nombre de la fuente o la palabra «estado».

    Solo se acepta un estado que describa la verificación. Si no lo describe pero
    el título ya anuncia una explicación o un desmentido, se dice eso sin
    inventar el autor; en los demás casos, «sin verificar».
    """
    e = re.sub(r"\s+", " ", (e or "")).strip().rstrip(".")
    if len(e) < 8 or not _ESTADO_OK.search(e):
        if re.search(r"(?<!no )identificad|explicad|desmentid|falso", titulo or "", re.I):
            return "con explicación propuesta en la nota (ver resumen); sin verificar de forma independiente"
        return "sin verificar"
    return e[:400]


# ─────────────────────────────────────────────────────────────── entrada
def plantilla(nota: dict) -> dict:
    """Redacción sin modelo: el titular y la descripción originales, sin traducir."""
    return {"pertinente": puntaje(nota) >= 3,
            "motivo": "criba por palabras clave (el modelo no respondió)",
            "titulo": nota["titulo"], "resumen": nota.get("descripcion", "") or nota["titulo"],
            "lugar": "", "fechaEvento": "", "clase": "prensa", "rareza": "", "agua": False,
            "estado": "sin verificar"}


def redactar(nota: dict, texto: str, usar_modelo: bool = True, sesion=None) -> dict:
    """Devuelve la redacción con `motor`, `modelo` y `verificacion` añadidos."""
    motor, modelo, error = "ollama", CFG.ollama_modelo, None
    if usar_modelo:
        try:
            red = _ollama(nota, texto, sesion)
        except Exception as e:                           # noqa: BLE001
            red, error = plantilla(nota), str(e)[:200]
            motor, modelo = "plantilla", None
    else:
        red, motor, modelo = plantilla(nota), "plantilla", None
    red = {**plantilla(nota), **{k: v for k, v in red.items() if v is not None}}
    red["fechaEvento"] = fecha_valida(red.get("fechaEvento", ""), nota.get("fechaPub", ""))
    if red.get("clase") not in ("prensa", "redes", "oficial"):
        red["clase"] = "prensa"
    if red.get("rareza") not in ("mar", "natural", "montaje", "cielo"):
        red["rareza"] = ""
    red["estado"] = estado_valido(red.get("estado", ""), red.get("titulo", ""))
    red.update(motor=motor, modelo=modelo, error_motor=error,
               verificacion={"no_verificadas": verificar(red, f"{nota['titulo']} {texto} {nota.get('fechaPub', '')}")})
    return red
