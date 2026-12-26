"""Parser heurístico para páginas HTML configuradas en sources.json.

Para sitios simples se pueden listar URLs en `sites`. Si la página esconde
los streams en JS o base64, se puede aportar `stream_regex` con grupos
llamados `stream` (y opcionalmente `name`).
"""

from __future__ import annotations

import base64
import re
from urllib.parse import urljoin

from tools.common import (
    clean_text,
    map_categories,
    province_city,
    resolve_province,
    stream_key,
)
from tools.net import fetch_text

AUDIO_EXT_RE = re.compile(
    r"\.(?:mp3|aac|m3u8|ogg|opus|flac|pls|m3u)(?:$|[?#])", re.IGNORECASE
)
STREAM_HOST_RE = re.compile(
    r"(?:shout|icecast|stream|listen|audio|broadcast)", re.IGNORECASE
)
ASSET_RE = re.compile(
    r"\.(?:jpg|jpeg|png|gif|svg|webp|ico|css|js|woff2?|ttf|map)(?:$|[?#])",
    re.IGNORECASE,
)
IGNORE_URL_RE = re.compile(
    r"(?:google|facebook|twitter|instagram|youtube|analytics|doubleclick|"
    r"googletagmanager|gstatic|fonts\.googleapis|whatsapp|tiktok)",
    re.IGNORECASE,
)
ATTR_URL_RE = re.compile(
    r"""(?:href|src|data-[a-z-]+)\s*=\s*["'](https?://[^"'<>\s]{8,})["']""",
    re.IGNORECASE,
)
B64_ATTR_RE = re.compile(
    r"""data-src\s*=\s*["']([A-Za-z0-9+/=]{20,})["']""", re.IGNORECASE
)


def _looks_like_stream(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    if ASSET_RE.search(url) or IGNORE_URL_RE.search(url):
        return False
    return bool(AUDIO_EXT_RE.search(url) or STREAM_HOST_RE.search(url))


def _nearby_name(html_text: str, start: int, end: int) -> str:
    context = html_text[max(0, start - 300):min(len(html_text), end + 120)]
    # El recorte puede caer en medio de una etiqueta: descartar fragmentos.
    context = re.sub(r"^[^<>]*>", " ", context)
    context = re.sub(r"<[^<>]*$", " ", context)
    text = re.sub(r"<[^>]+>", " ", context)
    text = re.sub(r"\s+", " ", text).strip()
    text = clean_text(text)
    words = [w for w in text.split() if len(w) > 2 and not w.startswith("http")]
    if not words:
        return ""
    return " ".join(words[-8:])[:80]


def _site_entries(site: dict, html_text: str, page_url: str) -> list[dict]:
    name_default = clean_text(site.get("name", "sitio"))
    raw_province = clean_text(site.get("province", ""))
    province_dir, province = resolve_province(raw_province)
    default_city = clean_text(site.get("city", ""))
    if not default_city and province_dir:
        default_city = province_city(province_dir)
    default_categories = map_categories(site.get("categories", ""))
    country_code = clean_text(site.get("country") or site.get("country_code")).upper()

    entries: list[dict] = []
    seen: set[str] = set()

    def add(stream: str, name: str) -> None:
        stream = clean_text(stream)
        if not stream.startswith(("http://", "https://")):
            return
        key = stream_key(stream)
        if not key or key in seen:
            return
        seen.add(key)
        entries.append(
            {
                "name": name or name_default,
                "stream": stream,
                "image": "",
                "city": default_city,
                "province": province if province_dir else "",
                "raw_province": raw_province,
                "province_dir": province_dir or "",
                "categories": list(default_categories),
                "web": clean_text(site.get("web", "")),
                "source": f"generic:{name_default}",
                "sources": [f"generic:{name_default}"],
                "source_id": key,
                "country_code": country_code,
                "clicks": 0,
                "votes": 0,
            }
        )

    stream_regex = site.get("stream_regex")
    if stream_regex:
        for match in re.finditer(stream_regex, html_text, re.IGNORECASE | re.DOTALL):
            groups = match.groupdict()
            raw_stream = groups.get("stream") or (match.group(1) if match.groups() else "")
            raw_name = groups.get("name") or (match.group(2) if match.lastindex and match.lastindex >= 2 else "")
            add(raw_stream, clean_text(raw_name) or name_default)
        return entries

    for match in ATTR_URL_RE.finditer(html_text):
        candidate = urljoin(page_url, match.group(1))
        if _looks_like_stream(candidate):
            add(candidate, _nearby_name(html_text, match.start(), match.end()))

    for match in B64_ATTR_RE.finditer(html_text):
        encoded = match.group(1)
        padded = encoded + "=" * (-len(encoded) % 4)
        try:
            decoded = base64.b64decode(padded).decode("utf-8", errors="replace").strip()
        except Exception:  # noqa: BLE001
            continue
        if _looks_like_stream(decoded):
            add(decoded, _nearby_name(html_text, match.start(), match.end()))

    return entries


def discover(config: dict) -> list[dict]:
    sites = config.get("sites") or []
    timeout = float(config.get("timeout", 20))
    entries: list[dict] = []
    for site in sites:
        urls = list(site.get("urls") or [])
        if site.get("url") and site["url"] not in urls:
            urls.insert(0, site["url"])
        site_name = clean_text(site.get("name", "sitio"))
        for url in urls:
            try:
                html_text, final_url = fetch_text(url, timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                print(f"[generic_html] {site_name}: {type(exc).__name__}: {exc}")
                continue
            page_entries = _site_entries(site, html_text, final_url)
            entries.extend(page_entries)
            print(f"[generic_html] {site_name}: {len(page_entries)} en {url}")
    return entries
