"""Pruebas de la búsqueda con IA gratuita (ingesta, criba, bandeja, oleadas, informe). Sin red."""
import json
from datetime import datetime, timezone

from vigilancia import bandeja, criba, informe, ingesta, oleadas

AHORA = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

GOOGLE = """<?xml version="1.0"?><rss><channel>
<item><title>Captan ovni con luces sobre Iquique en video - BioBioChile</title>
<link>https://news.google.com/rss/articles/CBMiabc</link>
<pubDate>Sun, 27 Dec 2026 23:10:00 GMT</pubDate>
<description>&lt;a href="x"&gt;Captan ovni con luces sobre Iquique en video&lt;/a&gt;&amp;nbsp;&lt;font&gt;BioBioChile&lt;/font&gt;</description>
<source url="https://www.biobiochile.cl">BioBioChile</source></item>
<item><title>Tráiler de la nueva película de ovnis - Cine</title>
<link>https://news.google.com/rss/articles/CBMidef</link>
<pubDate>Sun, 27 Dec 2026 20:00:00 GMT</pubDate><description>x</description>
<source url="https://cine.example">Cine</source></item>
</channel></rss>"""

BING = """<?xml version="1.0"?><rss xmlns:News="https://www.bing.com/news/search?q=x&amp;format=rss"><channel>
<item><title>Mysterious lights in the sky over Phoenix spark UFO sighting reports</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;aid=&amp;tid=1&amp;url=https%3a%2f%2fnews.example.com%2fphoenix-lights&amp;c=1</link>
<description>Dozens of residents filmed 5 lights hovering over Phoenix on Saturday night.</description>
<pubDate>Sun, 27 Dec 2026 18:00:00 GMT</pubDate><News:Source>Example News</News:Source></item>
</channel></rss>"""


class Resp:
    def __init__(self, text="", js=None, ok=True):
        self.text, self._js, self.ok = text, js, ok

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError("http")

    def json(self):
        return self._js


class Sesion:
    """Responde RSS a las búsquedas y una página de artículo al resto."""
    def get(self, url, **kw):
        if "news.google.com" in url:
            return Resp(GOOGLE)
        if "bing.com" in url:
            return Resp(BING)
        return Resp("<html><meta property='og:description' content='Residents filmed 5 lights.'>"
                    "<p>" + "Dozens of residents in Phoenix, Arizona filmed 5 lights on 26 December. " * 4 + "</p></html>")


def _red(**k):
    base = {"pertinente": True, "motivo": "caso concreto", "titulo": "Vecinos de Phoenix filman cinco luces",
            "resumen": "Decenas de vecinos filmaron 5 luces sobre Phoenix.", "lugar": "Phoenix, Arizona, Estados Unidos",
            "fechaEvento": "2026-12-26", "clase": "prensa", "rareza": "", "agua": False, "estado": "sin verificar"}
    return {**base, **k}


# ───────────────────────────────────────────────────────── ingesta
def test_parsear_google_quita_medio_del_titular_y_la_descripcion_repetida():
    n = ingesta.parsear_rss(GOOGLE, "google", "es")
    assert n[0]["titulo"] == "Captan ovni con luces sobre Iquique en video"
    assert n[0]["fuente"] == "BioBioChile" and n[0]["descripcion"] == ""
    assert n[0]["fechaPub"] == "2026-12-27T23:10:00Z"


def test_parsear_bing_extrae_url_real_y_medio():
    n = ingesta.parsear_rss(BING, "bing", "en")[0]
    assert n["url"] == "https://news.example.com/phoenix-lights"
    assert n["fuente"] == "Example News" and "5 lights" in n["descripcion"]


def test_rss_ilegible_no_rompe():
    assert ingesta.parsear_rss("<rss><item>", "google", "es") == []


def test_clave_ignora_acentos_y_medio():
    assert ingesta.clave("Ovni sobre Iquique - BioBioChile") == ingesta.clave("OVNI sobre Iquique")


