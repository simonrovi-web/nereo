"""Pruebas de la ingesta autónoma (fuentes, criba, fusión). Todas sin red."""
from dataclasses import replace
from datetime import datetime, timezone

from vigilancia import criba, feed, fuentes
from vigilancia.config import CFG

RSS_BING = """<?xml version="1.0" encoding="utf-8" ?>
<rss version="2.0" xmlns:News="https://www.bing.com/news/search?q=ovni&amp;format=rss">
<channel><title>ovni - BingNoticias</title>
<item><title>Captan luces extrañas sobre Valparaíso</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;url=https%3a%2f%2fwww.ejemplo.cl%2fnoticia%2fluces%3futm_source%3drss&amp;mkt=es-cl</link>
<description>Vecinos grabaron &lt;b&gt;un ovni&lt;/b&gt; sobre el puerto.</description>
<pubDate>Mon, 30 Nov 2026 22:10:00 GMT</pubDate><News:Source>El Ejemplo</News:Source></item>
<item><title>Receta de pan amasado</title><link>https://cocina.cl/pan</link>
<description>Harina y agua.</description><pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""

ATOM = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Organismo</title>
<entry><title>Nuevo informe sobre fenómenos anómalos no identificados</title>
<link href="https://organismo.gob/informe"/><updated>2026-11-29T12:00:00Z</updated>
<summary>Publicamos el informe anual.</summary></entry></feed>"""


# ───────────────────────────────────────────────────────── fuentes
def test_parsear_rss_de_bing_resuelve_el_enlace_original_y_el_medio():
    c = fuentes.parsear(RSS_BING, "Bing")
    assert len(c) == 2
    assert c[0]["url"] == "https://www.ejemplo.cl/noticia/luces?utm_source=rss"
    assert c[0]["fuente"] == "El Ejemplo"
    assert c[0]["fechaPub"] == "2026-11-30T22:10:00Z"
    assert c[0]["extracto"] == "Vecinos grabaron un ovni sobre el puerto."


def test_parsear_atom_y_medio_por_dominio():
    c = fuentes.parsear(ATOM, "Atom")
    assert c[0]["url"] == "https://organismo.gob/informe" and c[0]["fuente"] == "organismo.gob"


def test_parsear_xml_roto_no_revienta():
    assert fuentes.parsear("<rss><item>", "roto") == []


def test_filtro_por_palabras_clave_deja_pasar_lo_pertinente():
    filtro = fuentes.sin_tildes(fuentes.cargar_fuentes()["filtro"])
    ok, no = fuentes.parsear(RSS_BING, "Bing")
    assert fuentes.pertinente(ok, filtro)
    assert not fuentes.pertinente(no, filtro)
    assert fuentes.pertinente({"titulo": "Pentagon releases new UAP videos"}, filtro)
    assert fuentes.pertinente({"titulo": "Bólido ilumina el cielo de Ñuble"}, filtro)
    assert fuentes.pertinente(fuentes.parsear(ATOM, "x")[0], filtro)


def test_url_clave_ignora_rastreo_www_y_amp():
    a = fuentes.url_clave("https://www.ejemplo.cl/noticia/luces/amp/?utm_source=rss")
    b = fuentes.url_clave("http://ejemplo.cl/noticia/luces")
    assert a == b


class _Resp:
    def __init__(self, contenido, ok=True):
        self.content = contenido.encode() if isinstance(contenido, str) else contenido
        self.text = self.content.decode()
        self._ok = ok

    def raise_for_status(self):
        if not self._ok:
            raise RuntimeError("caída")


class _Sesion:
    def __init__(self, por_url):
        self.por_url = por_url

    def get(self, url, **kw):
        return self.por_url.get(url, _Resp("", ok=False))


