"""Directorio TSV de Mammoli/pisculichi (fuente de provincias y URLs)."""

from __future__ import annotations

import html
import re

from tools.common import (
    clean_text,
    province_city,
    resolve_province,
    slugify,
)
from tools.net import fetch_text

DEFAULT_URL = (
    "https://gist.githubusercontent.com/camammoli/"
    "21ce6e3ba07486bcd16a28cda967f0d9/raw/radios_argentinas_mammoli.txt"
)


def discover(config: dict) -> list[dict]:
    url = config.get("url") or DEFAULT_URL
    timeout = float(config.get("timeout", 25))
    text, _ = fetch_text(url, timeout=timeout)
    entries: list[dict] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        stream_raw, name_raw, province_raw = parts[0], parts[1], parts[2]
        stream = html.unescape(stream_raw).replace("\xad", "").strip()
        if (
            not stream.startswith(("http://", "https://"))
            or " " in stream
            or '"' in stream
            or "<" in stream
        ):
            continue
        name = clean_text(name_raw)
        if not name:
            continue
        raw_province = clean_text(province_raw)
        province_dir, province = resolve_province(raw_province)
        entries.append(
            {
                "name": name,
                "stream": stream,
                "image": "",
                "city": province_city(province_dir) if province_dir else "",
                "province": province if province_dir else "",
                "raw_province": raw_province,
                "province_dir": province_dir or "",
                "categories": [],
                "web": "",
                "source": "gist-mammoli",
                "sources": ["gist-mammoli"],
                "source_id": slugify(name),
                "clicks": 0,
                "votes": 0,
            }
        )
    return entries
