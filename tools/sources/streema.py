"""Emisoras argentinas desde las páginas públicas de Streema.

Se recorren los listados HTML por estado/provincia y, para cada estación
seleccionada, su página pública para obtener el stream (comprimido en el
payload de Nuxt). Todo es secuencial y con pausa configurable; no se usan
endpoints `/api/` ni rutas deshabilitadas por `robots.txt`.
"""

from __future__ import annotations

import base64
import json
import math
import re
import time
import zlib
from urllib.parse import urlsplit

from tools.common import (
    PROVINCES,
    build_catalog_index,
    clean_text,
    load_catalog,
    map_categories,
    name_duplicate_reason,
    name_key,
    normalize_text,
    province_city,
    resolve_province,
    slugify,
)
from tools.net import fetch_text

BASE_URL = "https://streema.com/radios/country/Argentina"

# slug de estado de Streema -> carpeta del catálogo. Los estados que no son
# provincias (Rosario, La Matanza) se asignan a su provincia; los desconocidos
# quedan sin provincia para que el pipeline aplique el fallback Buenos Aires.
STATE_PROVINCES: dict[str, str] = {
    "buenos_aires": "buenosaires",
    "caba": "caba",
    "capital_federal": "caba",
    "catamarca": "catamarca",
    "chaco": "chaco",
    "chubut": "chubut",
    "cordoba": "cordoba",
    "corrientes": "corrientes",
    "entre_rios": "entrerios",
    "formosa": "formosa",
    "gran_rosario": "santafe",
    "jujuy": "jujuy",
    "la_matanza_buenos_aires": "buenosaires",
    "la_matanza_buenos_aires_2": "buenosaires",
    "la_pampa": "lapampa",
    "la_rioja": "larioja",
    "mendoza": "mendoza",
    "misiones": "misiones",
    "neuquen": "neuquen",
    "oviedo": "",
    "rio_negro": "rionegro",
    "rio_de_negro": "rionegro",
    "salta": "salta",
    "san_juan": "sanjuan",
    "san_luis": "sanluis",
    "santa_cruz": "santacruz",
    "santa_fe": "santafe",
    "santiago_del_estero": "santiago",
    "tierra_del_fuego": "tierradelfuego",
    "tucuman": "tucuman",
}

