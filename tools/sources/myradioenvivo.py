"""Emisoras de myradioenvivo.ar (streams en base64 en data-src)."""

from __future__ import annotations

import base64
import re
import time
from urllib.parse import urljoin

from tools.common import clean_text, slugify
from tools.net import fetch_text

BASE_URL = "https://myradioenvivo.ar"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

_ANCHOR_RE = re.compile(
    r'<a\b([^>]*\bdata-src="([A-Za-z0-9+/=]{20,})"[^>]*)>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)


def _decode_base64(value: str) -> str:
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.b64decode(padded).decode("utf-8", errors="replace").strip()
    except Exception:  # noqa: BLE001
        return ""


def _attr(attrs: str, name: str) -> str:
    match = re.search(
        rf'\b{re.escape(name)}="([^"]*)"', attrs, re.IGNORECASE
    )
    return clean_text(match.group(1)) if match else ""


def _parse_page(html_text: str) -> list[dict]:
    entries: list[dict] = []
    for attrs, encoded, inner in _ANCHOR_RE.findall(html_text):
        stream = _decode_base64(encoded)
        if not stream.startswith(("http://", "https://")):
            continue
        name = _attr(attrs, "data-name")
        if not name:
            name = re.sub(
                r"\s*[-|]\s*Radio En Vivo.*$", "", _attr(attrs, "title"), flags=re.IGNORECASE
            ).strip()
        if not name:
            continue
        href = _attr(attrs, "href")
        image = ""
        logo_match = re.search(
            r'<img\b[^>]*(?:data-lazy-load|src)="([^"]+)"', inner, re.IGNORECASE
        )
        if logo_match:
            candidate = logo_match.group(1).strip()
            if candidate and "1x1.png" not in candidate:
                image = urljoin(BASE_URL, candidate)
        if not image.startswith("https://"):
            image = ""
        entries.append(
            {
                "name": name,
                "stream": stream,
                "image": image,
                "city": "",
                "province": "",
                "raw_province": "",
                "province_dir": "",
                "categories": [],
                "web": "",
                "source": "myradioenvivo",
                "sources": ["myradioenvivo"],
                "source_id": slugify(href or name),
                "clicks": 0,
                "votes": 0,
            }
        )
    return entries


def discover(config: dict) -> list[dict]:
    max_pages = int(config.get("max_pages", 3))
    delay = float(config.get("delay", 0.4))
    timeout = float(config.get("timeout", 20))
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "es-AR,es;q=0.9"}

    entries: list[dict] = []
    seen_streams: set[str] = set()
    for page in range(1, max_pages + 1):
        url = (
            f"{BASE_URL}/radios-en-vivo"
            if page == 1
            else f"{BASE_URL}/radios-en-vivo/{page}"
        )
        try:
            html_text, _ = fetch_text(url, timeout=timeout, headers=headers)
        except Exception as exc:  # noqa: BLE001
            print(f"[myradioenvivo] página {page} falló: {type(exc).__name__}: {exc}")
            break
        page_entries = _parse_page(html_text)
        new_entries = []
        for entry in page_entries:
            key = entry["stream"].strip().lower()
            if key in seen_streams:
                continue
            seen_streams.add(key)
            new_entries.append(entry)
        entries.extend(new_entries)
        if not new_entries:
            break
        if page < max_pages:
            time.sleep(delay)
    return entries
