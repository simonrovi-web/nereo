# NEREO · vigilancia

Ingesta y descarte automáticos del feed de casos recientes. El objetivo es que
el feed siga llenándose sin depender de una sesión de Claude.

Estado: **piezas 1, 2, 3 y 5** construidas. El feed ya se llena solo cada 6 horas.

| # | Pieza | Estado |
|---|---|---|
| 1 | Descarte determinista contra calendarios reales | hecho |
| 2 | Ingesta por RSS (`fuentes.json`) | hecho |
| 3 | Criba y redacción con un modelo abierto (Gemma vía Ollama) | hecho |
| 4 | Detección de oleadas sobre el feed vivo | pendiente |
| 5 | Fusión, poda y commit | hecho |

## Feed autónomo (piezas 2, 3 y 5)

El workflow `vigilancia-feed.yml` corre cada 6 horas en GitHub Actions, gratis
por ser un repositorio público, y no usa ninguna API de pago:

1. **Ingesta** (`fuentes.py`). Lee los RSS de `fuentes.json` y se queda con lo
   publicado en los últimos 3 días que pasa un filtro de palabras clave y que
   no está ya en el feed (misma URL, también entre los `enlaces`, o título casi
   igual).
2. **Criba y redacción** (`criba.py`). Descarga el artículo original y se lo da
   a **Gemma** (pesos abiertos) vía **Ollama**, en la CPU del runner. El modelo
   decide si es un caso concreto y lo redacta en español con salida JSON
   estructurada. Luego se valida: título y resumen dentro de medida, fecha del
   evento que no sea posterior a la publicación ni de hace más de un año, y un
   lugar que aparezca escrito en el artículo. Lo que no cumple se vacía o se
   descarta, nunca se rellena. Revisa hasta 12 artículos por ejecución.
3. **Ubicación** (`geo.py`). Coordenadas con Nominatim de OpenStreetMap, una
   petición por segundo y caché en `data/descarte/geocache.json`.
4. **Descarte**. La pieza 1, sin cambios.
5. **Fusión** (`feed.py`). Las entradas llevan `"por": "auto"`; las de la tarea
   de Claude o hechas a mano no se tocan nunca. El feed se poda a 120 entradas,
   empezando por las automáticas más antiguas. Si `main` avanzó mientras corría,
   se vuelve a fusionar el mismo lote sobre la versión publicada.

Si Ollama no responde, no se publica nada: ninguna entrada llega al feed sin
pasar por el modelo. En una rama que no sea `main`, el workflow corre en modo
de prueba y muestra en el resumen lo que habría agregado.

Las entradas automáticas son más escuetas que las de la tarea de Claude: no
cruzan varias fuentes ni buscan la explicación por su cuenta. Se puede tener
las dos a la vez.

**Sobre las fuentes.** Por defecto se descubre con el RSS de Bing Noticias,
porque entrega el enlace directo al artículo. Sus condiciones lo limitan a un
uso personal y no comercial: NEREO solo lo usa para descubrir, no republica sus
resultados, enlaza siempre al original y escribe su propio resumen. GDELT, que
son datos abiertos, se probó y limita a una petición cada 5 segundos por IP,
algo que no se puede garantizar desde runners compartidos. Se puede agregar
cualquier RSS de un medio u organismo a `fuentes.json`.

## Qué hace el descarte

Cruza la fecha de un caso con dos calendarios y anota **solo coincidencias que
existen**, cada una con la URL que la respalda:

- **Lanzamientos orbitales** · [Launch Library 2](https://ll.thespacedevs.com/2.3.0/launches/)
  de The Space Devs. Ventana de ±1 día para un lanzamiento cualquiera y de hasta
  72 h para Starlink, porque el tren de satélites se ve las noches siguientes.
- **Lluvias de meteoros** · el panorama semanal de la
  [American Meteor Society](https://www.amsmeteors.org/articles/), que es la
  misma página que se consultaba a mano. Los panoramas se descubren por el
  archivo mensual del sitio (`/AAAA/MM/`); si eso falla se construye la URL de
  la semana —van de sábado a viernes— y **se comprueba pidiéndola**, y como
  último recurso se raspa el índice de artículos. La API REST de WordPress se
  probó y no existe en ese sitio: devuelve 404.

Devuelve el campo `descarte` en el formato que ya usa el feed, más
`descarteRevisado`, que solo es `true` si el caso tenía fecha de evento y algún
calendario respondió.

## Decisiones que conviene conocer

- **Una sola petición a Launch Library por ejecución.** El nivel gratuito son 15
  por hora y por IP, y la IP del runner de GitHub Actions se comparte con otros
  usuarios. Por eso se pide la última página de lanzamientos pasados y se filtra
  en local, en vez de usar filtros de fecha de la API.
- **No se embarca ninguna tabla de lluvias escrita de memoria.** Lo que se
  publica sale de la página descargada. Si la tabla cambia de forma y no se
  reconoce, el módulo devuelve vacío con una nota, nunca una suposición.
- **Todo lo descargado se cachea** en `data/descarte/`. Si una fuente cae o
  agota la cuota, se usa la caché y se dice que es caché.
- **Sin fecha de evento no hay descarte.** Se devuelve lista vacía y
  `descarteRevisado: false`, que es lo que la regla pide.
- **Pertinencia antes que exhaustividad.** Una coincidencia que no puede
  explicar el caso es ruido, no rigor. Por eso:
  - a una entrada con `rareza` de mar, montaje o natural no se le aplica
    descarte por calendario — un cohete no explica un varamiento de cachalotes,
    un video hecho con IA ni un halo solar;
  - un lanzamiento solo se adjunta si pudo verse desde donde se reportó el caso.
    El techo son 2.500 km, deliberadamente generoso: sirve para descartar lo
    imposible, no para afirmar que algo sí se vio, y la distancia real va escrita
    en el detalle. Starlink queda fuera de ese filtro, porque un tren se ve a
    miles de kilómetros del sitio de lanzamiento.
  - Sobre el feed actual esto baja las coincidencias de 57 a 42 y deja limpios
    ocho casos que recibían cohetes sin sentido.

## Uso

```bash
pip install -r vigilancia/requirements.txt
python -m vigilancia calendarios              # descarga y cachea los calendarios
python -m vigilancia descarte 2026-11-20      # revisa una fecha (hora opcional: 21:27)
python -m vigilancia feed                     # revisa todo data/recientes.json sin escribirlo
python -m vigilancia ingesta --seco           # busca casos nuevos con Ollama local, sin escribir
python -m pytest -q vigilancia/tests          # 66 pruebas, todas sin red
```

El workflow `vigilancia-descarte.yml` corre lo mismo a diario y refresca la
caché. Por ahora **solo informa**: no escribe en `data/recientes.json`, para
poder comparar su criterio con el del descarte hecho a mano antes de confiarle
el feed.
