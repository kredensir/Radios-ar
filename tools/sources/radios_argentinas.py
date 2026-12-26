"""Emisoras de radios-argentinas.org (fuente opcional basada en Playwright).

El sitio cifra los streams dentro del HTML (`radio-streams-json`), por lo que
la URL real se captura de las peticiones de red al pulsar el reproductor. Es
una fuente lenta y pesada: viene deshabilitada en `tools/sources.json`.

Dependencias opcionales:
    pip install playwright beautifulsoup4
    playwright install chromium
"""

from __future__ import annotations

import asyncio
import re
from urllib.parse import urljoin, urlsplit

from tools.common import (
    clean_text,
    map_categories,
    resolve_province,
)

BASE_URL = "https://www.radios-argentinas.org"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
STREAM_KEYWORDS = (".m3u8", ".mp3", ".aac", "stream", "icecast", "shoutcast", "chunklist")
IGNORED_STREAM_KEYWORDS = (
    ".js",
    ".css",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".svg",
    ".json",
    "google",
    "facebook",
    "analytics",
    "doubleclick",
)
PLAY_SELECTORS = (
    "#play_pause_button",
    ".play-button",
    "#play-button",
    "button[aria-label*='play' i]",
    "[data-play]",
)


def _require_dependencies() -> None:
    try:
        import bs4  # noqa: F401
        import playwright  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            "radios_argentinas requiere dependencias opcionales: "
            "`pip install playwright beautifulsoup4` y `playwright install chromium`"
        ) from exc


def discover(config: dict) -> list[dict]:
    _require_dependencies()
    return asyncio.run(_scrape(config))