def test_texto_articulo_toma_og_y_parrafos():
    t = ingesta.texto_articulo("<meta name='description' content='Hola.'><p>corto</p><p>" + "a" * 80 + "</p>")
    assert t.startswith("Hola.") and "corto" not in t


# ───────────────────────────────────────────────────────── criba
def test_preseleccion_descarta_ruido():
    notas = ingesta.parsear_rss(GOOGLE, "google", "es")
    sel = criba.preseleccionar(notas)
    assert [n["titulo"] for n in sel] == ["Captan ovni con luces sobre Iquique en video"]


def test_verificar_marca_cifras_que_no_estan_en_la_nota():
    assert criba.verificar({"resumen": "Lo vieron 40 personas"}, "lo vieron 40 personas") == []
    assert criba.verificar({"resumen": "1.500 testigos"}, "1,500 witnesses") == []
    assert criba.verificar({"resumen": "Lo vieron 300 personas"}, "lo vieron 40 personas") == ["300"]


def test_fecha_evento_fuera_de_rango_se_borra():
    assert criba.fecha_valida("2026-12-26", "2026-12-27T10:00:00Z") == "2026-12-26"
    assert criba.fecha_valida("2027-01-05", "2026-12-27T10:00:00Z") == ""
    assert criba.fecha_valida("ayer", "2026-12-27T10:00:00Z") == ""


class SesionOllama:
    def __init__(self, salida=None, falla=False):
        self.salida, self.falla = salida, falla

    def post(self, url, json=None, **kw):
        if self.falla:
            raise RuntimeError("sin ollama")
        import json as _j
        return Resp(js={"message": {"content": _j.dumps(self.salida)}})


def test_redactar_con_modelo_normaliza_campos():
    nota = {"titulo": "x", "url": "https://e.com", "fechaPub": "2026-12-27T18:00:00Z", "descripcion": ""}
    r = criba.redactar(nota, "5 lights", sesion=SesionOllama(_red(clase="otra", rareza="rara")))
    assert r["motor"] == "ollama" and r["clase"] == "prensa" and r["rareza"] == ""
    assert r["verificacion"]["no_verificadas"] == []


def test_redactar_sin_modelo_usa_plantilla():
    nota = {"titulo": "Ovni con luces en el cielo de Arica", "url": "https://e.com", "fechaPub": "", "descripcion": "d"}
    r = criba.redactar(nota, "t", sesion=SesionOllama(falla=True))
    assert r["motor"] == "plantilla" and r["titulo"] == nota["titulo"] and r["error_motor"]


# ───────────────────────────────────────────────────────── bandeja
class Geo:
    def __call__(self, lugar):
        return (33.45, -112.07) if "Phoenix" in lugar else (None, None)

    def guardar(self):
        pass


CAL = {"lanzamientos": {"lanzamientos": []}, "meteoros": {"lluvias": []}, "notas": []}


def _buscar(tmp_path, monkeypatch, red, auto=False):
    monkeypatch.setattr(criba, "_ollama", lambda nota, texto, sesion=None: red)
    bp, fp = tmp_path / "bandeja.json", tmp_path / "recientes.json"
    fp.write_text(json.dumps({"items": [], "zonas": [{"n": "Arizona", "km": 300, "lat": 33.4, "lon": -112}],
                              "alertas": []}))
    r = bandeja.buscar(Sesion(), usar_modelo=True, ahora=AHORA, bandeja_p=bp, feed_p=fp, geo=Geo(), cal=CAL,
                       autopublicar=auto)
    return r, bp, fp


def test_buscar_deja_candidatos_en_la_bandeja_y_recuerda_lo_visto(tmp_path, monkeypatch):
    r, bp, fp = _buscar(tmp_path, monkeypatch, _red())
    b = json.loads(bp.read_text())
    assert len(r["agregadas"]) == 1 and len(b["pendientes"]) == 1
    it = b["pendientes"][0]
    assert it["por"] == "vigilancia-ia" and it["lat"] == 33.45 and it["fechaEvento"] == "2026-12-26"
    assert len(b["vistos"]) == r["nuevas"]
    assert json.loads(fp.read_text())["items"] == []           # nada llega al visor sin aprobar
    r2 = bandeja.buscar(Sesion(), usar_modelo=True, ahora=AHORA, bandeja_p=bp, feed_p=fp, geo=Geo(), cal=CAL,
                        autopublicar=False)
    assert r2["nuevas"] == 0                                   # no reprocesa lo ya visto


