"""Normalización, categorías, provincias y catálogo de Radios-ar."""

from __future__ import annotations

import html
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

REPO_ROOT = Path(__file__).resolve().parent.parent

# Mismos stems que usa Argento (lib/services/radio_data_service.dart) para que
# las categorías de las candidatas coincidan con las de la app.
CATEGORY_STEMS: dict[str, list[str]] = {
    "noticias": ["notici", "news", "informat", "actualidad", "politic"],
    "deportes": ["deport", "sport", "futbol"],
    "musica": [
        "music",
        "pop",
        "rock",
        "hit",
        "clasic",
        "classic",
        "oldie",
        "dance",
        "electron",
        "jazz",
        "tango",
        "latino",
        "urbano",
        "balada",
        "retro",
        "indie",
        "metal",
        "punk",
        "ska",
        "reggae",
        "blues",
        "soul",
        "funk",
        "bolero",
    ],
    "folklore": ["folklor", "folclor", "folk", "chamam"],
    "tropical": [
        "tropical",
        "cumbia",
        "cuartet",
        "salsa",
        "merengue",
        "bachata",
        "regueton",
        "reggaeton",
    ],
    "religion": [
        "relig",
        "cristian",
        "catolic",
        "evangel",
        "gospel",
        "iglesia",
        "cristo",
    ],
    "comunidad": [
        "comunidad",
        "comunitari",
        "community",
        "barrio",
        "vecinal",
        "universit",
        "educativ",
        "local",
    ],
    "cultura": ["cultur", "arte", "teatro", "museo", "literat"],
}

# slug de carpeta -> (nombre de provincia para el JSON, aliases normalizados)
PROVINCES: dict[str, tuple[str, list[str]]] = {
    "buenosaires": (
        "Buenos Aires",
        [
            "buenos aires",
            "provincia de buenos aires",
            "pcia de buenos aires",
            "pcia. de buenos aires",
            "bs as",
        ],
    ),
    "caba": (
        "Buenos Aires",
        [
            "caba",
            "capital federal",
            "ciudad autonoma de buenos aires",
            "ciudad de buenos aires",
            "ciudad autonoma",
        ],
    ),
    "catamarca": ("Catamarca", ["catamarca"]),
    "chaco": ("Chaco", ["chaco"]),
    "chubut": ("Chubut", ["chubut"]),
    "cordoba": ("Córdoba", ["cordoba"]),
    "corrientes": ("Corrientes", ["corrientes"]),
    "entrerios": ("Entre Ríos", ["entre rios"]),
    "formosa": ("Formosa", ["formosa"]),
    "jujuy": ("Jujuy", ["jujuy"]),
    "lapampa": ("La Pampa", ["la pampa"]),
    "larioja": ("La Rioja", ["la rioja"]),
    "mendoza": ("Mendoza", ["mendoza"]),
    "misiones": ("Misiones", ["misiones"]),
    "neuquen": ("Neuquén", ["neuquen"]),
    "rionegro": ("Río Negro", ["rio negro"]),
    "salta": ("Salta", ["salta"]),
    "sanjuan": ("San Juan", ["san juan"]),
    "sanluis": ("San Luis", ["san luis"]),
    "santacruz": ("Santa Cruz", ["santa cruz"]),
    "santafe": ("Santa Fe", ["santa fe"]),
    "santiago": ("Santiago del Estero", ["santiago del estero", "santiago"]),
    "tierradelfuego": ("Tierra del Fuego", ["tierra del fuego"]),
    "tucuman": ("Tucumán", ["tucuman"]),
}

CABA_CITY = "CABA"


def clean_text(value: object) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = text.replace("\xad", "").replace("\u200b", "")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalize_text(value: object) -> str:
    text = clean_text(value).lower()
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def slugify(value: object) -> str:
    text = normalize_text(value)
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-") or "radio"


def map_categories(raw: object) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        tokens = [t for t in re.split(r"[,;/|]", raw) if t.strip()]
    else:
        tokens = [str(t) for t in raw]
    result: list[str] = []
    for token in tokens:
        normalized = normalize_text(token)
        words = [w for w in re.split(r"[^a-z0-9]+", normalized) if w]
        if not words:
            continue
        for category, stems in CATEGORY_STEMS.items():
            if category in result:
                continue
            if any(
                word.startswith(stem) for word in words for stem in stems
            ):
                result.append(category)
    return result


