"""Utilidades HTTP con preferencia por IPv4.

En algunas redes Windows la resolución IPv6 de Python tarda decenas de
segundos antes de caer a IPv4. Reordenar los resultados de getaddrinfo para
probar IPv4 primero evita timeouts locales sin descartar IPv6 como fallback.
"""

from __future__ import annotations

import socket
import urllib.error
import urllib.request

DEFAULT_UA = "RadiosArCrawler/1.0 (+https://github.com/kredensir/Radios-ar)"


def prefer_ipv4() -> None:
    original = socket.getaddrinfo
    if getattr(original, "_radios_ar_ipv4", False):
        return

    def patched(host, port, family=0, type=0, proto=0, flags=0):
        infos = original(host, port, family, type, proto, flags)
        if family == 0:
            infos = sorted(
                infos, key=lambda info: 0 if info[0] == socket.AF_INET else 1
            )
        return infos

    patched._radios_ar_ipv4 = True  # type: ignore[attr-defined]
    socket.getaddrinfo = patched  # type: ignore[assignment]


def fetch(
    url: str,
    timeout: float = 15,
    headers: dict[str, str] | None = None,
    max_bytes: int | None = None,
) -> tuple[int, dict[str, str], bytes, str]:
    """GET simple que devuelve (status, headers_lower, body, final_url)."""
    hdrs = {"User-Agent": DEFAULT_UA, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        body = resp.read() if max_bytes is None else resp.read(max_bytes)
        return status, resp_headers, body, resp.geturl()


def decode_body(body: bytes, content_type: str = "") -> str:
    charset = "utf-8"
    if "charset=" in content_type.lower():
        part = content_type.lower().split("charset=", 1)[1]
        charset = part.split(";", 1)[0].strip().strip('"') or "utf-8"
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def fetch_text(
    url: str,
    timeout: float = 15,
    headers: dict[str, str] | None = None,
    max_bytes: int | None = None,
) -> tuple[str, str]:
    """GET de texto. Devuelve (texto, final_url)."""
    status, resp_headers, body, final_url = fetch(
        url, timeout=timeout, headers=headers, max_bytes=max_bytes
    )
    if status >= 400:
        raise urllib.error.HTTPError(url, status, f"HTTP {status}", resp_headers, None)
    return decode_body(body, resp_headers.get("content-type", "")), final_url