def test_buscar_no_agrega_lo_no_pertinente(tmp_path, monkeypatch):
    r, bp, _ = _buscar(tmp_path, monkeypatch, _red(pertinente=False))
    assert r["agregadas"] == [] and json.loads(bp.read_text())["pendientes"] == []


def test_aprobar_publica_en_el_feed_y_descartar_quita(tmp_path, monkeypatch):
    r, bp, fp = _buscar(tmp_path, monkeypatch, _red())
    i = r["agregadas"][0]
    d = bandeja.decidir("aprobar", [i, "no-existe"], ahora=AHORA, bandeja_p=bp, feed_p=fp)
    assert d["aplicados"] == [i] and d["desconocidos"] == ["no-existe"] and d["quedan"] == 0
    assert json.loads(fp.read_text())["items"][0]["id"] == i
    d = bandeja.decidir("descartar", ["todo"], ahora=AHORA, bandeja_p=bp, feed_p=fp)
    assert d["aplicados"] == []


LARGO = "Decenas de vecinos de Phoenix filmaron 5 luces que cruzaron el cielo el sábado por la noche, según el medio local."


def test_autopublica_lo_que_pasa_los_controles_y_se_puede_retirar(tmp_path, monkeypatch):
    r, bp, fp = _buscar(tmp_path, monkeypatch, _red(resumen=LARGO), auto=True)
    feed = json.loads(fp.read_text())
    assert len(r["publicadas"]) == 1 and r["agregadas"] == []
    it = feed["items"][0]
    assert it["aprobado"] == "automático" and "redacción automática" in it["estado"]
    assert json.loads(bp.read_text())["pendientes"] == []
    d = bandeja.decidir("retirar", [it["id"]], ahora=AHORA, bandeja_p=bp, feed_p=fp)
    assert d["aplicados"] == [it["id"]] and json.loads(fp.read_text())["items"] == []


def test_cifra_no_verificada_va_a_la_bandeja(tmp_path, monkeypatch):
    r, bp, fp = _buscar(tmp_path, monkeypatch, _red(resumen=LARGO.replace("5 luces", "300 luces")), auto=True)
    assert r["publicadas"] == [] and len(r["agregadas"]) == 1
    assert "cifras" in json.loads(bp.read_text())["pendientes"][0]["espera"]


def test_autopublicable_exige_modelo_y_video():
    it = {"motor": "ollama", "verificacion": {"no_verificadas": []}, "titulo": "Luces sobre Phoenix en el cielo",
          "resumen": LARGO}
    assert bandeja.autopublicable(it, "residents filmed lights")[0]
    assert not bandeja.autopublicable(it, "residents saw lights")[0]
    assert not bandeja.autopublicable({**it, "motor": "plantilla"}, "filmed")[0]
    assert not bandeja.autopublicable({**it, "rareza": "montaje", "estado": "sin verificar"}, "video")[0]


def test_duplicado_detecta_la_misma_noticia_con_otro_titular():
    otros = [{"id": "a", "titulo": "Pentágono publica nuevos archivos de fenómenos anómalos no identificados",
              "lugar": "Estados Unidos", "fechaPub": "2026-12-27T00:00:00Z"}]
    it = {"id": "b", "titulo": "El Pentágono publica archivos de fenómenos anómalos", "lugar": "Estados Unidos"}
    assert bandeja.duplicado(it, otros, AHORA)
    assert not bandeja.duplicado({"id": "c", "titulo": "Bólido sobre Arica filmado por vecinos", "lugar": "Arica, Chile"},
                                 otros, AHORA)


def test_duplicado_va_a_la_bandeja(tmp_path, monkeypatch):
    fp = tmp_path / "recientes.json"
    r, bp, fp = _buscar(tmp_path, monkeypatch, _red(resumen=LARGO), auto=True)
    assert len(r["publicadas"]) == 1                      # la segunda nota del mismo caso no se repite


