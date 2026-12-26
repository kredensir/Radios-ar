"""Verificación de streams de audio: HTTP, tipo de contenido, playlists e ICY."""

from __future__ import annotations

import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

from tools.net import DEFAULT_UA

HLS_TYPES = (
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "audio/mpegurl",
    "audio/x-mpegurl",
)
AUDIO_TYPE_PREFIXES = ("audio/", "video/")
AUDIO_TYPE_TOKENS = (
    "mpegurl",
    "ogg",
    "octet-stream",
    "mpeg",
    "mp3",
    "aac",
    "aacp",
    "flac",
    "opus",
)
PLAYLIST_PATHS = (".pls", ".m3u")


def _playlist_url(text: str) -> str:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("file"):
            match = re.search(r"=\s*(https?://\S+)", line, re.IGNORECASE)
            if match:
                return match.group(1).strip()
        if line.lower().startswith(("http://", "https://")):
            return line.split()[0]
    return ""


def _parse_bitrate(headers: dict[str, str]) -> int | None:
    for key in ("icy-br", "x-audiocast-bitrate", "ice-bitrate"):
        value = headers.get(key, "").strip()
        if value.isdigit():
            return int(value)
    ice_audio = headers.get("ice-audio-info", "")
    match = re.search(r"bitrate=(\d+)", ice_audio)
    if match:
        return int(match.group(1))
    return None


def _detect_codec(content_type: str, url: str) -> str:
    lowered_type = content_type.lower()
    lowered_url = url.lower().split("?", 1)[0]
    if "mpegurl" in lowered_type or lowered_url.endswith(".m3u8"):
        return "HLS"
    if "aac" in lowered_type or lowered_url.endswith(".aac"):
        return "AAC"
    if "ogg" in lowered_type or lowered_url.endswith((".ogg", ".opus")):
        return "OGG"
    if "mp3" in lowered_type or "mpeg" in lowered_type or lowered_url.endswith(".mp3"):
        return "MP3"
    if "mp4" in lowered_type:
        return "AAC"
    return ""


