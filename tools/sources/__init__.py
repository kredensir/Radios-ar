"""Fuentes de descubrimiento de emisoras."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

SOURCES_MODULE = "tools.sources"

# orden de precedencia al fusionar datos de una misma URL de stream
DEFAULT_SOURCES = [
    "radio_browser",
    "gist_tsv",
    "myradioenvivo",
    "generic_html",
    "radoxo",
    "streema",
    "zeno",
    "radios_argentinas",
]


def load_config(path: Path | str | None = None) -> dict:
    config_path = Path(path) if path else Path(__file__).resolve().parent.parent / "sources.json"
    with open(config_path, encoding="utf-8") as handle:
        return json.load(handle)


def collect_candidates(
    config: dict | None = None,
    only: list[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Ejecuta las fuentes habilitadas.

    Devuelve (candidatas, errores_por_fuente).
    """
    config = config or load_config()
    all_candidates: list[dict] = []
    errors: list[dict] = []
    for name in DEFAULT_SOURCES:
        if only and name not in only:
            continue
        source_config = config.get(name) or {}
        if not source_config.get("enabled", False):
            if only:
                print(f"[source] {name}: deshabilitada en sources.json")
            continue
        try:
            module = importlib.import_module(f"{SOURCES_MODULE}.{name}")
            candidates = module.discover(source_config) or []
            all_candidates.extend(candidates)
            print(f"[source] {name}: {len(candidates)} candidatas")
        except Exception as exc:  # noqa: BLE001 - una fuente caída no frena al resto
            errors.append({"source": name, "error": f"{type(exc).__name__}: {exc}"})
            print(f"[source] {name}: ERROR {type(exc).__name__}: {exc}")
    return all_candidates, errors
