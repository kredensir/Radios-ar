# Herramientas de Radios-ar

Pipeline en Python para descubrir radios argentinas, verificar sus streams y
aplicarlas al catálogo `*/data/radios.json` manteniendo el formato que consume
la app Argento vía jsDelivr.

El núcleo usa **sólo la biblioteca estándar** (Python 3.10+; en CI se usa 3.12).
La única fuente con dependencias opcionales es `radios_argentinas`
(Playwright + BeautifulSoup), que viene deshabilitada.

## Estructura

| Archivo | Rol |
|---|---|
| `tools/run.py` | CLI con los subcomandos `discover`, `check` y `apply`. |
| `tools/common.py` | Normalización, provincias, categorías, índice y deduplicación del catálogo. |
| `tools/verify.py` | Verificación de streams: HTTP, content-type, playlists `.pls`/`.m3u`, HLS e ICY. |
| `tools/net.py` | HTTP con `urllib` y workaround `prefer_ipv4()` para Windows. |
| `tools/sources.json` | Configuración de fuentes. |
| `tools/sources/` | Parsers de cada fuente (`radio_browser`, `gist_tsv`, `myradioenvivo`, `generic_html`, `radoxo`, `streema`, `radios_argentinas`). |
| `tools/THIRD_PARTY_NOTICES.md` | Atribución a `camammoli/radio` (MIT) y fuentes de datos. |

## Flujo recomendado

```bash
# 1. Descubrir, deduplicar y verificar candidatas
python -m tools.run discover --out-dir candidates --max-candidates 200 \
  --require-image --require-categories

# 2. Revisar candidates/report.md y candidates/candidates.json
#    (candidatas verificadas, fallidas, duplicados y errores de fuentes)

# 3. Simular la aplicación al catálogo
python -m tools.run apply candidates/candidates.json --dry-run

# 4. Aplicar sólo las verificadas OK
python -m tools.run apply candidates/candidates.json --only-verified \
  --require-image --require-categories

# 5. Revisar el diff y commitear / abrir PR
git diff
```

Para una prueba rápida:

```bash
python -m tools.run discover --sources myradioenvivo --max-candidates 5 --out-dir candidates-local
python -m tools.run check --province caba --limit 5 --out-dir health-local
```

Los archivos de salida de `discover` y `check` son artefactos: no hace falta
commitearlos salvo que se quiera archivar el reporte (el workflow de crawl sí
lo hace dentro del PR).

## `discover`

Ejecuta las fuentes habilitadas (o las indicadas con `--sources`), fusiona
candidatas que comparten URL de stream, las deduplica contra el catálogo y
verifica los streams.

| Opción | Default | Uso |
|---|---|---|
| `--out-dir` | `candidates` | Escribe `candidates.json` y `report.md`. |
| `--max-candidates` | `200` | Máximo de candidatas a verificar; `0` = sin límite. |
| `--sources` | todas las habilitadas | Lista separada por coma: `radio_browser,gist_tsv,myradioenvivo,generic_html,radoxo,streema,radios_argentinas`. |
| `--config` | `tools/sources.json` | Ruta alternativa de configuración. |
| `--workers` | `16` | Hilos de verificación. |
| `--timeout` | `6` | Timeout por stream en segundos. |
| `--require-image` | desactivado | Descarta candidatas sin imagen `https://` válida antes de verificar. |
| `--require-categories` | desactivado | Exige categoría; las candidatas sin géneros reconocidos reciben el fallback `otros`. |
| `--include-without-province` | desactivado | Incluye candidatas sin provincia no argentinas en la verificación (las argentinas se asignan a `buenosaires`). |

Detalles:

- **Fusión por URL de stream** (`stream_key` normaliza esquema, host, puerto
  por defecto, query y `/`/`;` finales). Prioridad:
  `radio_browser > gist_tsv > myradioenvivo > generic_html > radoxo > streema > radios_argentinas`.
  Se conserva la candidata de mayor prioridad y se completan huecos (imagen,
  provincia, ciudad, web, categorías, fuentes) con las demás.
- **Categoría provisional**: si después de fusionar todas las fuentes una
  candidata sigue sin categorías reconocidas, se le asigna `otros` (en vez de
  descartarla). El reporte muestra cuántas candidatas evaluadas quedaron con
  esa categoría para recategorizarlas manualmente.
