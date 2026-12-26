"""Normalización, categorías, provincias y catálogo de Radios-ar."""

from __future__ import annotations

import html
import json
import re
import unicodedata
from functools import lru_cache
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
    # Categoría provisional para radios sin géneros reconocidos; no se asigna
    # automáticamente por stems, sino como fallback al fusionar/aplicar.
    "otros": [],
}

FALLBACK_CATEGORY = "otros"

# El catálogo admite el stream principal más hasta seis alternativos
# (`stream`, `stream_2` … `stream_7`).
MAX_STREAMS = 7

# Las candidatas argentinas sin provincia se guardan en Buenos Aires para no
# perderlas; quedan marcadas con `province_fallback` para revisión manual.
DEFAULT_PROVINCE_DIR = "buenosaires"
ARGENTINA_COUNTRY_CODES = {"ar", "arg", "argentina"}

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

# Buenos Aires (provincia) y CABA comparten el área metropolitana: una radio
# de AMBA no debería quedar duplicada en las dos carpetas.
AMBA_NEIGHBORS: dict[str, tuple[str, ...]] = {
    "buenosaires": ("buenosaires", "caba"),
    "caba": ("caba", "buenosaires"),
}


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


def is_argentina_candidate(candidate: dict) -> bool:
    """Indica si la candidata es argentina.

    Si la fuente informa país, se respeta ese valor. Si no lo informa, se
    asume Argentina porque todas las fuentes del pipeline apuntan a radios
    argentinas (Radio-Browser consulta `countrycode=AR`, y gist, myradioenvivo,
    radoxo y radios_argentinas son directorios argentinos).
    """
    code = clean_text(
        candidate.get("country_code")
        or candidate.get("countrycode")
        or candidate.get("country")
    ).lower()
    if not code:
        return True
    return code in ARGENTINA_COUNTRY_CODES


def assign_default_province(candidate: dict) -> bool:
    """Asigna Buenos Aires a una candidata argentina sin provincia válida."""
    if clean_text(candidate.get("province_dir")) in PROVINCES:
        return False
    if not is_argentina_candidate(candidate):
        return False
    candidate["province_dir"] = DEFAULT_PROVINCE_DIR
    candidate["province"] = PROVINCES[DEFAULT_PROVINCE_DIR][0]
    candidate["province_fallback"] = True
    return True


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


_FREQUENCY_TEXT_RE = re.compile(
    r"(?i)(?<![a-z0-9])(?:"
    r"(?:fm|am|mhz|khz)\s*\d{1,4}(?:[.,]\d{1,2})?"
    r"|\d{1,4}(?:[.,]\d{1,2})?\s*(?:mhz|khz|fm|am)"
    r")(?![a-z0-9]|\.[a-z])"
)
_CALLSIGN_RE = re.compile(
    r"(?i)(?<![a-z0-9])(?:lr[a-z]|lu|lv|lt|lq)\s*\d{1,4}(?![a-z0-9])"
)
_FREQ_BAND_FIRST_RE = re.compile(
    r"(?i)(?<![a-z0-9])(fm|am)\s*(\d{1,4}(?:[.,]\d{1,2})?)(?![a-z0-9]|\.[a-z])"
)
_FREQ_BAND_LAST_RE = re.compile(
    r"(?i)(?<![a-z0-9])(\d{1,4}(?:[.,]\d{1,2})?)\s*(mhz|khz|fm|am)(?![a-z0-9]|\.[a-z])"
)
_FREQ_DECIMAL_RE = re.compile(r"(?<!\d)(\d{1,3}[.,]\d{1,2})(?!\d)")


@lru_cache(maxsize=1)
def _province_terms() -> tuple[str, ...]:
    terms = {"argentina"}
    for slug, (province_name, aliases) in PROVINCES.items():
        terms.add(normalize_text(province_name))
        terms.add(slug)
        terms.update(normalize_text(alias) for alias in aliases)
    return tuple(sorted(terms, key=len, reverse=True))


def _is_frequency_meta(segment: str) -> bool:
    text = normalize_text(segment)
    return bool(_FREQUENCY_TEXT_RE.search(text) or _CALLSIGN_RE.search(text))


def _is_location_meta(segment: str) -> bool:
    text = normalize_text(segment)
    for term in _province_terms():
        if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text):
            return True
    return False