def test_descubrir_filtra_por_fecha_y_tolera_fuentes_caidas(monkeypatch, tmp_path):
    p = tmp_path / "fuentes.json"
    p.write_text('{"filtro": "ovni|fenomenos anomalos", "fuentes": ['
                 '{"nombre": "a", "url": "u1"}, {"nombre": "b", "url": "u2"}, {"nombre": "c", "url": "caida"}]}',
                 encoding="utf-8")
    monkeypatch.setattr(fuentes, "CFG", replace(CFG, fuentes=p, dias_ingesta=3.0))
    s = _Sesion({"u1": _Resp(RSS_BING), "u2": _Resp(RSS_BING.replace("www.ejemplo.cl", "otro.cl"))})
    ahora = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    c = fuentes.descubrir(sesion=s, ahora=ahora)
    assert [x["url"] for x in c] == ["https://www.ejemplo.cl/noticia/luces?utm_source=rss",
                                     "https://otro.cl/noticia/luces?utm_source=rss"]
    # una semana después ya no es reciente
    assert fuentes.descubrir(sesion=s, ahora=datetime(2026, 12, 9, tzinfo=timezone.utc)) == []


# ───────────────────────────────────────────────────────── criba
HTML = """<html><head><meta property="og:title" content="Luces en Valparaíso">
<script>var p = "<p>no</p>";</script></head><body><nav><p>Menú principal de navegación del sitio web</p></nav>
<article><p>Varios vecinos de Valparaíso, en Chile, grabaron la noche del 29 de noviembre tres luces que avanzaban en línea.</p>
<p>La Dirección General de Aeronáutica Civil dijo que no tenía registros de tráfico en la zona a esa hora.</p>
<p>Corto.</p></article><footer><p>Todos los derechos reservados por la empresa editora del medio</p></footer></body></html>"""

CAND = {"titulo": "Captan luces extrañas sobre Valparaíso", "url": "https://ejemplo.cl/n",
        "fuente": "El Ejemplo", "fechaPub": "2026-11-30T22:10:00Z"}

RESP = {"pertinente": True, "motivo": "avistamiento concreto",
        "titulo": "Vecinos graban tres luces en línea sobre Valparaíso",
        "resumen": "Varios vecinos de Valparaíso grabaron la noche del 29 de noviembre tres luces que avanzaban en línea. "
                   "La DGAC dijo no tener registros de tráfico en la zona a esa hora.",
        "fechaEvento": "2026-11-29", "lugar": "Valparaíso, Chile", "pais": "Chile", "lugarTexto": "Valparaíso, Chile",
        "clase": "prensa", "estado": "sin verificar", "agua": False, "rareza": "", "duplicaDe": -1}


def test_extraer_toma_solo_los_parrafos_del_articulo():
    a = criba.extraer(HTML)
    assert a["meta"]["og:title"] == "Luces en Valparaíso"
    assert a["texto"].startswith("Varios vecinos") and "Aeronáutica" in a["texto"]
    assert "Menú" not in a["texto"] and "derechos" not in a["texto"] and "Corto" not in a["texto"]


def test_validar_acepta_una_respuesta_correcta():
    c, motivo = criba.validar(RESP, CAND, criba.extraer(HTML)["texto"])
    assert motivo == "" and c["fechaEvento"] == "2026-11-29" and c["lugar"] == "Valparaíso, Chile"


def test_validar_rechaza_lo_no_pertinente_y_lo_mal_medido():
    texto = criba.extraer(HTML)["texto"]
    assert criba.validar({**RESP, "pertinente": False, "motivo": "película"}, CAND, texto)[0] is None
    assert criba.validar({**RESP, "titulo": "Ovni"}, CAND, texto)[0] is None
    assert criba.validar({**RESP, "resumen": "Corto."}, CAND, texto)[0] is None
    assert criba.validar("no es json", CAND, texto)[0] is None


def test_validar_borra_fecha_futura_y_lugar_inventado():
    texto = criba.extraer(HTML)["texto"]
    c, _ = criba.validar({**RESP, "fechaEvento": "2026-12-25"}, CAND, texto)
    assert c["fechaEvento"] == ""
    c, _ = criba.validar({**RESP, "lugar": "Roswell, Nuevo México", "lugarTexto": "Roswell, New Mexico"}, CAND, texto)
    assert c["lugar"] == "" and c["lugarTexto"] == ""


def test_validar_normaliza_clase_rareza_y_exclamaciones():
    texto = criba.extraer(HTML)["texto"]
    c, _ = criba.validar({**RESP, "titulo": "¡Increíbles luces sobre Valparaíso!", "clase": "blog", "rareza": "alien"},
                         CAND, texto)
    assert c["titulo"] == "Increíbles luces sobre Valparaíso" and c["clase"] == "prensa" and c["rareza"] == ""


