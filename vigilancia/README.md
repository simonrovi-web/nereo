# NEREO · vigilancia

Ingesta y descarte automáticos del feed de casos recientes. El objetivo es que
el feed siga llenándose sin depender de una sesión de Claude.

Estado: **las cinco piezas** construidas, todas gratuitas: GitHub Actions en un
repo público, un modelo abierto servido por Ollama y fuentes que no piden clave.

| # | Pieza | Módulo | Estado |
|---|---|---|---|
| 1 | Descarte determinista contra calendarios reales | `descarte.py` | hecho |
| 2 | Ingesta por Google News y Bing News RSS (es, en, pt) | `ingesta.py` | hecho |
| 3 | Criba y redacción con un modelo abierto (Ollama · gemma4:e4b) | `criba.py` | hecho |
| 4 | Detección de oleadas sobre el feed publicado | `oleadas.py` | hecho |
| 5 | Bandeja de revisión, aprobación, poda y commit | `bandeja.py` | hecho |
| + | Informe semanal como issue de GitHub | `informe.py` | hecho |

## Cómo circula un caso

```
Google News / Bing News (RSS) ──▶ criba por palabras clave ──▶ gemma4 (Ollama, CPU)
   2 veces al día                    sin red ni modelo           ¿pertinente? redacta en español
                                                                 cifras comprobadas contra la nota
                                                                          │
                     Nominatim (coordenadas aproximadas) + descarte ◀─────┘
                                          │
          pasa todos los controles ──▶ se publica solo en «ÚLTIMOS VIDEOS»
          dudoso ──▶ data/bandeja.json ──▶ issue «bandeja» (aviso por correo)
                                          │
              el dueño comenta /aprobar id, /descartar id o /retirar id
                                          │
                     data/recientes.json ──▶ oleadas ──▶ GitHub Pages (visor)
                                          │
                     lunes: informe semanal ──▶ issue «informe» (correo)
```

- **Publicación automática con controles.** Una entrada se publica sola en
  «ÚLTIMOS VIDEOS» solo si la redactó el modelo (no la plantilla), todas sus
  cifras aparecen en la nota, la nota menciona video o grabación, la redacción
  no es trivial y, si es un posible montaje, hay un desmentido atribuido. Como
  mucho 8 por ejecución. Sale marcada «redacción automática» y se retira con
  `/retirar id`. Lo que no pasa queda en la bandeja con el motivo, y las cifras
  dudosas se muestran con ⚠️. `NEREO_AUTOPUBLICAR=0` apaga la publicación
  automática.
- **Coordenadas solo si son fiables.** Cada parte del lugar tiene que aparecer
  en el resultado de Nominatim, y solo se aceptan resultados de nivel
  departamento o más fino. Sin eso, la entrada va sin coordenadas.
- **Duplicados.** Si título, lugar y resumen comparten la mitad de las palabras
  significativas con una entrada de los últimos 10 días, el candidato va a la
  bandeja como posible duplicado.
- **Saneo automático.** Al empezar cada búsqueda se vuelven a aplicar los
  controles vigentes a lo que ya publicó o dejó en espera la propia búsqueda:
  estado, coordenadas y un solo registro por caso. Entre dos entradas del mismo
  caso se queda la que trae explicación o desmentido. Así una mejora de los
  controles corrige también lo anterior sin tocar los datos a mano.
- **Sin Ollama no se cae.** Si el modelo no arranca, la criba sigue por palabras
  clave y el candidato conserva el titular original, marcado `motor: plantilla`.
- **Memoria de lo visto.** Cada nota procesada deja su huella en
  `bandeja.json → vistos` (45 días) para no gastar el modelo dos veces en ella.
  Un candidato sin revisar caduca a los 14 días.
- **El informe no inventa.** Las cifras y la escaleta las calcula Python; el
  modelo solo escribe el párrafo DESTACADO, y si alguna de sus cifras no está en
  los datos el párrafo se omite.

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
python -m vigilancia buscar                   # busca y deja candidatos en data/bandeja.json
python -m vigilancia bandeja-md               # la bandeja en Markdown
NEREO_COMENTARIO="/aprobar id" python -m vigilancia ordenes
python -m vigilancia informe /tmp/informe     # titulo.txt y cuerpo.md del informe semanal
python -m pytest -q vigilancia/tests          # 84 pruebas, todas sin red
```

Para usar el modelo en local: `ollama pull gemma4:e4b && ollama serve`. Sin
Ollama, todo funciona con la criba por palabras clave.

Workflows:

| Archivo | Cuándo | Qué hace |
|---|---|---|
| `vigilancia-busqueda.yml` | 08:17 y 20:17 (Chile, verano) | busca, redacta y actualiza el issue «bandeja» |
| `vigilancia-bandeja.yml` | al comentar en el issue «bandeja» | aplica `/aprobar`, `/descartar` y `/retirar` del dueño |
| `vigilancia-informe.yml` | lunes 07:57 (Chile, verano) | abre el issue «informe» con el resumen semanal |
| `vigilancia-descarte.yml` | a diario | refresca la caché de calendarios |

El workflow `vigilancia-descarte.yml` corre lo mismo a diario y refresca la
caché. Por ahora **solo informa**: no escribe en `data/recientes.json`, para
poder comparar su criterio con el del descarte hecho a mano antes de confiarle
el feed.