def probe(url: str, timeout: float = 6) -> dict:
    """Prueba un stream. Lee sólo cabeceras (y cuerpo corto si es playlist/HLS)."""
    result: dict = {
        "ok": False,
        "status": None,
        "error": "",
        "content_type": "",
        "codec": "",
        "bitrate": None,
        "icy": False,
        "icy_name": "",
        "final_url": url,
        "elapsed_ms": None,
        "checked_url": url,
    }
    current = url.strip()
    if not current.startswith(("http://", "https://")):
        result["error"] = "URL inválida"
        return result

    start = time.monotonic()
    for hop in range(3):
        resp = None
        try:
            result["checked_url"] = current
            request = urllib.request.Request(
                current,
                headers={
                    "User-Agent": DEFAULT_UA,
                    "Icy-MetaData": "1",
                    "Accept": "*/*",
                },
            )
            resp = urllib.request.urlopen(request, timeout=timeout)
            status = getattr(resp, "status", 200)
            headers = {k.lower(): v for k, v in resp.headers.items()}
            final_url = resp.geturl()
            content_type = headers.get("content-type", "").split(";", 1)[0]
            content_type = content_type.strip().lower()
            path = urllib.parse.urlsplit(final_url).path.lower()

            result["status"] = status
            result["final_url"] = final_url
            result["content_type"] = content_type

            if status >= 400:
                result["error"] = f"HTTP {status}"
                return _finish(result, start)

            is_playlist_path = path.endswith(PLAYLIST_PATHS)
            looks_like_playlist_type = (
                "scpls" in content_type
                or "x-mpegurl" in content_type
                or "mpegurl" in content_type
            )

            if is_playlist_path or looks_like_playlist_type:
                body = resp.read(65536)
                resp.close()
                resp = None
                text = body.decode("utf-8", errors="replace").lstrip("\ufeff")
                if "#EXTM3U" in text:
                    # HLS: el .m3u8 es el stream válido, no hay que resolverlo.
                    return _finish(
                        _mark_ok(result, headers, content_type, final_url, path), start
                    )
                next_url = _playlist_url(text)
                if next_url and hop < 2:
                    current = urllib.parse.urljoin(final_url, next_url)
                    continue
                if next_url and hop == 2:
                    result["error"] = "demasiados redirects de playlist"
                    return _finish(result, start)
                result["error"] = "playlist sin URL de stream"
                return _finish(result, start)

            if content_type.startswith("text/") or content_type in (
                "application/json",
                "application/javascript",
                "text/javascript",
                "application/xml",
                "text/xml",
            ):
                result["error"] = f"tipo de contenido no-audio: {content_type}"
                return _finish(result, start)

            if content_type and not (
                content_type.startswith(AUDIO_TYPE_PREFIXES)
                or any(token in content_type for token in AUDIO_TYPE_TOKENS)
            ):
                # Algunos servidores devuelven application/vnd... o vacío;
                # si la URL termina en extensión de audio lo toleramos.
                if not path.endswith(
                    (".mp3", ".aac", ".m3u8", ".ogg", ".opus", ".flac", ".mp4")
                ):
                    result["error"] = f"tipo de contenido no-audio: {content_type}"
                    return _finish(result, start)

            return _finish(
                _mark_ok(result, headers, content_type, final_url, path), start
            )
        except urllib.error.HTTPError as exc:
            result["status"] = exc.code
            result["error"] = f"HTTP {exc.code}"
            return _finish(result, start)
        except Exception as exc:  # noqa: BLE001 - clasificamos el error abajo
            name = type(exc).__name__
            message = str(exc)
            lowered = message.lower()
            if "timed out" in lowered or name == "TimeoutError":
                result["error"] = "timeout"
            elif "getaddrinfo" in lowered or "name or service" in lowered:
                result["error"] = "DNS"
            elif "ssl" in lowered or "certificate" in lowered:
                result["error"] = f"TLS: {message[:80]}"
            else:
                result["error"] = f"{name}: {message[:100]}"
            return _finish(result, start)
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
    return _finish(result, start)


def _mark_ok(
    result: dict,
    headers: dict[str, str],
    content_type: str,
    final_url: str,
    path: str,
) -> dict:
    result["ok"] = True
    result["error"] = ""
    result["icy"] = bool(headers.get("icy-metaint"))
    result["icy_name"] = headers.get("icy-name", "").strip()
    result["bitrate"] = _parse_bitrate(headers)
    result["codec"] = _detect_codec(content_type, final_url)
    return result


def _finish(result: dict, start: float) -> dict:
    result["elapsed_ms"] = int((time.monotonic() - start) * 1000)
    return result


def verify_many(
    urls: list[str],
    timeout: float = 6,
    workers: int = 16,
    progress=None,
) -> dict[str, dict]:
    """Verifica URLs en paralelo.

    `progress(done, total, url, result)` es opcional y se invoca al terminar
    cada URL (útil para logs de procesos largos).
    """
    unique = list(dict.fromkeys(u for u in urls if u))
    results: dict[str, dict] = {}
    if not unique:
        return results
    total = len(unique)
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = {executor.submit(probe, url, timeout): url for url in unique}
        for future in as_completed(futures):
            url = futures[future]
            try:
                results[url] = future.result()
            except Exception as exc:  # noqa: BLE001
                results[url] = {
                    "ok": False,
                    "status": None,
                    "error": f"worker: {exc}",
                    "content_type": "",
                    "codec": "",
                    "bitrate": None,
                    "icy": False,
                    "icy_name": "",
                    "final_url": url,
                    "elapsed_ms": None,
                    "checked_url": url,
                }
            done += 1
            if progress is not None:
                try:
                    progress(done, total, url, results[url])
                except Exception:  # noqa: BLE001
                    pass
    return results
