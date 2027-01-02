"""Interfaz de línea de órdenes del módulo de vigilancia.

    python -m vigilancia calendarios                 descarga y cachea los calendarios
    python -m vigilancia descarte 2026-11-20 [21:27] revisa una fecha y muestra el resultado
    python -m vigilancia feed                        revisa todo data/recientes.json sin escribirlo
    python -m vigilancia buscar                      busca notas nuevas y deja candidatos en la bandeja
    python -m vigilancia bandeja-md                  imprime la bandeja en Markdown (cuerpo del issue)
    python -m vigilancia ordenes                     aplica /aprobar, /descartar y /retirar de $NEREO_COMENTARIO
    python -m vigilancia informe DIR                 escribe DIR/titulo.txt y DIR/cuerpo.md del informe semanal
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from datetime import date, datetime, timezone

from . import descarte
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

    if orden == "buscar":
        from . import bandeja
        r = bandeja.buscar()
        print(f"Motor: {r['motor']} · notas {r['notas']} · nuevas {r['nuevas']} · al modelo {r['al_modelo']} · "
              f"publicadas {len(r['publicadas'])} · a la bandeja {len(r['agregadas'])} · no pertinentes {r['rechazadas']} · caducadas {len(r['caducadas'])}"
              f" · sin tiempo {r['sin_tiempo']}")
        sa = r["saneo"]
        print(f"Saneo de lo ya publicado: {sa['estado']} estados y {sa['coordenadas']} coordenadas corregidos · "
              f"{len(sa['retiradas'])} duplicados retirados")
        for i in sa["retiradas"]:
            print("  retirada por duplicado:", i)
        for i in r["publicadas"]:
            print("  publicada:", i["id"])
        for i in r["agregadas"]:
            print("  a revisión:", i)
        for e in r["errores"][:20]:
            print("  fuente con error:", e)
        Path(os.environ.get("NEREO_SALIDA", "/tmp/nereo-buscar.json")).write_text(json.dumps(r, ensure_ascii=False))
        return 0

    if orden == "bandeja-md":
        from . import bandeja
        print(bandeja.markdown_bandeja(bandeja.leer_bandeja()))
        return 0

    if orden == "ordenes":
        from . import bandeja
        lineas = []
        for o, ids in bandeja.interpretar_comentario(os.environ.get("NEREO_COMENTARIO", "")):
            if not ids:
                lineas.append(f"`/{o}` sin identificadores: no se hizo nada.")
                continue
            r = bandeja.decidir(o, ids)
            hecho = {"aprobar": "publicados en el visor", "descartar": "quitados de la bandeja",
                     "retirar": "retirados del visor"}[o]
            lineas.append(f"**/{o}** · {len(r['aplicados'])} {hecho}"
                          + (": " + ", ".join(f"`{i}`" for i in r["aplicados"]) if r["aplicados"] else "")
                          + (f" · no encontrados: {', '.join(f'`{i}`' for i in r['desconocidos'])}"
                             if r["desconocidos"] else "")
                          + f" · quedan {r['quedan']} pendientes.")
        print("\n".join(lineas) or "No encontré órdenes /aprobar ni /descartar en el comentario.")
        return 0

    if orden == "informe":
        from . import bandeja, criba, informe
        dest = Path(argv[2] if len(argv) > 2 else "/tmp/nereo-informe")
        dest.mkdir(parents=True, exist_ok=True)
        titulo, cuerpo = informe.armar(bandeja.leer_feed(), usar_modelo=criba.ollama_disponible(),
                                       pendientes=len(bandeja.leer_bandeja()["pendientes"]))
        (dest / "titulo.txt").write_text(titulo, encoding="utf-8")
        (dest / "cuerpo.md").write_text(cuerpo, encoding="utf-8")
        print(titulo)
        return 0

    print(f"orden desconocida: {orden}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
