"""Emisoras argentinas desde las páginas públicas de Radoxo.

Se recorren sólo los listados HTML por provincia, en forma secuencial y con
una pausa configurable entre requests. No se consultan `/api/` ni endpoints
deshabilitados por `robots.txt`.
"""

from __future__ import annotations

import html
import re
import time

from tools.common import (
    PROVINCES,
    clean_text,
    map_categories,
    province_city,
    stream_key,
)
from tools.net import fetch_text

BASE_URL = "https://radoxo.com/argentina"

# path de Radoxo -> carpeta del catálogo
PROVINCE_PATHS: dict[str, str] = {
    "buenos-aires-province": "buenosaires",
    "autonomous-city-of-buenos-aires": "caba",
    "catamarca": "catamarca",
    "chaco": "chaco",
    "chubut": "chubut",
    "cordoba": "cordoba",
    "corrientes": "corrientes",
    "entre-rios": "entrerios",
    "formosa": "formosa",
    "jujuy": "jujuy",
    "la-pampa": "lapampa",
    "la-rioja": "larioja",
    "mendoza": "mendoza",
    "misiones": "misiones",
    "neuquen": "neuquen",
    "rio-negro": "rionegro",
    "salta": "salta",
    "san-juan": "sanjuan",
    "san-luis": "sanluis",
    "santa-cruz": "santacruz",
    "santa-fe": "santafe",
    "santiago-del-estero": "santiago",
    "tierra-del-fuego-antarctica-and-south-atlantic-islands": "tierradelfuego",
    "tucuman": "tucuman",
}

_BUTTON_RE = re.compile(
    r'<button\b([^>]*\bdata-station-stream="[^"]*"[^>]*)>',
    re.IGNORECASE | re.DOTALL,
)
_ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')
_FREQUENCY_SUFFIX_RE = re.compile(
    r"\s+(?:(?:fm|am)\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:fm|am))\s*$",
    re.IGNORECASE,
)
_PAGE_RE = re.compile(r"[?&](?:amp;)?page=(\d+)", re.IGNORECASE)


def _parse_city(second_line: str, province_dir: str) -> str:
    line = clean_text(second_line)
    city = clean_text(_FREQUENCY_SUFFIX_RE.sub("", line)) if line else ""
    if province_dir == "caba":
        return province_city("caba")
    if not city:
        return province_city(province_dir)
    return city


def _parse_page(html_text: str, province_dir: str) -> list[dict]:
    province_name = PROVINCES[province_dir][0]
    entries: list[dict] = []
    for match in _BUTTON_RE.finditer(html_text):
        attrs = {
            key.lower(): html.unescape(value)
            for key, value in _ATTR_RE.findall(match.group(1))
        }
        name = clean_text(attrs.get("data-station-name"))
        stream = clean_text(attrs.get("data-station-stream"))
        if not name or not stream.startswith(("http://", "https://")):
            continue

        image = clean_text(attrs.get("data-station-image"))
        if image.startswith("//"):
            image = "https:" + image
        if not image.startswith("https://"):
            image = ""

        categories = map_categories(attrs.get("data-station-genres", ""))
        source_id = clean_text(attrs.get("data-station-id")) or stream_key(stream)
        entries.append(
            {
                "name": name,
                "stream": stream,
                "image": image,
                "city": _parse_city(
                    attrs.get("data-station-second-line", ""), province_dir
                ),
                "province": province_name,
                "raw_province": province_name,
                "province_dir": province_dir,
                "categories": categories,
                "web": "",
                "source": "radoxo",
                "sources": ["radoxo"],
                "source_id": source_id,
                "clicks": 0,
                "votes": 0,
            }
        )
    return entries


def _last_page(html_text: str) -> int:
    pages = [int(value) for value in _PAGE_RE.findall(html_text)]
    return max(pages) if pages else 1


def _add_unique(
    entries: list[dict], seen_streams: set[str], page_entries: list[dict]
) -> int:
    added = 0
    for entry in page_entries:
        key = stream_key(entry["stream"])
        if not key or key in seen_streams:
            continue
        seen_streams.add(key)
        entries.append(entry)
        added += 1
    return added


def discover(config: dict) -> list[dict]:
    base_url = clean_text(config.get("base_url") or BASE_URL).rstrip("/")
    max_pages = int(config.get("max_pages") or 0)
    delay = max(0.0, float(config.get("delay", 1.0)))
    timeout = float(config.get("timeout", 25))
    headers = {
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
    }

    wanted = {
        clean_text(value)
        for value in (config.get("provinces") or [])
        if clean_text(value)
    }
    selected = [
        (path, province_dir)
        for path, province_dir in PROVINCE_PATHS.items()
        if not wanted or path in wanted or province_dir in wanted
    ]
    if wanted and not selected:
        print(f"[radoxo] provincias no reconocidas: {', '.join(sorted(wanted))}")
        return []

    entries: list[dict] = []
    seen_streams: set[str] = set()
    errors: list[str] = []
    requests_made = 0

    def get_page(url: str) -> str:
        nonlocal requests_made
        if requests_made:
            time.sleep(delay)
        requests_made += 1
        text, _ = fetch_text(url, timeout=timeout, headers=headers)
        return text

    for path, province_dir in selected:
        province_url = f"{base_url}/{path}"
        try:
            html_text = get_page(province_url)
        except Exception as exc:  # noqa: BLE001
            message = f"{province_dir}: {type(exc).__name__}: {exc}"
            errors.append(message)
            print(f"[radoxo] página 1 falló ({message})")
            continue

        province_count = _add_unique(
            entries, seen_streams, _parse_page(html_text, province_dir)
        )
        last_page = _last_page(html_text)
        pages_to_read = last_page if max_pages <= 0 else min(last_page, max_pages)
        pages_read = 1
        for page in range(2, pages_to_read + 1):
            try:
                page_text = get_page(f"{province_url}?page={page}")
            except Exception as exc:  # noqa: BLE001
                message = f"{province_dir} página {page}: {type(exc).__name__}: {exc}"
                errors.append(message)
                print(f"[radoxo] {message}")
                break
            page_entries = _parse_page(page_text, province_dir)
            pages_read += 1
            if not page_entries:
                break
            province_count += _add_unique(entries, seen_streams, page_entries)
        print(
            f"[radoxo] {province_dir}: {province_count} candidatas "
            f"en {pages_read} páginas"
        )

    print(f"[radoxo] total: {len(entries)} candidatas en {requests_made} requests")
    if errors and not entries:
        raise RuntimeError(errors[0])
    return entries
