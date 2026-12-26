"""Emisoras argentinas desde la API pública de Radio-Browser."""

from __future__ import annotations

import json
from urllib.parse import urlencode

from tools.common import (
    clean_text,
    map_categories,
    province_city,
    resolve_province,
)
from tools.net import fetch

SERVERS_URL = "https://all.api.radio-browser.info/json/servers"
FALLBACK_SERVERS = [
    "https://de1.api.radio-browser.info",
    "https://fi1.api.radio-browser.info",
    "https://nl1.api.radio-browser.info",
    "https://at1.api.radio-browser.info",
]


def _servers(timeout: float = 8) -> list[str]:
    names: list[str] = []
    try:
        _, _, body, _ = fetch(SERVERS_URL, timeout=timeout)
        data = json.loads(body.decode("utf-8", errors="replace"))
        if isinstance(data, list):
            for item in data:
                name = clean_text(item.get("name")) if isinstance(item, dict) else ""
                if name:
                    names.append(f"https://{name}")
    except Exception as exc:  # noqa: BLE001
        print(f"[radio_browser] no se pudo descubrir espejos: {exc}")
    servers = list(dict.fromkeys(names))
    for fallback in FALLBACK_SERVERS:
        if fallback not in servers:
            servers.append(fallback)
    return servers


def _parse(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    name = clean_text(item.get("name"))
    if not name:
        return None
    stream = clean_text(item.get("url_resolved") or item.get("url"))
    if not stream.startswith(("http://", "https://")):
        return None
    image = clean_text(item.get("favicon"))
    if image.startswith("//"):
        image = "https:" + image
    if not image.startswith("https://"):
        image = ""
    web = clean_text(item.get("homepage"))
    if not web.startswith(("http://", "https://")):
        web = ""

    state_raw = clean_text(item.get("state"))
    province_dir, province = resolve_province(state_raw)
    city = province_city(province_dir) if province_dir else state_raw

    clicks = item.get("clickcount") if isinstance(item.get("clickcount"), (int, float)) else 0
    votes = item.get("votes") if isinstance(item.get("votes"), (int, float)) else 0

    return {
        "name": name,
        "stream": stream,
        "image": image,
        "city": city,
        "province": province if province_dir else "",
        "raw_province": state_raw,
        "province_dir": province_dir or "",
        "categories": map_categories(item.get("tags", "")),
        "web": web,
        "source": "radio-browser",
        "sources": ["radio-browser"],
        "source_id": clean_text(item.get("stationuuid")),
        "country_code": clean_text(item.get("countrycode")).upper(),
        "clicks": int(clicks),
        "votes": int(votes),
    }


def discover(config: dict) -> list[dict]:
    countries = config.get("countries") or ["AR"]
    limit = int(config.get("limit", 10000))
    timeout = float(config.get("timeout", 30))
    servers = _servers()

    last_error: Exception | None = None
    for _attempt in range(2):
        for base in servers:
            try:
                entries: list[dict] = []
                for country in countries:
                    params = urlencode(
                        {
                            "countrycode": country,
                            "hidebroken": "true",
                            "limit": str(limit),
                            "order": "clickcount",
                            "reverse": "true",
                        }
                    )
                    url = f"{base}/json/stations/search?{params}"
                    _, _, body, _ = fetch(url, timeout=timeout)
                    data = json.loads(body.decode("utf-8", errors="replace"))
                    if not isinstance(data, list):
                        raise ValueError("respuesta inesperada de Radio-Browser")
                    for item in data:
                        parsed = _parse(item)
                        if parsed:
                            entries.append(parsed)
                if entries:
                    return entries
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                print(f"[radio_browser] falló {base}: {type(exc).__name__}: {exc}")
                continue
    if last_error:
        raise last_error
    return []