async def _scrape(config: dict) -> list[dict]:
    from bs4 import BeautifulSoup
    from playwright.async_api import async_playwright
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    base_url = BASE_URL.rstrip("/")
    timeout_ms = int(float(config.get("timeout", 40)) * 1000)
    settle_delay = float(config.get("settle_delay", 2.0))
    max_pages = int(config.get("max_pages", 20) or 20)
    headless = bool(config.get("headless", True))
    site_hosts = {"www.radios-argentinas.org", "radios-argentinas.org"}

    def local_path(href: str) -> str:
        """Devuelve el path del sitio aunque el href sea absoluto o relativo."""
        if not href:
            return ""
        absolute = urljoin(base_url + "/", href)
        parts = urlsplit(absolute)
        if (parts.hostname or "").lower() not in site_hosts:
            return ""
        return parts.path or ""

    async def goto(page, url: str, wait_until: str = "networkidle") -> None:
        try:
            await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        except PlaywrightTimeoutError:
            # Algunos portales con publicidad nunca llegan a networkidle.
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)

    async def get_provinces(page) -> list[dict]:
        await goto(page, f"{base_url}/", wait_until="networkidle")
        soup = BeautifulSoup(await page.content(), "html.parser")
        provinces: list[dict] = []
        seen_slugs: set[str] = set()
        for link in soup.find_all("a", href=True):
            href = link.get("href") or ""
            path = local_path(href)
            if not path.startswith("/radio/"):
                continue
            site_name = clean_text(link.get_text())
            slug = path[len("/radio/"):].strip("/")
            if len(site_name) <= 2 or not slug:
                continue
            if "/" in slug or re.search(r"-\d+$", slug) or slug in ("radio", "live", "stations"):
                continue
            if slug in seen_slugs:
                continue
            province_dir = ""
            province_name = ""
            for candidate_text in (site_name, slug.replace("-", " ")):
                province_dir, province_name = resolve_province(candidate_text)
                if province_dir:
                    break
            if not province_dir:
                continue
            seen_slugs.add(slug)
            provinces.append(
                {
                    "name": clean_text(province_name),
                    "site_name": site_name,
                    "slug": slug,
                    "province_dir": province_dir,
                    "url": urljoin(base_url + "/", path),
                }
            )
        print(f"[radios_argentinas] provincias/regiones detectadas: {len(provinces)}")
        return provinces

    async def get_radio_links(page, province_url: str) -> list[str]:
        radio_links: list[str] = []
        seen: set[str] = set()
        for page_num in range(1, max_pages + 1):
            if page_num == 1:
                current_url = province_url
            else:
                separator = "&" if "?" in province_url else "?"
                current_url = f"{province_url}{separator}page={page_num}"
            try:
                await goto(page, current_url, wait_until="networkidle")
                await asyncio.sleep(settle_delay)
                soup = BeautifulSoup(await page.content(), "html.parser")
            except Exception as exc:  # noqa: BLE001
                print(
                    f"[radios_argentinas] falló listado {current_url}: "
                    f"{type(exc).__name__}: {exc}"
                )
                break
            new_links: list[str] = []
            for link in soup.find_all("a", href=True):
                href = link.get("href") or ""
                path = local_path(href)
                if not path.startswith("/radio-"):
                    continue
                if any(
                    token in path
                    for token in ("/radio-filter", "/radio-live", "/radio-estaciones")
                ):
                    continue
                full_url = urljoin(base_url + "/", href)
                if full_url not in seen:
                    seen.add(full_url)
                    new_links.append(full_url)
            if not new_links:
                break
            radio_links.extend(new_links)
        return radio_links

    async def extract_radio(context, radio_url: str, province: dict) -> dict | None:
        page = await context.new_page()
        stream_url = ""

        def handle_request(request) -> None:
            nonlocal stream_url
            if stream_url:
                return
            url = request.url
            lowered = url.lower()
            if any(keyword in lowered for keyword in STREAM_KEYWORDS) and not any(
                ignored in lowered for ignored in IGNORED_STREAM_KEYWORDS
            ):
                stream_url = url

        page.on("request", handle_request)
        try:
            await page.goto(radio_url, wait_until="domcontentloaded", timeout=timeout_ms)
            if not stream_url:
                for selector in PLAY_SELECTORS:
                    try:
                        button = await page.query_selector(selector)
                    except Exception:  # noqa: BLE001
                        continue
                    if not button:
                        continue
                    try:
                        await button.click()
                    except Exception:  # noqa: BLE001
                        continue
                    for _ in range(20):
                        if stream_url:
                            break
                        await asyncio.sleep(0.25)
                    if stream_url:
                        break
            if not stream_url:
                print(f"[radios_argentinas] sin stream capturado: {radio_url}")
                return None

            soup = BeautifulSoup(await page.content(), "html.parser")
            name_tag = soup.select_one("h1")
            name = clean_text(name_tag.get_text()) if name_tag else ""
            name = re.sub(r"\s+en vivo\s*$", "", name, flags=re.IGNORECASE).strip()
            if not name:
                return None

            image = ""
            image_tag = soup.select_one("img#player_image")
            if image_tag:
                image = clean_text(image_tag.get("src"))
            if not image or "ar.png" in image:
                for candidate_img in soup.select("img"):
                    src = clean_text(candidate_img.get("src"))
                    alt = clean_text(candidate_img.get("alt")).lower()
                    if "mytuner" in src and "150px" in src and "ar.png" not in src:
                        if any(
                            word in alt
                            for word in name.lower().split()
                            if len(word) > 2
                        ):
                            image = src
                            break
            if image.startswith("//"):
                image = "https:" + image
            if not image.startswith("https://"):
                image = ""

            web = ""
            web_tag = soup.select_one("a.website")
            if web_tag is None:
                for anchor in soup.find_all("a"):
                    if "sitio web" in clean_text(anchor.get_text()).lower():
                        web_tag = anchor
                        break
            if web_tag is not None:
                web = clean_text(web_tag.get("href"))
            if not web.startswith(("http://", "https://")):
                web = ""

            city = ""
            breadcrumbs = soup.select("div.breadcrumb a")
            if len(breadcrumbs) >= 3:
                ignored_names = {
                    name.lower(),
                    "inicio",
                    "radios",
                    province["site_name"].lower(),
                    province["name"].lower(),
                }
                for crumb in reversed(breadcrumbs):
                    text = clean_text(crumb.get_text())
                    if text.lower() in ignored_names:
                        continue
                    text = re.sub(r"^radios de\s+", "", text, flags=re.IGNORECASE).strip()
                    if text:
                        city = text
                        break
            if not city or city.lower() == province["site_name"].lower():
                for label in ("Frecuencia", "Dirección:", "Ciudad:", "Ubicación:", "Localidad:"):
                    found = soup.find(string=re.compile(re.escape(label), re.IGNORECASE))
                    if not found or not getattr(found, "parent", None):
                        continue
                    parent_text = clean_text(found.parent.get_text())
                    value = parent_text.split(label)[-1].strip()
                    for separator in (",", "(", "|", ":"):
                        value = value.split(separator)[0].strip()
                    if value:
                        city = value
                        break

            raw_categories: list[str] = []
            for label_pattern in (r"Categorías:", r"Géneros:", r"Estilo:"):
                label = soup.find(string=re.compile(label_pattern, re.IGNORECASE))
                if not label or not getattr(label, "parent", None):
                    continue
                container = label.parent
                for category_link in container.select("a"):
                    for part in re.split(r"[/,]", clean_text(category_link.get_text())):
                        part = part.strip().lower()
                        if (
                            len(part) > 2
                            and part
                            not in (
                                province["site_name"].lower(),
                                province["name"].lower(),
                                "radios",
                                "argentina",
                            )
                        ):
                            raw_categories.append(part)
                if not raw_categories:
                    text_part = clean_text(container.get_text()).split(":")[-1]
                    for part in re.split(r"[/,]", text_part):
                        part = part.strip().lower()
                        if len(part) > 2:
                            raw_categories.append(part)
                if raw_categories:
                    break
            if not raw_categories:
                for category_link in soup.select('a[href*="/radio/"]'):
                    href = category_link.get("href") or ""
                    if re.search(r"-\d+$", href):
                        part = clean_text(category_link.get_text()).lower()
                        if (
                            len(part) > 2
                            and part
                            not in (
                                province["site_name"].lower(),
                                province["name"].lower(),
                                "argentina",
                                "radios",
                            )
                        ):
                            raw_categories.append(part)
            raw_categories = list(dict.fromkeys(raw_categories[:8]))
            categories = map_categories(raw_categories)

            radio_slug = radio_url.rstrip("/").split("/")[-1]
            if radio_slug.startswith("radio-"):
                radio_slug = radio_slug[len("radio-"):]
            return {
                "name": name,
                "stream": stream_url,
                "image": image,
                "city": city,
                "province": province["name"],
                "raw_province": province["site_name"],
                "province_dir": province["province_dir"],
                "categories": categories,
                "web": web,
                "source": "radios-argentinas",
                "sources": ["radios-argentinas"],
                "source_id": f"{province['slug']}-{radio_slug}",
                "clicks": 0,
                "votes": 0,
            }
        except Exception as exc:  # noqa: BLE001
            print(
                f"[radios_argentinas] error en {radio_url}: "
                f"{type(exc).__name__}: {exc}"
            )
            return None
        finally:
            await page.close()

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=headless)
        context = await browser.new_context(
            user_agent=USER_AGENT,
            locale="es-AR",
        )
        try:
            page = await context.new_page()
            try:
                provinces = await get_provinces(page)
            finally:
                await page.close()

            target = clean_text(config.get("province_slug") or config.get("province"))
            if target:
                target_dir, _target_name = resolve_province(target)
                provinces = [
                    province
                    for province in provinces
                    if province["slug"] == target
                    or province["province_dir"] == target
                    or (target_dir and province["province_dir"] == target_dir)
                ]

            limit_provinces = int(config.get("limit_provinces", 0) or 0)
            if limit_provinces > 0:
                provinces = provinces[:limit_provinces]
            limit_radios = int(config.get("limit_radios", 0) or 0)
            concurrency = max(1, int(config.get("concurrency", 2) or 2))
            semaphore = asyncio.Semaphore(concurrency)
            entries: list[dict] = []

            for province in provinces:
                list_page = await context.new_page()
                try:
                    radio_links = await get_radio_links(list_page, province["url"])
                finally:
                    await list_page.close()
                if limit_radios > 0:
                    radio_links = radio_links[:limit_radios]
                print(
                    f"[radios_argentinas] {province['name']}: "
                    f"{len(radio_links)} radios a extraer"
                )

                async def extract(link: str, current_province: dict = province):
                    async with semaphore:
                        return await extract_radio(context, link, current_province)

                results = await asyncio.gather(
                    *(extract(link) for link in radio_links)
                )
                province_entries = [entry for entry in results if entry]
                entries.extend(province_entries)
                print(
                    f"[radios_argentinas] {province['name']}: "
                    f"{len(province_entries)} candidatas con stream"
                )
            return entries
        finally:
            await browser.close()
