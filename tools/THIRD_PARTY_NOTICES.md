# Avisos de terceros

## camammoli/radio

- Proyecto: <https://github.com/camammoli/radio> (archivado)
- Autor: Carlos Ariel Mammoli
- Licencia: MIT
- Uso en este repositorio: referencia para el catálogo de radios argentinas,
  fuente de datos `gist_tsv`
  (`https://gist.githubusercontent.com/camammoli/21ce6e3ba07486bcd16a28cda967f0d9/raw/radios_argentinas_mammoli.txt`)
  y enfoque general del pipeline de descubrimiento/verificación. Si se adapta
  código de ese proyecto, aplica la siguiente licencia:

```
MIT License

Copyright (c) 2026 Carlos Ariel Mammoli

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Fuentes de datos

- **Radio-Browser** (<https://www.radio-browser.info/>): API pública de
  directorio de emisoras. Los metadatos pertenecen a sus colaboradores.
- **myradioenvivo.ar**: se consultan sólo páginas públicas de listado para
  descubrir URLs de stream. Los logos, nombres y marcas pertenecen a sus
  respectivos titulares.
- **radios-argentinas.org**: fuente opcional, deshabilitada por defecto; se
  accede a páginas públicas mediante Playwright para capturar la URL del
  stream. Los contenidos pertenecen a sus titulares.
- **Gist de `camammoli`**: listado TSV público de radios argentinas con su
  provincia; ver la licencia MIT de `camammoli/radio` arriba.
- **Radoxo** (<https://radoxo.com/argentina>): directorio público de radios;
  se consultan sólo páginas HTML de listado por provincia, con pausa entre
  requests, para descubrir nombres, streams, logos, géneros y ubicación. Los
  datos, logos y marcas pertenecen a Radoxo y a sus respectivos titulares; se
  atenderán pedidos de corrección o eliminación.
- **Streema** (<https://streema.com/radios/country/Argentina>): directorio
  público de radios; se consultan sólo páginas HTML de listado por
  estado/provincia y páginas públicas de estación, de forma secuencial y con
  pausa entre requests, para descubrir nombres, streams, logos, géneros y
  ubicación. Los datos, logos y marcas pertenecen a Streema y a sus
  respectivos titulares; se atenderán pedidos de corrección o eliminación.
- **Zeno.fm** (<https://zeno.fm/radio/countries/Argentina/>): directorio
  público de radios; se consultan sólo el listado HTML por país y las páginas
  públicas de estación, de forma secuencial y con pausa entre requests, para
  descubrir nombres, streams, logos y géneros. Los datos, logos y marcas
  pertenecen a Zeno.fm y a sus respectivos titulares; se atenderán pedidos de
  corrección o eliminación.

Las emisoras, sus streams y sus logos son propiedad de sus respectivos dueños;
este repositorio sólo mantiene un índice de referencia.