# ───────────────────────────────────────────────────────── fusión
TITULOS = ["", "Bólido cruza el cielo de Ñuble", "Pentágono publica videos de radar",
           "Pescadores ven una luz bajo el mar en Chiloé", "Formación de drones sobre Nueva Jersey"]


def _item(i, fecha, por="tarea", **kw):
    return {"id": f"x{i}", "titulo": TITULOS[i],
            "url": f"https://m.cl/{i}", "fechaPub": fecha, "por": por, "enlaces": [], **kw}


def test_es_duplicado_por_url_enlaces_y_titulo():
    items = [{"titulo": "Vecinos graban tres luces en línea sobre Valparaíso", "url": "https://www.a.cl/x?utm_source=r",
              "enlaces": [["otro", "https://b.cl/y"]]}]
    assert feed.es_duplicado({"titulo": "zzz", "url": "https://a.cl/x"}, items)
    assert feed.es_duplicado({"titulo": "zzz", "url": "https://b.cl/y/"}, items)
    assert feed.es_duplicado({"titulo": "Vecinos graban tres luces en linea sobre Valparaiso", "url": "https://c.cl"}, items)
    assert not feed.es_duplicado({"titulo": "Bólido sobre Ñuble", "url": "https://c.cl"}, items)


def test_entrada_tiene_el_formato_del_feed():
    c, _ = criba.validar(RESP, CAND, criba.extraer(HTML)["texto"])
    n = feed.entrada(CAND, c, (-33.05, -71.62), {"descarte": [], "descarteRevisado": True},
                     datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert n["por"] == "auto" and n["lat"] == -33.05 and n["id"].startswith("auto-vecinos-graban")
    assert list(n) == sorted(n)
    for k in ("agua", "clase", "creado", "enlaces", "estado", "fechaEvento", "fechaPub", "fuente", "lugar",
              "resumen", "titulo", "url", "descarte", "descarteRevisado"):
        assert k in n
    assert "rareza" not in n


def test_fusionar_agrega_ordena_y_no_repite(monkeypatch):
    base = {"nota": "n", "generado": "viejo", "items": [_item(1, "2026-11-20T00:00:00Z")]}
    nueva = _item(2, "2026-11-30T00:00:00Z", por="auto")
    f, k = feed.fusionar(base, [nueva, nueva, _item(1, "2026-11-20T00:00:00Z")],
                         ahora=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert k == 1 and [i["id"] for i in f["items"]] == ["x2", "x1"] and f["generado"] == "2026-12-01T00:00:00Z"
    f, k = feed.fusionar(base, [])
    assert k == 0 and f["generado"] == "viejo"


def test_la_poda_saca_primero_las_automaticas_antiguas(monkeypatch):
    monkeypatch.setattr(feed, "CFG", replace(CFG, max_items=3))
    items = [_item(1, "2026-01-01T00:00:00Z"), _item(2, "2026-02-01T00:00:00Z", por="auto"),
             _item(3, "2026-03-01T00:00:00Z")]
    f, _ = feed.fusionar({"items": items}, [_item(4, "2026-04-01T00:00:00Z", por="auto")])
    assert [i["id"] for i in f["items"]] == ["x4", "x3", "x1"]


# ───────────────────────────────────────────────────────── duplicados por el modelo
def test_validar_respeta_duplicaDe_solo_dentro_del_rango():
    texto = criba.extraer(HTML)["texto"]
    assert criba.validar({**RESP, "duplicaDe": 2}, CAND, texto, 5)[0]["duplicaDe"] == 2
    assert criba.validar({**RESP, "duplicaDe": 7}, CAND, texto, 5)[0]["duplicaDe"] == -1
    assert criba.validar({**RESP, "duplicaDe": "x"}, CAND, texto, 5)[0]["duplicaDe"] == -1
    assert criba.validar(RESP, CAND, texto)[0]["duplicaDe"] == -1


def test_preguntar_le_muestra_al_modelo_los_casos_registrados():
    enviado = {}

    class S:
        def post(self, url, json, timeout):
            enviado.update(json)
            return type("R", (), {"raise_for_status": lambda s: None,
                                  "json": lambda s: {"message": {"content": '{"pertinente": false}'}}})()
    criba.preguntar(CAND, {"texto": "algo"}, ["Bólido sobre Ñuble (Chile, 2026-11-13)"], sesion=S())
    u = enviado["messages"][1]["content"]
    assert "0. Bólido sobre Ñuble (Chile, 2026-11-13)" in u and "duplicaDe" in enviado["format"]["required"]


def test_recientes_toma_solo_lo_de_las_ultimas_dos_semanas():
    items = [_item(1, "2026-11-01T00:00:00Z"), _item(2, "2026-11-25T00:00:00Z"), _item(3, "2026-11-30T00:00:00Z")]
    r = feed.recientes(items, datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert [i["id"] for i in r] == ["x3", "x2"]


# ───────────────────────────────────────────────────────── geocodificación
from vigilancia import geo  # noqa: E402


def test_aceptable_rechaza_pais_entero_y_otro_pais():
    assert not geo.aceptable({"addresstype": "country", "address": {"country": "Estados Unidos"}}, "Estados Unidos")
    assert not geo.aceptable({"addresstype": "city", "address": {"country": "México"}}, "Estados Unidos")
    assert geo.aceptable({"addresstype": "city", "address": {"country": "Chile"}}, "Chile")
    assert geo.aceptable({"addresstype": "state", "address": {"country": "España"}}, "España")
    assert geo.aceptable({"addresstype": "city", "address": {"country": "Japón"}}, "")


class _Nominatim:
    def __init__(self, respuestas):
        self.respuestas, self.consultas = respuestas, []

    def get(self, url, params, headers, timeout):
        self.consultas.append(params["q"])
        res = self.respuestas.get(params["q"], [])
        return type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: res})()


def test_ubicar_no_pinta_paises_y_usa_la_alternativa_y_la_cache(monkeypatch):
    monkeypatch.setattr(geo, "_ultima", [-10.0])
    monkeypatch.setattr(geo.time, "sleep", lambda s: None)
    trelew = [{"lat": "-43.2489", "lon": "-65.3051", "addresstype": "city", "address": {"country": "Argentina"}}]
    s = _Nominatim({"Trelew, Chubut": trelew})
    cache = {}
    assert geo.ubicar("Estados Unidos", "Estados Unidos", cache, sesion=s) is None and s.consultas == []
    assert geo.ubicar("Trelew, Chubut, Argentina", "Argentina", cache, alternativa="Trelew, Chubut", sesion=s) == (-43.25, -65.31)
    assert s.consultas == ["Trelew, Chubut, Argentina", "Trelew, Chubut"]
    geo.ubicar("Trelew, Chubut, Argentina", "Argentina", cache, alternativa="Trelew, Chubut", sesion=s)
    assert len(s.consultas) == 2                     # la segunda vez sale de la caché


# ───────────────────────────────────────────────────────── comparación directa
def test_parecidos_filtra_por_pais_y_fecha_cercana():
    nueva = {"titulo": "Bólido en Extremadura", "fechaEvento": "2026-11-29", "fechaPub": "2026-11-30T00:00:00Z"}
    otros = [
        {"titulo": "Bólido en Córdoba", "lugar": "Córdoba, Badajoz, España", "fechaEvento": "2026-11-30"},
        {"titulo": "Luces en Texas", "lugar": "Texas, Estados Unidos", "fechaEvento": "2026-11-29"},
        {"titulo": "Bólido viejo", "lugar": "Murcia, España", "fechaEvento": "2026-11-10"},
        {"titulo": "Sin fecha de evento", "lugar": "No declarado", "fechaPub": "2026-11-28T10:00:00Z"},
    ]
    assert [o["titulo"] for o in feed.parecidos(nueva, "España", otros)] == ["Bólido en Córdoba", "Sin fecha de evento"]
    assert feed.parecidos({"titulo": "x", "fechaEvento": "", "fechaPub": ""}, "España", otros) == []


def test_mismo_hecho_lee_la_respuesta_del_modelo():
    class S:
        def post(self, url, json, timeout):
            assert json["format"]["required"] == ["mismo"] and "Noticia B" in json["messages"][1]["content"]
            return type("R", (), {"raise_for_status": lambda s: None,
                                  "json": lambda s: {"message": {"content": '{"mismo": true}'}}})()
    assert criba.mismo_hecho({"titulo": "a"}, {"titulo": "b"}, sesion=S()) is True
