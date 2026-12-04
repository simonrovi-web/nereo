"""Interfaz de línea de órdenes del módulo de vigilancia.

    python -m vigilancia calendarios                 descarga y cachea los calendarios
    python -m vigilancia descarte 2026-11-20 [21:27] revisa una fecha y muestra el resultado
    python -m vigilancia feed                        revisa todo data/recientes.json sin escribirlo
    python -m vigilancia ingesta [--seco] [--salida nuevos.json]
                                                     busca casos nuevos, los criba con el modelo
                                                     abierto y los agrega al feed (--seco: no escribe)
    python -m vigilancia fusionar nuevos.json        agrega al feed un lote ya cribado
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone

from . import descarte
from . import feed as feed_mod
from .config import CFG


def _imprimir(x):
    print(json.dumps(x, ensure_ascii=False, indent=2))


def _calendarios(dia=None):
    cal = descarte.calendarios(dia)
    lan, met = cal["lanzamientos"], cal["meteoros"]
    print(f"Lanzamientos: {len(lan.get('lanzamientos', []))} ({lan.get('origen')})"
          f" · obtenido {lan.get('obtenido')}")
    print(f"Lluvias:      {len(met.get('lluvias', []))} ({met.get('origen')})"
          f" · {met.get('url')}")
    for n in cal["notas"]:
        print("  nota:", n)
    return cal


def main(argv: list[str]) -> int:
    orden = argv[1] if len(argv) > 1 else "calendarios"

    if orden == "calendarios":
        _calendarios()
        return 0

    if orden == "descarte":
        if len(argv) < 3:
            print("falta la fecha: python -m vigilancia descarte 2026-11-20 [21:27]", file=sys.stderr)
            return 2
        f = argv[2]
        hora = argv[3] if len(argv) > 3 else None
        cal = _calendarios(date.fromisoformat(f))
        print()
        _imprimir(descarte.revisar(cal, f, hora))
        return 0

    if orden == "feed":
        p = CFG.cache.parent / "recientes.json"
        if not p.exists():
            print(f"no existe {p}", file=sys.stderr)
            return 2
        feed = json.loads(p.read_text(encoding="utf-8"))
        cal = _calendarios()
        print()
        con = sin_fecha = no_aplica = coincidencias = 0
        for it in feed.get("items", []):
            r = descarte.revisar(cal, it.get("fechaEvento", ""), None,
                                 it.get("lat"), it.get("lon"), it.get("rareza"))
            if r["descarteRevisado"]:
                con += 1
                coincidencias += len(r["descarte"])
                if r["descarte"]:
                    print(f"· {it['id']}  ({it.get('fechaEvento')})")
                    for c in r["descarte"]:
                        print(f"    [{c['tipo']}] {c['detalle'][:120]}…")
            elif it.get("rareza") in CFG.rarezas_sin_descarte:
                no_aplica += 1
            else:
                sin_fecha += 1
        print(f"\n{con} casos revisados con {coincidencias} coincidencias · "
              f"{sin_fecha} sin fecha de evento · "
              f"{no_aplica} de rareza a la que no aplica.")
        return 0

    if orden == "ingesta":
        return _ingesta(seco="--seco" in argv, salida=_opcion(argv, "--salida"))

    if orden == "fusionar":
        if len(argv) < 3:
            print("falta el archivo: python -m vigilancia fusionar nuevos.json", file=sys.stderr)
            return 2
        nuevas = json.loads(open(argv[2], encoding="utf-8").read())
        f, k = feed_mod.fusionar(feed_mod.leer(), nuevas)
        if k:
            feed_mod.escribir(f)
        print(f"{k} entradas nuevas fusionadas en data/recientes.json")
        return 0

    print(f"orden desconocida: {orden}", file=sys.stderr)
    return 2


def _opcion(argv, nombre):
    return argv[argv.index(nombre) + 1] if nombre in argv and argv.index(nombre) + 1 < len(argv) else None


def _ingesta(seco: bool, salida: str | None) -> int:
    """Piezas 2, 3 y 5: descubre, criba con el modelo abierto, ubica, descarta y fusiona."""
    from . import criba, fuentes, geo

    actual = feed_mod.leer()
    items = actual.get("items", [])
    cands = [c for c in fuentes.descubrir() if not feed_mod.es_duplicado(c, items)]
    print(f"Candidatos nuevos tras filtro y duplicados: {len(cands)}")
    nuevas: list[dict] = []

    if not cands:
        pass
    elif not criba.disponible():
        print(f"Ollama no responde en {CFG.ollama_url}: no se publica nada sin pasar por el modelo.")
    else:
        cal = descarte.calendarios()
        cache = geo._cache()
        ahora = datetime.now(timezone.utc)
        revisados = 0
        # Lo que el modelo ve como "ya registrado": lo reciente del feed y lo aceptado en esta
        # ejecución. Así reconoce el mismo hecho aunque otro medio lo cuente con otras palabras.
        previos = feed_mod.recientes(items, ahora)
        for c in cands:
            if revisados >= CFG.max_candidatos:
                break
            art = criba.articulo(c["url"])
            if not art:
                print(f"  · sin texto legible  {c['url']}")
                continue
            revisados += 1
            registrados = [f"{p['titulo']} ({p.get('lugar', '')}, {p.get('fechaEvento') or p['fechaPub'][:10]})"
                           for p in previos + nuevas]
            try:
                r = criba.preguntar(c, art, registrados)
            except Exception as e:
                print(f"  · el modelo falló ({e.__class__.__name__})  {c['url']}")
                continue
            campos, motivo = criba.validar(r, c, art["texto"], len(registrados))
            if not campos:
                print(f"  ✗ {motivo}  · {c['titulo'][:80]}")
                continue
            i = campos["duplicaDe"]
            if i >= 0:
                previa = (previos + nuevas)[i]
                if i >= len(previos):         # aceptado en esta misma ejecución: va como enlace
                    previa["enlaces"].append([f"{campos['titulo']} ({c['fuente']})", c["url"]])
                print(f"  ≈ mismo hecho que «{previa['titulo'][:70]}»")
                continue
            # segunda red: pregunta de sí o no contra lo del mismo país y fechas cercanas
            borrador = {**campos, "fechaPub": c["fechaPub"]}
            previa = None
            for o in feed_mod.parecidos(borrador, campos["pais"], nuevas + previos):
                try:
                    if criba.mismo_hecho(borrador, o):
                        previa = o
                        break
                except Exception as e:
                    print(f"  · comparación fallida ({e.__class__.__name__})")
            if previa:
                if any(previa is x for x in nuevas):
                    previa["enlaces"].append([f"{campos['titulo']} ({c['fuente']})", c["url"]])
                print(f"  ≈ mismo hecho que «{previa['titulo'][:70]}» (comparación directa)")
                continue
            coord = geo.ubicar(campos["lugar"], campos["pais"], cache, alternativa=campos["lugarTexto"])
            d = descarte.revisar(cal, campos["fechaEvento"], None,
                                 coord[0] if coord else None, coord[1] if coord else None,
                                 campos["rareza"] or None)
            n = feed_mod.entrada(c, campos, coord, d, ahora)
            previa = next((p for p in nuevas if feed_mod.es_duplicado(n, [p])), None)
            if previa:
                previa["enlaces"].append([f"{n['titulo']} ({n['fuente']})", n["url"]])
                print(f"  ≈ mismo caso que «{previa['titulo'][:60]}»")
                continue
            nuevas.append(n)
            print(f"  ✓ {n['titulo']}  · {n['lugar']}" + (f" ({coord[0]}, {coord[1]})" if coord else " (sin coordenada)"))
        geo.guardar_cache(cache)

    if salida:
        with open(salida, "w", encoding="utf-8") as fh:
            json.dump(nuevas, fh, ensure_ascii=False, indent=1)
    if seco:
        print(f"\nModo de prueba: {len(nuevas)} entradas listas, data/recientes.json sin tocar.")
        return 0
    f, k = feed_mod.fusionar(actual, nuevas)
    if k:
        feed_mod.escribir(f)
    print(f"\n{k} entradas nuevas en data/recientes.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