- **Limpieza de nombres**: `clean_station_name` quita metadatos pegados por las
  fuentes (país, `(AAC Stream)`, eslóganes o ubicación tras ` - `, códigos de
  llamada/frecuencia) sin tocar el nombre si no hay sufijos claros. Se aplica
  al fusionar y al aplicar, y es idempotente.
- **Deduplicación por provincia**: la identidad principal es la **URL de
  stream** normalizada (`stream_key`). Si un stream ya existe en el catálogo
  de la misma provincia o en la tanda, la candidata se descarta (`duplicates`,
  sección "Duplicados descartados por stream"). Si el mismo stream aparece en
  otra provincia distinta, se acepta: una misma radio puede replicarse para la
  app dedicada a esa provincia. `buenosaires` y `caba` comparten alcance AMBA
  (se tratan como la misma área), por lo que un stream existente en una de las
  dos se descarta en la otra. Las candidatas argentinas sin provincia se
  asignan a `buenosaires` antes del dedupe, por lo que se comparan contra
  `buenosaires`/`caba` (AMBA); las candidatas sin provincia no argentinas se
  comparan contra todo el catálogo.
- **Mismo nombre con otro stream**: no se descarta en silencio. Se marca
  `possible_duplicate` (sección "Posibles duplicadas por nombre con stream
  distinto" del reporte) porque puede ser la misma emisora con otra URL o una
  radio homónima distinta. Se verifica y se ordena al final (si el límite
  recorta, primero van las candidatas sin conflicto). Con `apply
  --update-streams` se fusiona como stream alternativo de la radio existente
  (ver más abajo); sin esa opción `apply` la omite salvo
  `--include-name-duplicates`.
- La comparación de nombres usa `name_key` (exacto o contenido con límite de
  palabras), variedades sin frecuencia (`FM 99.9`, `AM 750`, `LRA7`, etc.) y
  typos de una letra en marcas de una palabra (`Radio Disney` vs
  `Disnep FM 94.3`). Si ambas declaran frecuencias explícitas distintas no se
  marcan como posibles duplicadas (permite repetidoras como las de Radio
  UNER). La comparación también es por provincia: en `buenosaires` se compara
  contra `caba` y viceversa (AMBA), pero el mismo nombre en otra provincia no
  se marca como posible duplicada. Si la candidata no tiene provincia y no es
  argentina, se compara contra todo el catálogo.
- **Sin provincia**: las candidatas argentinas sin `province_dir` se asignan
  automáticamente a `buenosaires` (con `province_fallback: true`) para no
  perderlas; el reporte muestra cuántas quedaron así. Si una fuente informa un
  país distinto de Argentina, la candidata no se asigna y, por defecto, no se
  verifica ni consume `--max-candidates` (se cuenta en el resumen); usar
  `--include-without-province` para incluirla.
- **Orden y límite**: primero candidatas con provincia, imagen `https://`,
  categorías y stream `https://`; luego prioridad de fuente, clicks/votes de
  Radio-Browser y nombre. El límite se aplica después de deduplicar y filtrar.
  Si hay posibles duplicadas por nombre (candidatas a actualizar el stream de
  una radio existente), se reserva hasta un 25% de `--max-candidates` para
  verificarlas; el resto se completa con candidatas nuevas y, si faltan, con
  más posibles duplicadas.
- **Verificación**: adjunta `verification` (ok, status, error, content_type,
  codec, bitrate, icy, final_url, checked_url, elapsed_ms), `verified` y
  `resolved_url`. Las candidatas con error también se guardan en
  `candidates.json` para diagnóstico.
- **`resolved_url`** sólo difiere de `stream` cuando se resolvió un `.pls` o
  `.m3u`. Si un `.m3u8` o un stream redirige por HTTP a una URL con token
  temporal, se conserva la URL original de la fuente.
- `report.md` incluye resumen, candidatas verificadas (con nota si son posibles
  duplicadas), candidatas con error, posibles duplicadas por nombre con stream
  distinto y duplicados descartados por stream.

## `check`

Revisa la salud de los streams del catálogo actual (`stream` y `stream_2` a
`stream_7` de cada radio; el campo `video` no se revisa).

| Opción | Default | Uso |
|---|---|---|
| `--out-dir` | `health` | Escribe `health.json` y `health-report.md`. |
| `--province` | todas | Carpeta (`caba`, `cordoba`, …) o nombre de provincia (`Córdoba`, `Entre Ríos`, …). |
| `--limit` | `0` | Máximo de radios a revisar; `0` = todas. |
| `--offset` | `0` | Desplazamiento inicial sobre la lista de radios. |
| `--workers` | `16` | Hilos de verificación. |
| `--timeout` | `6` | Timeout por stream en segundos. |
| `--fail-on-error` | desactivado | Devuelve código 1 si hay streams caídos o radios sin stream. |
| `--fix-stream-order` | desactivado | Reordena los campos `stream*` de cada radio para dejar primero los que funcionan y conservar los caídos como alternativos (`stream_2`…). Escribe `*/data/radios.json`. |
| `--dry-run` | desactivado | Con `--fix-stream-order`, calcula y reporta los reordenamientos sin escribir el catálogo. |

`health.json` contiene `stats`, `by_province`, `failures`, `promoted` y el
detalle por radio. `health-report.md` tiene el resumen, la tabla por provincia,
la lista de streams con error y los streams reordenados/promovidos.

Con `--fix-stream-order`, si el `stream` principal falla pero un alternativo
(`stream_2`…) funciona, se promueve el primero que funcione a `stream` y se
reubican los demás: primero todos los que responden OK (en su orden original) y
después los caídos (también en su orden original), conservando la URL vieja
hasta el máximo de 7 campos (`stream` + `stream_2`..`stream_7`). Si el stream
principal ya funciona, no se cambia nada.

## `apply`

Inserta candidatas desde un JSON (normalmente `candidates.json`) en el
`*/data/radios.json` de su `province_dir`.

| Opción | Default | Uso |
|---|---|---|
| `input` | — | Ruta a `candidates.json` o a una lista JSON de candidatas. |
| `--dry-run` | — | Muestra qué se agregaría sin escribir archivos. |
| `--only-verified` | activado | Aplica sólo candidatas con verificación OK. |
| `--include-unverified` | — | Incluye también candidatas con verificación fallida. |
| `--province` | todas | Limita la aplicación a una provincia. |
| `--zone` | automático | Zona destino. Si se omite: si el archivo tiene una sola zona, usa esa; si tiene varias, usa `"Otras"`. |
| `--default-province-dir` | `buenosaires` (argentinas) | Carpeta destino para candidatas sin provincia; si se indica, reemplaza el fallback `buenosaires`. |
| `--require-image` | desactivado | Omite candidatas sin imagen `https://` válida. |
| `--require-categories` | desactivado | Exige categoría; si no hay reconocidas se guarda el fallback `otros`. |
| `--include-name-duplicates` | desactivado | Incluye candidatas con nombre similar a una existente pero stream distinto como radios nuevas. |
| `--update-streams` | desactivado | Fusiona candidatas verificadas con nombre similar en la radio existente: agrega el stream nuevo como alternativo y deja primero los que funcionan, conservando la URL anterior. |
| `--timeout` | `6` | Timeout (segundos) al reverificar los streams existentes cuando se usa `--update-streams`. |

Reglas de aplicación:

- Revalida duplicados contra el catálogo del momento: descarta streams ya
  existentes en la misma provincia (o en AMBA para `caba`/`buenosaires`) y
  permite replicar el mismo stream en otras provincias. Por defecto omite las
  candidatas con nombre similar pero stream distinto dentro de la misma
  provincia/AMBA (incluyendo nombres sin frecuencia) como posibles duplicadas;
  usar `--include-name-duplicates` para forzarlas. Aplica la misma limpieza de
  nombre que `discover`.
- Con `--update-streams`, una candidata verificada con nombre similar a una
  radio existente en la misma provincia/AMBA no crea un ítem nuevo: se fusiona
  en esa radio (si el emparejamiento es único; si hay varias radios parecidas
  se omite como ambigua). Se reverifican los streams actuales de la radio y se
  reordenan los campos `stream`, `stream_2`…: primero los que funcionan (en su
  orden original, agregando el nuevo al final de ese grupo si corresponde) y
  después los caídos, conservando la URL anterior como respaldo hasta el máximo
  de 7 campos. Si el stream principal viejo falla y el nuevo funciona, el nuevo
  pasa a ser `stream` y el viejo queda como `stream_2`; si el viejo sigue
  funcionando, se mantiene primero y el nuevo se agrega como alternativo. No se
  actualiza con streams no verificados ni se modifican `id`, `name`, `image`,
  `city`, `province` ni `categories`.
- Si una candidata argentina no tiene provincia reconocida, se aplica en
  `buenosaires` (salvo que se pase `--default-province-dir`).
- `id`: `<carpeta>-<slug-del-nombre>`, con sufijo `-2`, `-3`, … si ya existe.
- Campos del ítem: `id`, `name`, `image`, `city`, `province`, `stream`,
  `categories` y `web` sólo si es una URL `http(s)://`.
- `province` usa el nombre canónico de la provincia en el catálogo (CABA usa
  `"Buenos Aires"`, igual que los ítems existentes de `caba`).
- `city` usa el valor de la candidata; si falta, `CABA` para `caba` y el
  nombre de la provincia para el resto.
- `image`: se acepta sólo `https://`; si falta queda `""` (la app muestra su
  placeholder).
- `categories`: sólo categorías conocidas por Argento (`CATEGORY_STEMS`:
  `noticias`, `deportes`, `musica`, `folklore`, `tropical`, `religion`,
  `comunidad`, `cultura`) más el fallback provisional `otros` cuando ninguna
  categoría es reconocida.
- `stream`: usa `resolved_url` si está verificada; si no, `stream`.
- Escribe el JSON con indentación de 4 espacios y saltos LF; con
  `core.autocrlf` el diff de Git queda limitado a las radios nuevas.

## Fuentes y `tools/sources.json`

```json
{
  "radio_browser": { "enabled": true, "countries": ["AR"], "limit": 10000, "timeout": 30 },
  "gist_tsv": { "enabled": true, "url": "https://gist.githubusercontent.com/camammoli/.../radios_argentinas_mammoli.txt", "timeout": 25 },
  "myradioenvivo": { "enabled": true, "max_pages": 3, "delay": 0.4, "timeout": 20 },
  "generic_html": { "enabled": true, "timeout": 20, "sites": [] },
  "radoxo": { "enabled": true, "base_url": "https://radoxo.com/argentina", "provinces": [], "max_pages": 0, "delay": 1.0, "timeout": 25 },
  "streema": { "enabled": true, "base_url": "https://streema.com/radios/country/Argentina", "provinces": [], "max_pages": 0, "max_stations": 200, "skip_known": true, "delay": 1.0, "timeout": 25 },
  "radios_argentinas": { "enabled": false, "limit_radios": 50, "limit_provinces": 0, "max_pages": 20, "timeout": 40, "settle_delay": 2.0, "concurrency": 2, "headless": true }
}
```

### `radio_browser`

API pública de [Radio-Browser](https://www.radio-browser.info/). Descubre
espejos con `https://all.api.radio-browser.info/json/servers` y usa fallbacks
(`de1`, `fi1`, `nl1`, `at1`). Consulta `countrycode=AR` con `hidebroken=true`,
mapea `tags` a categorías de Argento, toma `state` como provincia, favicon
sólo si es `https://` y `homepage` como `web`.

### `gist_tsv`

Gist público de `camammoli` con líneas `URL<TAB>Nombre<TAB>Provincia`. Aporta
provincia aunque no traiga logo, web ni categorías.

### `myradioenvivo`

Páginas públicas `/radios-en-vivo`, `/radios-en-vivo/2` y `/radios-en-vivo/3`
(54 radios cada una; las páginas 4+ redirigen). El stream viene en base64 en
`data-src`. La página de listado **no informa provincia ni ciudad**, por lo que
esas candidatas quedan con `province_dir: ""` y reciben el fallback
`buenosaires` al fusionar/aplicar (salvo `--default-province-dir`). Usa un
`delay` bajo (`0.4` s) para no castigar el sitio.

### `generic_html`

Parser heurístico para sitios propios. Se configuran sitios en `sites`:

```json
{
  "generic_html": {
    "enabled": true,
    "timeout": 20,
    "sites": [
      {
        "name": "Radio Ejemplo",
        "url": "https://radioejemplo.com.ar/",
        "province": "Córdoba",
        "city": "Villa Carlos Paz",
        "web": "https://radioejemplo.com.ar/",
        "categories": ["musica", "noticias"]
      }
    ]
  }
}
```

- `url` o `urls` (lista) son las páginas a recorrer; `name`, `province`,
  `city`, `web` y `categories` son valores por defecto para las radios
  encontradas.
- Sin `stream_regex`, busca URLs de audio en `href`, `src` y atributos
  `data-*` (extensiones `.mp3`, `.aac`, `.m3u8`, `.ogg`, `.opus`, `.flac`,
  `.pls`, `.m3u`, o hosts que contengan `stream`, `icecast`, `shoutcast`,
  `listen`, `audio`, `broadcast`) y también `data-src` en base64. El nombre se
  infiere del texto cercano, así que para sitios reales conviene usar
  `stream_regex`.
- `stream_regex` se evalúa con `re.IGNORECASE | re.DOTALL`. Usa grupos
  nombrados `stream` y, opcionalmente, `name` (o los grupos 1 y 2):

```json
"stream_regex": "data-stream=\"(?P<stream>https?://[^\"]+)\"[^>]*>(?P<name>[^<]+)<"
```

### `radoxo`

Directorio público [Radoxo](https://radoxo.com/argentina). Se recorren los
listados HTML por provincia (24 provincias, incluida CABA), de forma
secuencial y con una pausa (`delay`, por defecto 1 s) entre requests. No se
usan `/api/` ni endpoints deshabilitados por `robots.txt`.

De la página de listado se toman nombre, stream, logo (`cdn.radoxo.com`),
géneros (mapeados a las categorías de Argento), ciudad y frecuencia
(`data-station-second-line`); la provincia se asigna según el listado
provincial. En CABA la ciudad se normaliza a `"CABA"`. El campo `web` queda
vacío porque la URL de la estación en Radoxo no es su sitio oficial.

Claves de configuración: `base_url`, `provinces` (vacío = todas; acepta slugs
de Radoxo o carpetas del catálogo, por ejemplo `["caba", "cordoba"]`),
`max_pages` (por provincia; `0` = todas las páginas), `delay` y `timeout`.
Con ~2.857 radios el recorrido completo son ~58 páginas, por lo que tarda
alrededor de un minuto.

### `streema`

Directorio público [Streema](https://streema.com/radios/country/Argentina). Se
recorren los listados HTML por estado/provincia (Buenos Aires, Córdoba, Santa
Fe, etc.) y, para cada estación seleccionada, su página pública para obtener el
stream. Todo es secuencial y con una pausa (`delay`, por defecto 1 s) entre
requests; no se usan `/api/` ni rutas deshabilitadas por `robots.txt`.

De la página de estación se toman nombre, stream (comprimido en el payload de
Nuxt y decodificado localmente), logo (`static-media.streema.com`), géneros
(mapeados a las categorías de Argento), ciudad, provincia/estado y sitio web.
Los estados que no son provincias (Rosario, La Matanza) se asignan a su
provincia; los desconocidos quedan sin provincia y reciben el fallback
`buenosaires`.

Streema tiene ~5.000 radios argentinas y el stream sólo aparece en la página de
cada estación, por lo que la fuente es más lenta que Radoxo. Claves de
configuración: `base_url`, `provinces` (vacío = todas; acepta slugs de estado o
carpetas del catálogo), `max_pages` (por estado; `0` = todas las páginas),
`max_stations` (máximo de páginas de estación a consultar; `0` = sin límite,
no recomendado), `skip_known` (por defecto `true`: omite estaciones cuyo nombre
ya existe en la misma provincia/AMBA para avanzar con las nuevas en cada
corrida), `delay` y `timeout`.

### `radios_argentinas` (opcional, Playwright)

`radios-argentinas.org` cifra los streams en el HTML (`radio-streams-json`),
por lo que la URL real se captura de las peticiones de red al pulsar el
reproductor. La fuente viene **deshabilitada**. Para usarla:

```bash
pip install playwright beautifulsoup4
playwright install chromium
```

y cambiar `"enabled": false` por `true` en `tools/sources.json`. Claves de
configuración: `limit_radios` (por provincia, `0` = todas), `limit_provinces`
(`0` = todas), `province_slug`/`province` para una sola provincia,
`max_pages`, `timeout` (segundos), `settle_delay`, `concurrency` y `headless`.
Es una fuente lenta (abre una página por radio, con concurrencia 2 por
defecto): para probar conviene fijar límites bajos, por ejemplo
`limit_provinces: 1, limit_radios: 10`.

## Categorías

`CATEGORY_STEMS` en `tools/common.py` replica los stems que Argento usa para
mapear tags de Radio-Browser (`lib/services/radio_data_service.dart`), de modo
que las categorías de las candidatas son las mismas que entiende la app:
`noticias`, `deportes`, `musica`, `folklore`, `tropical`, `religion`,
`comunidad`, `cultura`.

Además existe la categoría provisional `otros` (`FALLBACK_CATEGORY`). No se
asigna por stems: sólo se usa si, después de fusionar todas las fuentes, la
candidata no tiene ninguna categoría reconocida. Así las radios sin géneros no
se pierden y aparecen en el PR/reporte con `categories: ["otros"]` para que se
puedan recategorizar manualmente. En el JSON se guarda en minúsculas, igual que
el resto de las categorías.

## Workflows

- `.github/workflows/radios-crawl.yml`: corre los lunes 06:17 UTC o a mano
  (`max_candidates`, `sources`, `dry_run`). Ejecuta `discover` con
  `--require-image --require-categories`, aplica las verificadas con
  `apply --only-verified --require-image --require-categories --update-streams`
  y, si hubo cambios reales en `*/data/radios.json` (radios nuevas o streams
  actualizados), abre/actualiza un PR desde la rama `radios/crawl` con el
  catálogo modificado, `candidates/candidates.json` y `candidates/report.md`.
  Si no hay radios nuevas ni actualizaciones (o con `dry_run`), no abre PR: el
  reporte queda en el step summary y como artifact. **No mergea nunca solo**: el
  merge del PR es la aprobación humana. Requiere que el repo permita crear PRs
  con `GITHUB_TOKEN` (Settings → Actions → General → Workflow permissions:
  "Read and write permissions" y "Allow GitHub Actions to create and approve
  pull requests").
- `.github/workflows/radios-health.yml`: corre los martes 06:43 UTC o a mano
  (`province`, `limit`, `fail_on_error`). Ejecuta `check --fix-stream-order`,
  publica el reporte en el step summary, sube `health/` como artifact y, si
  reordenó streams en `*/data/radios.json`, abre/actualiza un PR desde la rama
  `radios/health` para revisión humana (sin merge automático). `health/` sigue
  ignorado por Git: el reporte y el JSON del chequeo quedan como artifact y en
  el resumen del run.

## Limitaciones conocidas

- La verificación mira cabeceras HTTP, content-type, playlists e ICY; no
  decodifica audio ni detecta bloqueos geográficos o streams intermitentes.
- `myradioenvivo` no aporta provincia/ciudad en el listado y el detalle no se
  scrapea; revisar antes de aplicar con `--default-province-dir`.
- Los metadatos de Radio-Browser (nombres, `state`, favicons) pueden ser
  imprecisos; la limpieza de nombres es heurística y el PR se revisa antes de
  mergear.
- Sin `--require-image` las candidatas sin logo quedan con `image: ""` y la
  app muestra su placeholder. Las radios sin géneros reconocidos se guardan con
  `categories: ["otros"]` para recategorizarlas manualmente, por lo que
  `--require-categories` ya no las descarta. El workflow de crawl sigue usando
  `--require-image` para mantener la consistencia de logos del catálogo.
- `check` también revisa ítems `type: "tv"` (sus `stream`/`stream_N` son HLS).
- Cuando se conserva una URL vieja como respaldo caído (`stream_2`, etc.),
  `check` la sigue reportando como stream con error aunque el principal
  funcione; el campo se mantiene para conservar el historial y porque puede
  volver a responder.
- En Windows, `prefer_ipv4()` evita timeouts por resolución IPv6 lenta.

## Atribución

Ver `tools/THIRD_PARTY_NOTICES.md` (licencia MIT de `camammoli/radio` y
detalle de las fuentes de datos).
