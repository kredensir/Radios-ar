# Radios-ar

Catálogo de radios argentinas en JSON, organizado por provincia, que consume
la app Flutter **Argento** vía jsDelivr
(`https://cdn.jsdelivr.net/gh/kredensir/Radios-ar/<provincia>/data/radios.json`,
con caché de ~24 h).

## Estructura

- `<provincia>/data/radios.json`: catálogo de la provincia, como lista de zonas
  `{ "zone": "...", "items": [ ... ] }`. Cada ítem tiene `id`, `name`, `image`,
  `city`, `province`, `stream`, `categories` y opcionales como `web`, `links`,
  `type`, `video` o `stream_2`..`stream_7`.
- `tools/`: pipeline en Python para descubrir radios candidatas, verificar
  streams y aplicarlas al catálogo sin editar a mano. Ver
  [`tools/README.md`](tools/README.md).
- `.github/workflows/`: crawl semanal que abre un PR para revisión humana
  (altas y streams alternativos para radios existentes) y health-check semanal
  que promueve streams alternativos activos también mediante PR.

## Uso rápido del pipeline

```bash
python -m tools.run discover --out-dir candidates --max-candidates 200 \
  --require-image --require-categories
# revisar candidates/report.md
python -m tools.run apply candidates/candidates.json --dry-run
python -m tools.run apply candidates/candidates.json --only-verified \
  --require-image --require-categories
```

El núcleo no requiere dependencias externas (Python 3.10+). La fuente opcional
`radios_argentinas` usa Playwright y viene deshabilitada por defecto.

## Atribución

Ver [`tools/THIRD_PARTY_NOTICES.md`](tools/THIRD_PARTY_NOTICES.md)
(licencia MIT de `camammoli/radio` y detalle de fuentes de datos).