def resolve_province(raw: object) -> tuple[str | None, str]:
    """Devuelve (slug_carpeta, nombre_provincia) o (None, texto_original)."""
    original = clean_text(raw)
    if not original:
        return None, ""
    text = normalize_text(original)
    text = re.sub(r"\([^)]*\)", "", text).strip()
    text = re.sub(r",?\s*argentina$", "", text).strip()
    text = re.sub(r"^(?:provincia|pcia\.?)\s+(?:de\s+)?", "", text).strip()

    if not text:
        return None, original
    for slug, (province_name, aliases) in PROVINCES.items():
        candidates = {normalize_text(province_name), slug, *aliases}
        if text in candidates:
            return slug, province_name
    return None, original


def province_city(slug: str | None) -> str:
    if slug == "caba":
        return CABA_CITY
    return ""


def stream_key(url: object) -> str:
    if not url:
        return ""
    text = clean_text(url)
    if not text:
        return ""
    text = text.rstrip("/;")
    try:
        parts = urlsplit(text)
    except ValueError:
        return text.lower()
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if scheme == "http" and netloc.endswith(":80"):
        netloc = netloc[:-3]
    if scheme == "https" and netloc.endswith(":443"):
        netloc = netloc[:-4]
    return urlunsplit((scheme, netloc, parts.path, parts.query, "")).lower()


def name_key(name: object) -> str:
    normalized = normalize_text(name)
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized).strip()
    return normalized


def names_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 6 and len(b) >= 6:
        return f" {a} " in f" {b} " or f" {b} " in f" {a} "
    return False


def data_files(root: Path = REPO_ROOT) -> list[Path]:
    return sorted(root.glob("*/data/radios.json"))


def load_catalog(root: Path = REPO_ROOT) -> list[dict]:
    entries: list[dict] = []
    for path in data_files(root):
        province_dir = path.parent.parent.name
        try:
            zones = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(zones, list):
            continue
        for zone in zones:
            if not isinstance(zone, dict):
                continue
            for item in zone.get("items") or []:
                if isinstance(item, dict):
                    entries.append(
                        {
                            "province_dir": province_dir,
                            "zone": zone.get("zone", ""),
                            "item": item,
                        }
                    )
    return entries


def build_catalog_index(entries: list[dict]) -> dict:
    streams: set[str] = set()
    names_by_dir: dict[str, list[str]] = {}
    names_global: list[str] = []
    ids: set[str] = set()
    for entry in entries:
        item = entry["item"]
        if item.get("id"):
            ids.add(str(item["id"]))
        for key, value in item.items():
            if key.startswith("stream") and value:
                sk = stream_key(value)
                if sk:
                    streams.add(sk)
        nk = name_key(item.get("name", ""))
        if nk:
            names_by_dir.setdefault(entry["province_dir"], []).append(nk)
            names_global.append(nk)
    return {
        "streams": streams,
        "names_by_dir": names_by_dir,
        "names_global": names_global,
        "ids": ids,
    }


def duplicate_reason(candidate: dict, index: dict) -> str | None:
    for key in ("stream", "resolved_url"):
        value = candidate.get(key)
        if value and stream_key(value) in index["streams"]:
            return "stream ya existe en el catálogo"
    nk = name_key(candidate.get("name", ""))
    if not nk:
        return None
    province_dir = candidate.get("province_dir") or ""
    if province_dir:
        for existing in index["names_by_dir"].get(province_dir, []):
            if names_match(nk, existing):
                return f"nombre similar ya existe en {province_dir}"
    else:
        for existing in index["names_global"]:
            if names_match(nk, existing):
                return "nombre similar ya existe en el catálogo"
    return None


def unique_id(province_dir: str, name: str, existing_ids: set[str]) -> str:
    base = f"{slugify(province_dir)}-{slugify(name)}"
    candidate = base
    counter = 2
    while candidate in existing_ids:
        candidate = f"{base}-{counter}"
        counter += 1
    existing_ids.add(candidate)
    return candidate