def test_sin_tiempo_no_marca_como_visto(tmp_path, monkeypatch):
    from dataclasses import replace
    from vigilancia.config import CFG
    monkeypatch.setattr(bandeja, "CFG", replace(CFG, minutos_modelo=-1))
    r, bp, _ = _buscar(tmp_path, monkeypatch, _red())
    b = json.loads(bp.read_text())
    assert r["sin_tiempo"] == r["al_modelo"] > 0 and r["agregadas"] == []
    assert len(b["vistos"]) == r["nuevas"] - r["al_modelo"]   # lo no revisado vuelve a entrar


def test_interpretar_comentario():
    o = bandeja.interpretar_comentario("Gracias\n/aprobar `caso-uno-20261227` caso-dos-20261227\n/descartar todo\n/retirar x-y-z")
    assert o == [("aprobar", ["caso-uno-20261227", "caso-dos-20261227"]), ("descartar", ["todo"]),
                 ("retirar", ["x-y-z"])]


def test_markdown_bandeja_lista_ids_y_avisa_cifras(tmp_path, monkeypatch):
    _, bp, _ = _buscar(tmp_path, monkeypatch, _red(resumen="Lo vieron 300 vecinos."))
    md = bandeja.markdown_bandeja(bandeja.leer_bandeja(bp))
    assert "/aprobar" in md and "### `" in md and "300" in md and "⚠️" in md


# ───────────────────────────────────────────────────────── oleadas
def _it(i, lat, lon, f):
    return {"id": i, "titulo": i, "lat": lat, "lon": lon, "fechaEvento": f, "lugar": "Arica, Chile", "descarte": []}


def test_oleada_con_tres_registros_cercanos():
    items = [_it("a", -18.47, -70.3, "2026-12-26"), _it("b", -18.5, -70.2, "2026-12-27"),
             _it("c", -19.0, -70.1, "2026-12-27"), _it("d", 40.0, -3.7, "2026-12-27")]
    al = oleadas.detectar(items, AHORA)
    assert len(al) == 1 and al[0]["n"] == 3 and set(al[0]["ids"]) == {"a", "b", "c"}
    assert oleadas.detectar(items[:2], AHORA) == []


def test_fusionar_conserva_alertas_ajenas_recientes():
    previas = [{"id": "x", "creado": "2026-12-20T00:00:00Z"}, {"id": "y", "creado": "2026-10-01T00:00:00Z"},
               {"id": "z", "creado": "2026-12-27T00:00:00Z", "por": "vigilancia-ia"}]
    assert [a["id"] for a in oleadas.fusionar(previas, [], AHORA)] == ["x"]


# ───────────────────────────────────────────────────────── informe
def test_informe_ordena_zona_primero_y_cuenta():
    feed = {"zonas": [{"n": "Chile central y sur", "km": 700, "lat": -36, "lon": -72}], "alertas": [], "items": [
        {"id": "of", "titulo": "Oficial", "clase": "oficial", "fechaPub": "2026-12-27T00:00:00Z", "estado": "explicado"},
        {"id": "z", "titulo": "Tornado", "clase": "prensa", "fechaPub": "2026-12-26T00:00:00Z", "lat": -41.47,
         "lon": -72.94, "estado": "confirmado", "descarte": [], "descarteRevisado": False},
        {"id": "r", "titulo": "Redes", "clase": "redes", "fechaPub": "2026-12-25T00:00:00Z",
         "descarte": [{"tipo": "meteoros", "detalle": "Gemínidas"}]},
        {"id": "viejo", "titulo": "Viejo", "clase": "prensa", "fechaPub": "2026-12-01T00:00:00Z"}]}
    titulo, cuerpo = informe.armar(feed, AHORA)
    assert titulo == "NEREO · informe semanal · 21 al 28 de diciembre de 2026"
    assert "3 registros nuevos: 1 con material oficial, 1 de prensa y 1 de redes" in cuerpo
    assert cuerpo.index("**1. Tornado**") < cuerpo.index("**2. Oficial**") < cuerpo.index("**3. Redes**")
    assert "EN ZONA (Chile central y sur)" in cuerpo and "Viejo" not in cuerpo
    assert "Sin alertas esta semana." in cuerpo