_NUXT_DATA_RE = re.compile(
    r'<script type="application/json" data-nuxt-data="nuxt-app"[^>]*'
    r'id="__NUXT_DATA__">(.*?)</script>',
    re.DOTALL,
)
_STATE_LINK_RE = re.compile(
    r'href="(?:https://streema\.com)?/radios/country/[^/"]+/state/([^"?#]+)"',
    re.IGNORECASE,
)
_JSONLD_RE = re.compile(
    r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL
)
_SOCIAL_RE = re.compile(
    r"(?:facebook|twitter|x\.com|instagram|youtube|tiktok|linkedin)\.",
    re.IGNORECASE,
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
    if depth > 30:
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


def _parse_listing(html_text: str) -> tuple[list[dict], int]:
    data = _nuxt_payload(html_text)
    if not data:
        return [], 1
    for item in data:
        if not isinstance(item, dict):
            continue
        if not {"radios", "found", "perPage"}.issubset(item):
            continue
        found = _resolve(data, item.get("found"))
        per_page = _resolve(data, item.get("perPage"))
        radios_ref = item.get("radios")
        radios_raw = (
            data[radios_ref]
            if isinstance(radios_ref, int) and 0 <= radios_ref < len(data)
            else radios_ref
        )
        if not isinstance(radios_raw, list):
            continue
        stations: list[dict] = []
        for ref in radios_raw:
            raw = data[ref] if isinstance(ref, int) and 0 <= ref < len(data) else ref
            if not isinstance(raw, dict):
                continue
            station = _resolve(data, raw)
            if isinstance(station, dict):
                stations.append(station)
        total_pages = 1
        if (
            isinstance(found, (int, float))
            and isinstance(per_page, (int, float))
            and per_page > 0
        ):
            total_pages = max(1, math.ceil(found / per_page))
        return stations, total_pages
    return [], 1


def _decode_stream(encoded: object) -> str:
    text = clean_text(encoded)
    if not text:
        return ""
    if text.startswith(("http://", "https://")):
        return text
    padded = text + "=" * (-len(text) % 4)
    raw: bytes | None = None
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            raw = decoder(padded)
            break
        except Exception:  # noqa: BLE001
            continue
    if raw is None:
        return ""
    try:
        raw = zlib.decompress(raw)
    except zlib.error:
        pass
    url = raw.decode("utf-8", errors="replace").strip()
    if url.startswith(("http://", "https://")):
        return url
    return ""


def _website_from_jsonld(html_text: str) -> str:
    for match in _JSONLD_RE.finditer(html_text):
        try:
            data = json.loads(match.group(1))
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("@type") != "RadioStation":
            continue
        same_as = data.get("sameAs")
        if isinstance(same_as, str):
            same_as = [same_as]
        if not isinstance(same_as, list):
            continue
        for url in same_as:
            url = clean_text(url)
            if url.startswith(("http://", "https://")) and not _SOCIAL_RE.search(url):
                return url
    return ""


def _state_province(slug: str) -> str:
    key = clean_text(slug).lower()
    if key in STATE_PROVINCES:
        return STATE_PROVINCES[key]
    province_dir, _province = resolve_province(key.replace("_", " "))
    return province_dir or ""


def _known_index() -> dict | None:
    try:
        return build_catalog_index(load_catalog())
    except Exception:  # noqa: BLE001
        return None


def _is_known(name: str, province_dir: str, index: dict | None) -> bool:
    if not index or not name_key(name):
        return False
    # Sin provincia se aplicará el fallback Buenos Aires.
    probe = {"name": name, "province_dir": province_dir or "buenosaires"}
    return name_duplicate_reason(probe, index) is not None


def _first_location_segment(value: object) -> str:
    """Primer tramo de una línea de ubicación («Ciudad, Provincia, País»)."""
    location = clean_text(value)
    if not location:
        return ""
    segment = clean_text(location.split(",")[0])
    if normalize_text(segment) in {"", "argentina"}:
        return ""
    return segment


def _station_city(station: dict, listing: dict, province_dir: str) -> str:
    """Devuelve la localidad real de la estación, nunca el estado/provincia.

    En los listados de Streema `locationSub` es la provincia/estado; por eso
    no se usa como ciudad. La página de la estación sí trae `city_name` /
    `city_full` y `location_line` con la localidad concreta.
    """
    if province_dir == "caba":
        return province_city("caba")
    station_city = clean_text(station.get("city_name")) or clean_text(
        station.get("city_full")
    )
    location_city = _first_location_segment(
        station.get("location_line")
    ) or _first_location_segment(listing.get("locationLine"))
    state_key = normalize_text(
        clean_text(station.get("state_name")) or clean_text(listing.get("locationSub"))
    )
    if (
        station_city
        and location_city
        and normalize_text(station_city) == state_key
        and normalize_text(location_city) != state_key
    ):
        # La ciudad informada repite el estado; la línea de ubicación tiene
        # una localidad más específica (p. ej. Palermo en Buenos Aires).
        return location_city
    return station_city or location_city


def _station_from_page(
    html_text: str,
    listing: dict,
    province_dir: str,
    state_name: str,
) -> dict | None:
    data = _nuxt_payload(html_text)
    station: dict | None = None
    for item in data:
        if isinstance(item, dict) and "encoded_stream_url" in item:
            resolved = _resolve(data, item)
            if isinstance(resolved, dict):
                station = resolved
                break
    if not station:
        return None
    stream = _decode_stream(station.get("encoded_stream_url"))
    if not stream:
        return None
    name = clean_text(station.get("name")) or clean_text(listing.get("name"))
    if not name:
        return None

    image = (
        clean_text(station.get("logo_url"))
        or clean_text(station.get("profile_logo_url"))
        or clean_text(station.get("og_image_url"))
        or clean_text(listing.get("imageSrc"))
    )
    if image.startswith("//"):
        image = "https:" + image
    if not image.startswith("https://"):
        image = ""

    genres = station.get("genres")
    if isinstance(genres, list):
        genre_text = ", ".join(
            clean_text(genre) for genre in genres if clean_text(genre)
        )
    else:
        genre_text = clean_text(station.get("genresColumn")) or clean_text(
            listing.get("genresColumn")
        )
    categories = map_categories(genre_text)

    city = _station_city(station, listing, province_dir)

    province_name = PROVINCES.get(province_dir, ("", []))[0] if province_dir else ""
    raw_province = clean_text(station.get("state_name")) or state_name
    web = clean_text(station.get("website"))
    if not web.startswith(("http://", "https://")):
        web = _website_from_jsonld(html_text)
    country_code = clean_text(
        station.get("country_code") or listing.get("countryCode")
    ).upper()
    popularity = station.get("popularity") or listing.get("popularity") or 0
    rating_count = station.get("ratingCount") or listing.get("ratingCount") or 0
    source_id = (
        clean_text(station.get("slug"))
        or clean_text(listing.get("slug"))
        or slugify(name)
    )

    return {
        "name": name,
        "stream": stream,
        "image": image,
        "city": city,
        "province": province_name,
        "raw_province": raw_province,
        "province_dir": province_dir,
        "categories": categories,
        "web": web,
        "source": "streema",
        "sources": ["streema"],
        "source_id": source_id,
        "country_code": country_code,
        "clicks": int(popularity) if isinstance(popularity, (int, float)) else 0,
        "votes": int(rating_count) if isinstance(rating_count, (int, float)) else 0,
    }


def discover(config: dict) -> list[dict]:
    base_url = clean_text(config.get("base_url") or BASE_URL).rstrip("/")
    max_pages = int(config.get("max_pages") or 0)
    max_stations = int(config.get("max_stations") or 0)
    delay = max(0.0, float(config.get("delay", 1.0)))
    timeout = float(config.get("timeout", 25))
    skip_known = bool(config.get("skip_known", True))
    headers = {
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
    }

    wanted_slugs: set[str] = set()
    wanted_dirs: set[str] = set()
    for value in config.get("provinces") or []:
        text = clean_text(value)
        if not text:
            continue
        key = text.lower()
        wanted_slugs.add(key)
        if key in STATE_PROVINCES:
            wanted_dirs.add(STATE_PROVINCES[key])
        province_dir, _province = resolve_province(text)
        if province_dir:
            wanted_dirs.add(province_dir)

    requests_made = 0

    def get_page(url: str) -> str:
        nonlocal requests_made
        if requests_made:
            time.sleep(delay)
        requests_made += 1
        text, _ = fetch_text(url, timeout=timeout, headers=headers)
        return text

    errors: list[str] = []
    try:
        country_html = get_page(base_url)
        state_slugs = list(dict.fromkeys(_STATE_LINK_RE.findall(country_html)))
    except Exception as exc:  # noqa: BLE001
        message = f"listado país: {type(exc).__name__}: {exc}"
        print(f"[streema] {message}")
        # Si el listado país falla (p. ej. 403/405 de su CDN), no se insiste
        # con cada estado/provincia.
        raise RuntimeError(message) from exc
    if not state_slugs:
        message = "listado país: no se encontraron estados/provincias"
        print(f"[streema] {message}")
        raise RuntimeError(message)

    selected_states: list[tuple[str, str]] = []
    for slug in state_slugs:
        province_dir = _state_province(slug)
        if (
            not wanted_slugs
            or slug.lower() in wanted_slugs
            or province_dir in wanted_dirs
        ):
            selected_states.append((slug, province_dir))
    if wanted_slugs and not selected_states:
        print(
            "[streema] provincias no reconocidas: "
            + ", ".join(sorted(wanted_slugs))
        )
        return []

    all_stations: dict[str, dict] = {}
    for slug, province_dir in selected_states:
        state_url = f"{base_url}/state/{slug}"
        try:
            html_text = get_page(state_url)
        except Exception as exc:  # noqa: BLE001
            message = f"{province_dir or slug}: {type(exc).__name__}: {exc}"
            errors.append(message)
            print(f"[streema] {message}")
            continue
        stations, total_pages = _parse_listing(html_text)
        pages_to_read = total_pages if max_pages <= 0 else min(total_pages, max_pages)
        pages_read = 1
        for page in range(2, pages_to_read + 1):
            try:
                page_text = get_page(f"{state_url}?page={page}")
            except Exception as exc:  # noqa: BLE001
                message = (
                    f"{province_dir or slug} página {page}: "
                    f"{type(exc).__name__}: {exc}"
                )
                errors.append(message)
                print(f"[streema] {message}")
                break
            page_stations, _ = _parse_listing(page_text)
            pages_read += 1
            if not page_stations:
                break
            stations.extend(page_stations)

        state_count = 0
        for station in stations:
            station_slug = clean_text(station.get("slug"))
            if not station_slug:
                continue
            country_code = clean_text(station.get("countryCode")).upper()
            if country_code and country_code != "AR":
                continue
            entry = {
                "station": station,
                "province_dir": province_dir,
                "state_name": slug.replace("_", " "),
            }
            existing = all_stations.get(station_slug)
            if existing is None:
                all_stations[station_slug] = entry
                state_count += 1
            elif not existing["province_dir"] and province_dir:
                existing["province_dir"] = province_dir
                existing["state_name"] = entry["state_name"]
        print(
            f"[streema] {province_dir or slug}: {state_count} estaciones "
            f"en {pages_read} páginas"
        )

    known = _known_index() if skip_known else None
    pending: list[dict] = []
    for entry in all_stations.values():
        station = entry["station"]
        name = clean_text(station.get("name"))
        if not name:
            continue
        if skip_known and _is_known(name, entry["province_dir"], known):
            continue
        pending.append(entry)

    def popularity(entry: dict) -> float:
        value = entry["station"].get("popularity")
        return float(value) if isinstance(value, (int, float)) else 0.0

    pending.sort(
        key=lambda entry: (
            -popularity(entry),
            name_key(entry["station"].get("name", "")),
        )
    )
    if max_stations > 0:
        pending = pending[:max_stations]
    print(
        f"[streema] estaciones únicas: {len(all_stations)}; "
        f"a consultar: {len(pending)}"
    )

    parts = urlsplit(base_url)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme else "https://streema.com"
    entries: list[dict] = []
    for index, entry in enumerate(pending, 1):
        station = entry["station"]
        station_slug = clean_text(station.get("slug"))
        station_url = f"{origin}/radios/{station_slug}"
        try:
            station_html = get_page(station_url)
        except Exception as exc:  # noqa: BLE001
            message = f"{station_slug}: {type(exc).__name__}: {exc}"
            errors.append(message)
            print(f"[streema] {message}")
            continue
        candidate = _station_from_page(
            station_html,
            station,
            entry["province_dir"],
            entry["state_name"],
        )
        if candidate:
            entries.append(candidate)
        if index % 25 == 0 or index == len(pending):
            print(
                f"[streema] estaciones consultadas {index}/{len(pending)} "
                f"(candidatas={len(entries)})"
            )

    print(
        f"[streema] total: {len(entries)} candidatas en {requests_made} requests"
    )
    if errors and not entries:
        raise RuntimeError(errors[0])
    return entries
