"""Emisoras argentinas desde las páginas públicas de Zeno.fm.

Se consulta el listado HTML por país (renderizado en servidor por Nuxt) y,
para cada estación, su página pública para obtener el stream. Todo es
secuencial y con pausa configurable; no se usan endpoints `/api/` (bloqueados
por `robots.txt`) ni otras rutas deshabilitadas.
"""

from __future__ import annotations

import json
import re
import time
from urllib.parse import quote, urlsplit

from tools.common import (
    build_catalog_index,
    clean_text,
    load_catalog,
    map_categories,
    name_duplicate_reason,
    normalize_text,
)
from tools.net import fetch_text

BASE_URL = "https://zeno.fm/radio/countries/Argentina/"

_NUXT_DATA_RE = re.compile(
    r'<script type="application/json" data-nuxt-data="nuxt-app"[^>]*'
    r'id="__NUXT_DATA__">(.*?)</script>',
    re.DOTALL,
)


def _nuxt_payload(html_text: str) -> list:
    match = _NUXT_DATA_RE.search(html_text)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _resolve(data: list, value: object, depth: int = 0) -> object:
    """Resuelve referencias del payload de Nuxt (devalue)."""
    if depth > 60:
        return None
    if isinstance(value, int) and 0 <= value < len(data):
        target = data[value]
        if isinstance(target, (dict, list)):
            return _resolve(data, target, depth + 1)
        return target
    if isinstance(value, dict):
        return {key: _resolve(data, item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve(data, item, depth + 1) for item in value]
    return value


def _root_data(html_text: str) -> object:
    data = _nuxt_payload(html_text)
    if not data:
        return None
    return _resolve(data, data[0])


def _find_listing(obj: object) -> tuple[list, object]:
    """Busca el listado SSR de estaciones dentro del payload resuelto."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str) or not key.startswith("stations-"):
                continue
            if isinstance(value, dict) and isinstance(value.get("data"), list):
                return value["data"], value.get("total")
        for value in obj.values():
            stations, total = _find_listing(value)
            if stations:
                return stations, total
    elif isinstance(obj, list):
        for item in obj:
            stations, total = _find_listing(item)
            if stations:
                return stations, total
    return [], None


def _find_station(obj: object) -> dict | None:
    """Busca el objeto de estación (con `streamURL`) en el payload resuelto."""
    if isinstance(obj, dict):
        if clean_text(obj.get("streamURL")) and (
            clean_text(obj.get("title")) or clean_text(obj.get("slug"))
        ):
            return obj
        for value in obj.values():
            station = _find_station(value)
            if station:
                return station
    elif isinstance(obj, list):
        for item in obj:
            station = _find_station(item)
            if station:
                return station
    return None


def _logo_url(value: object) -> str:
    if isinstance(value, dict):
        value = value.get("src")
    image = clean_text(value)
    if image.startswith("//"):
        image = "https:" + image
    if not image.startswith("https://"):
        return ""
    return image


def _is_known(name: str, index: dict | None) -> bool:
    if not index:
        return False
    # Zeno no informa provincia; se compara el nombre contra todo el catálogo
    # para no añadir en el fallback una emisora que ya existe en otra provincia.
    probe = {"name": name, "province_dir": ""}
    return name_duplicate_reason(probe, index) is not None


def _station_from_page(
    html_text: str,
    listing: dict,
    expected_country: str,
) -> tuple[dict | None, str]:
    """Devuelve (candidata, motivo_descarte) desde la página de estación."""
    station = _find_station(_root_data(html_text))
    if not station:
        return None, "sin datos de estación"
    stream = clean_text(station.get("streamURL"))
    if stream.startswith("//"):
        stream = "https:" + stream
    if not stream.startswith(("http://", "https://")):
        return None, "sin stream"
    name = clean_text(station.get("title")) or clean_text(listing.get("title"))
    if not name:
        return None, "sin nombre"
    country = clean_text(station.get("country"))
    if country and normalize_text(country) != normalize_text(expected_country):
        return None, f"país {country}"

    image = _logo_url(station.get("logoImage")) or _logo_url(listing.get("logo"))
    genres = clean_text(station.get("genre"))
    categories = map_categories(genres)
    source_id = (
        clean_text(station.get("slug"))
        or clean_text(listing.get("slug"))
        or clean_text(station.get("id"))
    )

    return {
        "name": name,
        "stream": stream,
        "image": image,
        "city": "",
        "province": "",
        "raw_province": "",
        "province_dir": "",
        "categories": categories,
        "web": "",
        "source": "zeno",
        "sources": ["zeno"],
        "source_id": source_id,
        "country_code": "AR",
        "clicks": 0,
        "votes": 0,
    }, ""


def discover(config: dict) -> list[dict]:
    base_url = clean_text(config.get("base_url") or BASE_URL).rstrip("/") + "/"
    expected_country = clean_text(config.get("country") or "Argentina")
    max_stations = int(config.get("max_stations") or 0)
    delay = max(0.0, float(config.get("delay", 1.0)))
    timeout = float(config.get("timeout", 25))
    skip_known = bool(config.get("skip_known", True))
    headers = {
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
    }

    requests_made = 0

    def get_page(url: str) -> str:
        nonlocal requests_made
        if requests_made:
            time.sleep(delay)
        requests_made += 1
        text, _ = fetch_text(url, timeout=timeout, headers=headers)
        return text

    try:
        listing_html = get_page(base_url)
        listing_data = _root_data(listing_html)
        stations, total = _find_listing(listing_data)
    except Exception as exc:  # noqa: BLE001
        message = f"listado país: {type(exc).__name__}: {exc}"
        print(f"[zeno] {message}")
        raise RuntimeError(message) from exc
    if not stations:
        message = "listado país: no se encontraron estaciones"
        print(f"[zeno] {message}")
        raise RuntimeError(message)

    parts = urlsplit(base_url)
    origin = (
        f"{parts.scheme}://{parts.netloc}"
        if parts.scheme
        else "https://zeno.fm"
    )

    if skip_known:
        try:
            known = build_catalog_index(load_catalog())
        except Exception:  # noqa: BLE001
            known = None
    else:
        known = None

    pending: list[dict] = []
    for summary in stations:
        if not isinstance(summary, dict):
            continue
        slug = clean_text(summary.get("slug"))
        title = clean_text(summary.get("title"))
        if not slug or not title:
            continue
        if skip_known and _is_known(title, known):
            continue
        pending.append(summary)
    if max_stations > 0:
        pending = pending[:max_stations]
    print(
        f"[zeno] estaciones en listado: {len(stations)} "
        f"(total {total if total is not None else '?'}); a consultar: {len(pending)}"
    )

    entries: list[dict] = []
    errors: list[str] = []
    skipped: dict[str, int] = {}
    for index, summary in enumerate(pending, 1):
        slug = clean_text(summary.get("slug"))
        station_url = f"{origin}/radio/{quote(slug, safe='-._~')}/"
        try:
            station_html = get_page(station_url)
        except Exception as exc:  # noqa: BLE001
            message = f"{slug}: {type(exc).__name__}: {exc}"
            errors.append(message)
            print(f"[zeno] {message}")
            continue
        candidate, reason = _station_from_page(
            station_html, summary, expected_country
        )
        if candidate:
            entries.append(candidate)
        elif reason:
            skipped[reason] = skipped.get(reason, 0) + 1
        if index % 10 == 0 or index == len(pending):
            print(
                f"[zeno] estaciones consultadas {index}/{len(pending)} "
                f"(candidatas={len(entries)})"
            )

    if skipped:
        detail = ", ".join(
            f"{reason}: {count}" for reason, count in sorted(skipped.items())
        )
        print(f"[zeno] descartadas: {detail}")
    print(f"[zeno] total: {len(entries)} candidatas en {requests_made} requests")
    if errors and not entries:
        raise RuntimeError(errors[0])
    return entries