def test_informe_semana_vacia():
    _, cuerpo = informe.armar({"items": [], "alertas": []}, AHORA)
    assert "Sin registros nuevos ni alertas" in cuerpo and "simonrovi-web.github.io/nereo" in cuerpo


# ───────────────────────────────────────────────────────── calidad (primera ejecución real, 28 dic 2026)
from pathlib import Path

from vigilancia import geo

REALES = json.loads((Path(__file__).parent / "casos_reales.json").read_text(encoding="utf-8"))


def test_duplicados_reales_de_la_entrega_del_pentagono():
    """Tres medios contaron la misma entrega de videos; las otras cuatro entradas son casos distintos."""
    vistos, dups = [], []
    for it in REALES:
        if bandeja.duplicado(it, vistos, AHORA):
            dups.append(it["id"])
        else:
            vistos.append(it)
    assert sorted(dups) == sorted(["pentagono-revela-archivos-de-fenomenos-anomalos-no-20261225",
                                   "departamento-de-defensa-de-ee-uu-publica-materiale-20261225"])


PERU = {"lat": "-6.44", "lon": "-77.08", "place_rank": 8, "display_name": "San Martín, Perú"}
MENDOZA = {"lat": "-33.08", "lon": "-68.47", "place_rank": 12,
           "display_name": "Departamento San Martín, Mendoza, Argentina"}
CAROLINA = {"lat": "34.74", "lon": "-76.9", "place_rank": 16,
            "display_name": "North, Craven County, Carolina del Norte, Estados Unidos"}
CANADA = {"lat": "61.06", "lon": "-107.99", "place_rank": 4, "display_name": "Canadá"}


def test_geocodificacion_exige_coherencia_y_precision():
    assert geo.elegir("departamento de San Martín, Mendoza", [PERU, MENDOZA])["lat"] == -33.08
    assert geo.elegir("Gales del Norte", [CAROLINA]) is None
    assert geo.elegir("Canadá", [CANADA]) is None                 # centro de un país: no dice dónde
    assert geo.coherente("Tangshan, China", "Tangshan, Hebei, China")
    madrid = {"lat": "40.40", "lon": "-3.67", "place_rank": 22, "display_name": "Pacífico, Retiro, Madrid, España"}
    assert geo.elegir("Pacífico", [madrid]) is None                # nombre suelto: ambiguo
    assert geo.elegir("Pacífico, España", [madrid]) is None        # barrio: demasiado fino para fiarse
    tang = {"lat": "39.63", "lon": "118.17", "place_rank": 16, "display_name": "Tangshan, Hebei, China"}
    assert geo.elegir("Tangshan, China", [tang])["lat"] == 39.63


def test_cache_antigua_sin_controles_se_descarta(tmp_path):
    c = tmp_path / "g.json"
    c.write_text(json.dumps({"gales del norte": [34.7, -76.9],
                             "arica, chile": {"lat": -18.4, "lon": -70.3, "nombre": "Arica"}}))
    g = geo.Geocodificador(cache=c)
    assert "gales del norte" not in g.cache and g("Arica, Chile") == (-18.4, -70.3)


def test_estado_que_no_describe_verificacion_se_normaliza():
    assert criba.estado_valido("Estado") == "sin verificar"
    assert criba.estado_valido("UK UFO Database") == "sin verificar"
    assert criba.estado_valido("Departamento de Defensa de EE. UU. (DoD)") == "sin verificar"
    assert criba.estado_valido("material oficial publicado por el Departamento de Defensa") .startswith("material oficial")
    assert criba.estado_valido("explicado como bólido según el IMO").startswith("explicado")