def clean_station_name(value: object) -> str:
    """Limpia metadatos pegados al nombre por las fuentes (país, eslóganes).

    Es una limpieza conservadora: no toca el nombre a menos que haya sufijos
    claramente descriptivos (frecuencia, llamada, país/provincia) o que el
    nombre sea muy largo con un guion separador.
    """
    text = clean_text(value)
    if not text:
        return ""
    text = text.replace("–", "-").replace("—", "-")
    text = re.sub(r"\s*\(argentina\)\s*", " ", text, flags=re.IGNORECASE)
    text = re.sub(
        r"\s*\((?:aac(?:\s+stream)?|mp3|ogg|opus|hls|stream|en vivo)\)\s*$",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\s*,\s*argentina\s*$", "", text, flags=re.IGNORECASE)
    segments = [
        segment.strip()
        for segment in re.split(r"\s+-\s+", text)
        if segment.strip()
    ]
    if len(segments) > 1:
        head = segments[0]
        head_key = name_key(head)
        head_ok = (
            len(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", head)) >= 2
            and head_key not in {"radio", "fm", "am", "la", "el"}
        )
        if head_ok:
            freq_index = next(
                (
                    index
                    for index, segment in enumerate(segments)
                    if index > 0 and _is_frequency_meta(segment)
                ),
                None,
            )
            head_has_frequency = _is_frequency_meta(segments[0]) or bool(
                frequency_tokens(segments[0])
            )
            if freq_index is not None:
                # Conserva identificadores previos a la frecuencia, p. ej.
                # "Radio Universidad - UNLP - AM 1390" -> "Radio Universidad - UNLP".
                text = " - ".join(segments[:freq_index])
            elif (
                len(text) > 35
                or head_has_frequency
                or any(_is_location_meta(segment) for segment in segments[1:])
            ):
                text = head
    text = clean_text(text)
    return re.sub(r"[\s,;:\-]+$", "", text)


def _frequency_token(band: str, raw: str) -> str:
    try:
        value = float(raw.replace(",", "."))
    except ValueError:
        return ""
    band = band.lower()
    if band in ("", "fm", "mhz"):
        return f"{value:g}" if 76.0 <= value <= 108.0 else ""
    if band in ("am", "khz"):
        return f"{value:g}" if 530.0 <= value <= 1710.0 else ""
    return ""


def frequency_tokens(name: object) -> frozenset[str]:
    """Extrae frecuencias explícitas (FM 99.9, AM 750, 91.3) de un nombre."""
    text = normalize_text(name)
    tokens: set[str] = set()

    def add(band: str, raw: str) -> None:
        token = _frequency_token(band, raw)
        if token:
            tokens.add(token)

    for match in _FREQ_BAND_FIRST_RE.finditer(text):
        add(match.group(1), match.group(2))
    for match in _FREQ_BAND_LAST_RE.finditer(text):
        add(match.group(2), match.group(1))
    for match in _FREQ_DECIMAL_RE.finditer(text):
        add("", match.group(1))
    return frozenset(tokens)


def _strip_frequency_for_key(name: str) -> str:
    text = normalize_text(name)

    def repl_band_first(match: re.Match[str]) -> str:
        return " " if _frequency_token(match.group(1), match.group(2)) else match.group(0)

    def repl_band_last(match: re.Match[str]) -> str:
        return " " if _frequency_token(match.group(2), match.group(1)) else match.group(0)

    def repl_decimal(match: re.Match[str]) -> str:
        return " " if _frequency_token("", match.group(1)) else match.group(0)

    text = _FREQ_BAND_FIRST_RE.sub(repl_band_first, text)
    text = _FREQ_BAND_LAST_RE.sub(repl_band_last, text)
    text = _FREQ_DECIMAL_RE.sub(repl_decimal, text)
    text = _CALLSIGN_RE.sub(" ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return re.sub(r"\s+", " ", text)


@lru_cache(maxsize=None)
def _name_traits(name: str) -> tuple[str, frozenset[str], frozenset[str]]:
    raw_key = name_key(name)
    base = _strip_frequency_for_key(name)
    brands: set[str] = set()
    if base:
        brands.add(base)
        simplified = re.sub(r"^(?:(?:radio|fm|am)\s+)+", "", base).strip()
        simplified = re.sub(r"\s+(?:online|en vivo)$", "", simplified).strip()
        if len(simplified) >= 3:
            brands.add(simplified)
    return raw_key, frozenset(brands), frequency_tokens(name)


_GENERIC_BRAND_KEYS = {
    "radio",
    "fm",
    "am",
    "online",
    "en vivo",
    "radio online",
    "radio fm",
    "radio am",
}


def _brands_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return len(a) >= 3 and a not in _GENERIC_BRAND_KEYS
    # Typo de una sola letra en una marca de una sola palabra (p. ej.
    # "Disney" vs "Disnep"): misma longitud y una única sustitución.
    if (
        len(a) == len(b) >= 5
        and " " not in a
        and a not in _GENERIC_BRAND_KEYS
        and b not in _GENERIC_BRAND_KEYS
    ):
        return sum(left != right for left, right in zip(a, b)) <= 1
    return False


def _names_duplicate(candidate_name: str, existing_name: str) -> bool:
    cand_raw, cand_brands, cand_freqs = _name_traits(candidate_name)
    existing_raw, existing_brands, existing_freqs = _name_traits(existing_name)
    if not cand_raw or not existing_raw:
        return False
    # Dos frecuencias explícitas distintas son emisoras distintas (p. ej.
    # las distintas repetidoras de Radio UNER en Entre Ríos).
    if cand_freqs and existing_freqs and cand_freqs.isdisjoint(existing_freqs):
        return False
    if names_match(cand_raw, existing_raw):
        return True
    for brand in cand_brands:
        for existing_brand in existing_brands:
            if _brands_match(brand, existing_brand):
                return True
    return False


def data_files(root: Path | None = None) -> list[Path]:
    base = root or REPO_ROOT
    return sorted(base.glob("*/data/radios.json"))


def load_catalog(root: Path | None = None, include_refs: bool = False) -> list[dict]:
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
                    entry = {
                        "province_dir": province_dir,
                        "zone": zone.get("zone", ""),
                        "item": item,
                    }
                    if include_refs:
                        # Referencias para modificar el catálogo en memoria
                        # (usado por check --fix-stream-order).
                        entry["zone_obj"] = zone
                        entry["zones_obj"] = zones
                        entry["path"] = path
                    entries.append(entry)
    return entries


def build_catalog_index(entries: list[dict]) -> dict:
    streams: set[str] = set()
    streams_by_dir: dict[str, set[str]] = {}
    names_by_dir: dict[str, list[str]] = {}
    names_global: list[str] = []
    ids: set[str] = set()
    for entry in entries:
        item = entry["item"]
        province_dir = entry.get("province_dir") or ""
        if item.get("id"):
            ids.add(str(item["id"]))
        for key, value in item.items():
            if key.startswith("stream") and value:
                sk = stream_key(value)
                if sk:
                    streams.add(sk)
                    if province_dir:
                        streams_by_dir.setdefault(province_dir, set()).add(sk)
        name = clean_text(item.get("name", ""))
        if name:
            names_by_dir.setdefault(province_dir, []).append(name)
            names_global.append(name)
    return {
        "streams": streams,
        "streams_by_dir": streams_by_dir,
        "names_by_dir": names_by_dir,
        "names_global": names_global,
        "ids": ids,
    }


def stream_field_index(key: object) -> int | None:
    """Devuelve la posición de un campo de stream (`stream` = 0, `stream_2` = 1)."""
    if not isinstance(key, str):
        return None
    if key == "stream":
        return 0
    if key.startswith("stream_"):
        suffix = key[7:]
        if suffix.isdigit() and int(suffix) >= 2:
            return int(suffix) - 1
    return None


def item_stream_fields(item: dict) -> list[str]:
    fields = [
        (stream_field_index(key), key)
        for key in item
        if stream_field_index(key) is not None
    ]
    fields.sort(key=lambda pair: pair[0])
    return [key for _index, key in fields]


def item_stream_urls(item: dict) -> list[str]:
    return [clean_text(item[field]) for field in item_stream_fields(item)]


def set_item_streams(item: dict, urls: list[str]) -> list[str]:
    """Reescribe los campos `stream*` en orden, sin duplicados y hasta 7.

    Conserva el resto de las claves y la posición del primer campo de stream
    dentro del objeto para que el diff del JSON sea mínimo.
    """
    unique: list[str] = []
    seen: set[str] = set()
    for url in urls:
        text = clean_text(url)
        key = stream_key(text)
        if not text or not key or key in seen:
            continue
        seen.add(key)
        unique.append(text)
        if len(unique) >= MAX_STREAMS:
            break

    new_fields: list[tuple[str, str]] = [
        ("stream" if index == 0 else f"stream_{index + 1}", url)
        for index, url in enumerate(unique)
    ]
    rebuilt: dict = {}
    placed = False
    for key, value in item.items():
        if stream_field_index(key) is not None:
            if not placed:
                for field_name, field_value in new_fields:
                    rebuilt[field_name] = field_value
                placed = True
            continue
        rebuilt[key] = value
    if not placed:
        final: dict = {}
        inserted = False
        for key, value in rebuilt.items():
            final[key] = value
            if key == "province":
                for field_name, field_value in new_fields:
                    final[field_name] = field_value
                inserted = True
        if not inserted:
            for field_name, field_value in new_fields:
                final[field_name] = field_value
        rebuilt = final
    item.clear()
    item.update(rebuilt)
    return [field_name for field_name, _value in new_fields]


def matching_catalog_entries(candidate: dict, entries: list[dict]) -> list[dict]:
    """Entradas del catálogo con nombre similar al de la candidata.

    Respeta el alcance provincial/AMBA usado por `name_duplicate_reason`.
    """
    candidate_name = clean_text(candidate.get("name", ""))
    if not candidate_name:
        return []
    province_dir = clean_text(candidate.get("province_dir"))
    scopes = (
        set(AMBA_NEIGHBORS.get(province_dir, (province_dir,)))
        if province_dir
        else None
    )
    matches: list[dict] = []
    for entry in entries:
        entry_dir = entry.get("province_dir") or ""
        if scopes is not None and entry_dir not in scopes:
            continue
        existing_name = clean_text(entry.get("item", {}).get("name", ""))
        if _names_duplicate(candidate_name, existing_name):
            matches.append(entry)
    return matches


def stream_duplicate_reason(candidate: dict, index: dict) -> str | None:
    candidate_dir = clean_text(candidate.get("province_dir"))
    by_dir = index.get("streams_by_dir")
    for key in ("stream", "resolved_url"):
        value = candidate.get(key)
        if not value:
            continue
        sk = stream_key(value)
        if not sk:
            continue
        if by_dir is None:
            if sk in index.get("streams", set()):
                return "stream ya existe en el catálogo"
            continue
        if not candidate_dir:
            # Sin provincia no se puede acotar el alcance: se compara global.
            if sk in index.get("streams", set()):
                return "stream ya existe en el catálogo"
            continue
        for scope_dir in AMBA_NEIGHBORS.get(candidate_dir, (candidate_dir,)):
            if sk in by_dir.get(scope_dir, set()):
                if scope_dir != candidate_dir:
                    return (
                        f"stream ya existe en el catálogo de {scope_dir} (AMBA)"
                    )
                return f"stream ya existe en el catálogo de {scope_dir}"
    return None


def name_duplicate_reason(candidate: dict, index: dict) -> str | None:
    candidate_name = clean_text(candidate.get("name", ""))
    if not candidate_name:
        return None
    province_dir = candidate.get("province_dir") or ""
    if province_dir:
        for scope_dir in AMBA_NEIGHBORS.get(province_dir, (province_dir,)):
            for existing in index["names_by_dir"].get(scope_dir, []):
                if _names_duplicate(candidate_name, existing):
                    if scope_dir != province_dir:
                        return f"nombre similar a «{existing}» en {scope_dir} (AMBA)"
                    return f"nombre similar a «{existing}» en {province_dir}"
    else:
        for existing in index["names_global"]:
            if _names_duplicate(candidate_name, existing):
                return f"nombre similar a «{existing}» en el catálogo"
    return None


def duplicate_reason(candidate: dict, index: dict) -> str | None:
    return stream_duplicate_reason(candidate, index) or name_duplicate_reason(
        candidate, index
    )


def unique_id(province_dir: str, name: str, existing_ids: set[str]) -> str:
    base = f"{slugify(province_dir)}-{slugify(name)}"
    candidate = base
    counter = 2
    while candidate in existing_ids:
        candidate = f"{base}-{counter}"
        counter += 1
    existing_ids.add(candidate)
    return candidate