# ───────────────────────────────────────────────────────── saneo de lo ya publicado
def _geo_fijo(lugar):
    tabla = {"san martín, mendoza, argentina": (-33.08, -68.47)}
    return tabla.get(lugar.lower(), (None, None)) if len(geo._partes(lugar)) >= 2 else (None, None)


def test_sanear_retira_duplicados_corrige_estado_y_coordenadas():
    items = [{**r, "por": "vigilancia-ia", "estado": "Estado · redacción automática", "lat": 34.7, "lon": -76.9,
              "clase": "prensa"} for r in REALES]
    feed, b = {"items": items, "alertas": []}, {"pendientes": [], "historial": []}
    c = bandeja.sanear(feed, b, _geo_fijo, AHORA)
    assert len(c["retiradas"]) == 2 and len(feed["items"]) == 5
    assert all(i["estado"] == "sin verificar · redacción automática" for i in feed["items"])
    assert all(i["lat"] is None for i in feed["items"])        # ninguno de esos lugares pasa los controles
    assert bandeja.sanear(feed, b, _geo_fijo, AHORA) == {"estado": 0, "coordenadas": 0, "retiradas": []}


def test_la_nota_que_explica_reemplaza_a_la_del_avistamiento():
    viejo = {"id": "destellos", "por": "vigilancia-ia", "titulo": "Avistamiento de destellos luminosos en San Martín",
             "lugar": "San Martín, Mendoza, Argentina", "resumen": "Un video muestra destellos sobre un techo.",
             "estado": "sin verificar · redacción automática", "fechaPub": "2026-12-26T10:00:00Z"}
    nuevo = {"id": "iss", "por": "vigilancia-ia",
             "titulo": "La luz extraña en San Martín es identificada como la Estación Espacial Internacional",
             "lugar": "San Martín, Mendoza, Argentina", "resumen": "Un asesor analizó el video viral.",
             "estado": "Licenciado Walter Elías · redacción automática", "fechaPub": "2026-12-27T10:00:00Z"}
    feed, b = {"items": [viejo, nuevo], "alertas": []}, {"pendientes": [], "historial": []}
    c = bandeja.sanear(feed, b, _geo_fijo, AHORA)
    assert c["retiradas"] == ["destellos"] and [i["id"] for i in feed["items"]] == ["iss"]
    assert feed["items"][0]["estado"].startswith("con explicación propuesta en la nota")
    assert feed["items"][0]["lat"] == -33.08


def test_no_identificado_no_es_una_explicacion():
    assert not bandeja.resuelto({"titulo": "Más de 30 avistamientos de objetos no identificados"})
    assert criba.estado_valido("objeto no identificado") == "sin verificar"
    assert bandeja.resuelto({"titulo": "Luz identificada como la ISS"})


def test_busqueda_reemplaza_el_avistamiento_por_la_nota_que_lo_explica(tmp_path, monkeypatch):
    viejo = {"id": "phoenix-luces", "por": "vigilancia-ia", "titulo": "Luces sobre Phoenix filmadas por vecinos",
             "lugar": "Phoenix, Arizona, Estados Unidos", "resumen": "Vecinos filmaron luces.", "clase": "prensa",
             "estado": "sin verificar · redacción automática", "fechaPub": "2026-12-26T10:00:00Z", "url": "https://v"}
    bp, fp = tmp_path / "bandeja.json", tmp_path / "recientes.json"
    fp.write_text(json.dumps({"items": [viejo], "zonas": [], "alertas": []}))
    red = _red(titulo="Las luces de Phoenix son identificadas como bengalas militares",
               resumen=LARGO, estado="explicado como bengalas según la Guardia Nacional")
    monkeypatch.setattr(criba, "_ollama", lambda nota, texto, sesion=None: red)
    r = bandeja.buscar(Sesion(), usar_modelo=True, ahora=AHORA, bandeja_p=bp, feed_p=fp,
                       geo=lambda l: (None, None), cal=CAL, autopublicar=True)
    ids = [i["id"] for i in json.loads(fp.read_text())["items"]]
    assert r["reemplazos"] == ["phoenix-luces"] and "phoenix-luces" not in ids and len(ids) == 1
