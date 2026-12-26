"""CLI principal de Radios-ar: discover, check y apply.

Ejemplos:
    python -m tools.run discover --out-dir candidates --max-candidates 200
    python -m tools.run check --out-dir health --province caba
    python -m tools.run apply candidates/candidates.json --dry-run
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from tools.common import (
    CATEGORY_STEMS,
    DEFAULT_PROVINCE_DIR,
    FALLBACK_CATEGORY,
    PROVINCES,
    REPO_ROOT,
    assign_default_province,
    build_catalog_index,
    clean_station_name,
    clean_text,
    data_files,
    item_stream_fields,
    item_stream_urls,
    load_catalog,
    matching_catalog_entries,
    name_duplicate_reason,
    name_key,
    normalize_text,
    resolve_province,
    set_item_streams,
    stream_duplicate_reason,
    stream_key,
    unique_id,
)
from tools.net import prefer_ipv4
from tools.sources import DEFAULT_SOURCES, collect_candidates, load_config
from tools.verify import probe, verify_many


# ---------------------------------------------------------------------------
# utilidades generales
# ---------------------------------------------------------------------------


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _md(value: object) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _progress(label: str):
    state = {"ok": 0}

    def callback(done: int, total: int, _url: str, result: dict) -> None:
        if result.get("ok"):
            state["ok"] += 1
        if done == total or done % 25 == 0:
            print(f"[{label}] verificadas {done}/{total} (ok={state['ok']})")

    return callback


def _valid_province_dirs() -> set[str]:
    return {path.parent.parent.name for path in data_files()}


def _resolve_province_filter(value: str) -> str | None:
    """Resuelve un slug de carpeta o nombre de provincia a la carpeta del catálogo."""
    raw = clean_text(value)
    if not raw:
        return None
    valid = _valid_province_dirs()
    compact = re.sub(r"[^a-z0-9]+", "", normalize_text(raw))
    for directory in valid:
        if compact == directory:
            return directory
    slug, _province = resolve_province(raw)
    if slug in valid:
        return slug
    return None


def _source_rank(source: object) -> int:
    name = clean_text(source).lower()
    if name.startswith(("radio-browser", "radio_browser")):
        return 0
    if name.startswith("gist"):
        return 1
    if name.startswith("myradioenvivo"):
        return 2
    if name.startswith("generic"):
        return 3
    if name.startswith("radoxo"):
        return 4
    if name.startswith("streema"):
        return 5
    if name.startswith("radios-argentinas"):
        return 6
    return 7


def _parse_sources(value: str | None) -> list[str] | None:
    if not value:
        return None
    names = [part.strip() for part in value.split(",") if part.strip()]
    if not names:
        return None
    unknown = [name for name in names if name not in DEFAULT_SOURCES]
    if unknown:
        raise ValueError(
            f"fuente desconocida: {', '.join(unknown)} "
            f"(válidas: {', '.join(DEFAULT_SOURCES)})"
        )
    return names


# ---------------------------------------------------------------------------
# discover
# ---------------------------------------------------------------------------


def _merge_candidates(raw_candidates: list[dict]) -> list[dict]:
    """Fusiona candidatas que comparten URL de stream.

    Gana la fuente de mayor prioridad (Radio-Browser > gist > myradioenvivo >
    generic_html > radoxo > streema > radios_argentinas) y se completan los
    huecos con el resto.
    """
    ordered = sorted(
        enumerate(raw_candidates),
        key=lambda pair: (_source_rank(pair[1].get("source")), pair[0]),
    )
    merged: dict[str, dict] = {}
    order: list[str] = []
    for _index, original in ordered:
        if not isinstance(original, dict):
            continue
        stream = clean_text(original.get("stream"))
        if not stream.startswith(("http://", "https://")):
            continue
        key = stream_key(stream)
        name = clean_station_name(original.get("name"))
        if not key or not name:
            continue

        candidate = dict(original)
        candidate["stream"] = stream
        candidate["name"] = name
        candidate["image"] = clean_text(original.get("image"))
        candidate["city"] = clean_text(original.get("city"))
        candidate["province"] = clean_text(original.get("province"))
        candidate["raw_province"] = clean_text(original.get("raw_province"))
        candidate["province_dir"] = clean_text(original.get("province_dir"))
        candidate["web"] = clean_text(original.get("web"))
        categories = list(original.get("categories") or [])
        candidate["categories"] = list(dict.fromkeys(categories))
        raw_sources = original.get("sources") or (
            [original["source"]] if original.get("source") else []
        )
        candidate["sources"] = list(
            dict.fromkeys(clean_text(source) for source in raw_sources if clean_text(source))
        )
        candidate["source"] = clean_text(original.get("source"))
        candidate["source_id"] = clean_text(original.get("source_id"))
        candidate["clicks"] = int(original.get("clicks") or 0)
        candidate["votes"] = int(original.get("votes") or 0)

        existing = merged.get(key)
        if existing is None:
            merged[key] = candidate
            order.append(key)
            continue

        for field in (
            "image",
            "city",
            "province",
            "raw_province",
            "province_dir",
            "web",
            "source_id",
        ):
            if not existing.get(field) and candidate.get(field):
                existing[field] = candidate[field]
        for category in candidate["categories"]:
            if category not in existing["categories"]:
                existing["categories"].append(category)
        for source in candidate["sources"]:
            if source not in existing["sources"]:
                existing["sources"].append(source)
        existing["clicks"] = max(existing["clicks"], candidate["clicks"])
        existing["votes"] = max(existing["votes"], candidate["votes"])
    for candidate in merged.values():
        if not candidate["categories"]:
            candidate["categories"] = [FALLBACK_CATEGORY]
        assign_default_province(candidate)
    return [merged[key] for key in order]


def _candidate_sort_key(candidate: dict) -> tuple:
    return (
        0 if candidate.get("province_dir") else 1,
        0 if clean_text(candidate.get("image")).startswith("https://") else 1,
        0 if candidate.get("categories") else 1,
        0 if clean_text(candidate.get("stream")).startswith("https://") else 1,
        _source_rank(candidate.get("source")),
        -int(candidate.get("clicks") or 0),
        -int(candidate.get("votes") or 0),
        name_key(candidate.get("name", "")),
    )


def _select_candidates(
    merged: list[dict], catalog_entries: list[dict]
) -> tuple[list[dict], list[dict]]:
    base = build_catalog_index(catalog_entries)
    work_index = {
        "streams": set(base["streams"]),
        "streams_by_dir": {
            key: set(value) for key, value in base["streams_by_dir"].items()
        },
        "names_by_dir": {key: list(value) for key, value in base["names_by_dir"].items()},
        "names_global": list(base["names_global"]),
        "ids": set(base["ids"]),
    }
    accepted: list[dict] = []
    duplicates: list[dict] = []
    for candidate in sorted(merged, key=_candidate_sort_key):
        reason = stream_duplicate_reason(candidate, work_index)
        if reason:
            duplicates.append(
                {
                    "name": candidate.get("name", ""),
                    "stream": candidate.get("stream", ""),
                    "province_dir": candidate.get("province_dir", ""),
                    "province": candidate.get("province", ""),
                    "sources": candidate.get("sources", []),
                    "reason": reason,
                }
            )
            continue
        # Mismo nombre pero otro stream: puede ser la misma emisora con otra
        # URL o una radio homónima distinta. No se descarta: se marca para
        # revisión y `apply` la omite salvo --include-name-duplicates.
        name_reason = name_duplicate_reason(candidate, work_index)
        if name_reason:
            candidate["possible_duplicate"] = name_reason
        else:
            candidate.pop("possible_duplicate", None)
        accepted.append(candidate)
        stream_str = stream_key(candidate.get("stream"))
        if stream_str:
            work_index["streams"].add(stream_str)
            candidate_dir = candidate.get("province_dir") or ""
            if candidate_dir:
                work_index["streams_by_dir"].setdefault(candidate_dir, set()).add(
                    stream_str
                )
        candidate_name = clean_text(candidate.get("name", ""))
        if candidate_name:
            province_dir = candidate.get("province_dir") or ""
            if province_dir:
                work_index["names_by_dir"].setdefault(province_dir, []).append(
                    candidate_name
                )
            work_index["names_global"].append(candidate_name)
    return accepted, duplicates


def _attach_verification(candidate: dict, result: dict | None) -> None:
    if result is None:
        result = {
            "ok": False,
            "status": None,
            "error": "sin resultado de verificación",
            "content_type": "",
            "codec": "",
            "bitrate": None,
            "icy": False,
            "icy_name": "",
            "final_url": candidate.get("stream", ""),
            "elapsed_ms": None,
            "checked_url": candidate.get("stream", ""),
        }
    candidate["verification"] = result
    stream = candidate.get("stream", "")
    if result.get("ok"):
        candidate["verified"] = True
        # `checked_url` sólo cambia cuando se resolvió un .pls/.m3u; para
        # redirects HTTP normales (que pueden llevar tokens temporales) se
        # conserva la URL original de la fuente.
        candidate["resolved_url"] = result.get("checked_url") or stream
    else:
        candidate["verified"] = False
        candidate["resolved_url"] = ""


def _discover_report(doc: dict) -> str:
    stats = doc["stats"]
    candidates = doc["candidates"]
    lines: list[str] = [
        "# Candidatas Radios-ar",
        "",
        f"Generado: {doc['generated_at']}",
        "",
        "## Resumen",
        "",
        f"- Candidatas crudas de las fuentes: {stats['raw_candidates']}",
        f"- Fusionadas por URL de stream: {stats['merged_candidates']}",
        f"- Descartadas por duplicado de stream: {stats['duplicates_removed']}",
        f"- Elegibles (tras dedupe de stream): {stats['eligible']}",
        f"- Descartadas sin imagen (`--require-image`): {stats.get('filtered_no_image', 0)}",
        f"- Descartadas sin categorías (`--require-categories`): {stats.get('filtered_no_categories', 0)}",
        f"- Con categoría provisional `{FALLBACK_CATEGORY}` (entre las evaluadas): {stats.get('fallback_categories', 0)}",
        f"- Con provincia asignada por defecto `{DEFAULT_PROVINCE_DIR}` (entre las evaluadas): {stats.get('fallback_province', 0)}",
        f"- Sin provincia excluidas del límite: {stats.get('excluded_without_province', 0)}",
        f"- Fuera del límite (`--max-candidates`): {stats['limited_out']}",
        f"- Evaluadas (verificación de stream): {stats['evaluated']}",
        f"- Verificadas OK: {stats['verified']}",
        f"- Con error de verificación: {stats['failed']}",
        f"- Posibles duplicadas por nombre con stream distinto (entre las evaluadas): {stats.get('possible_duplicates', 0)}",
        f"- Sin provincia reconocida entre las evaluadas: {stats.get('without_province', 0)}",
        "",
    ]
    if stats.get("excluded_without_province"):
        lines.insert(-1, "")
        lines.insert(
            -1,
            "Las candidatas sin provincia no consumen `--max-candidates`; usar "
            "`--include-without-province` para verificarlas.",
        )

    by_source = stats.get("raw_by_source") or {}
    if by_source:
        lines += [
            "### Candidatas crudas por fuente",
            "",
            "| Fuente | Candidatas |",
            "|---|---:|",
        ]
        for source, count in by_source.items():
            lines.append(f"| {_md(source)} | {count} |")
        lines.append("")

    errors = doc.get("source_errors") or []
    if errors:
        lines += [
            "## Errores de fuentes",
            "",
            "| Fuente | Error |",
            "|---|---|",
        ]
        for error in errors:
            lines.append(f"| {_md(error.get('source'))} | {_md(error.get('error'))} |")
        lines.append("")

    verified = [c for c in candidates if (c.get("verification") or {}).get("ok")]
    failed = [c for c in candidates if not (c.get("verification") or {}).get("ok")]

    lines += [f"## Candidatas verificadas ({len(verified)})", ""]
    if verified:
        lines += [
            "| # | Nombre | Provincia | Ciudad | Logo | Fuentes | Categorías | Nota | Stream | Codec | Bitrate |",
            "|---:|---|---|---|---|---|---|---|---|---|---|",
        ]
        for index, candidate in enumerate(verified, 1):
            verification = candidate["verification"]
            bitrate = (
                f"{verification['bitrate']} kbps"
                if verification.get("bitrate")
                else "—"
            )
            stream_text = candidate.get("stream", "")
            resolved = candidate.get("resolved_url") or ""
            if resolved and stream_key(resolved) != stream_key(stream_text):
                stream_text = f"{stream_text} → {resolved}"
            province_text = candidate.get("province_dir") or "—"
            if candidate.get("province"):
                province_text = f"{province_text} ({candidate['province']})"
            fields = [
                str(index),
                _md(candidate.get("name")),
                _md(province_text),
                _md(candidate.get("city") or "—"),
                "sí" if clean_text(candidate.get("image")).startswith("https://") else "—",
                _md(", ".join(candidate.get("sources") or []) or "—"),
                _md(", ".join(candidate.get("categories") or []) or "—"),
                "⚠ posible duplicada" if candidate.get("possible_duplicate") else "—",
                _md(stream_text),
                _md(verification.get("codec") or "—"),
                _md(bitrate),
            ]
            lines.append("| " + " | ".join(fields) + " |")
    else:
        lines.append("Sin candidatas verificadas.")
    lines.append("")

    lines += [f"## Candidatas con error ({len(failed)})", ""]
    if failed:
        lines += [
            "| # | Nombre | Provincia | Fuentes | Stream | Error | HTTP |",
            "|---:|---|---|---|---|---|---|",
        ]
        for index, candidate in enumerate(failed, 1):
            verification = candidate.get("verification") or {}
            fields = [
                str(index),
                _md(candidate.get("name")),
                _md(candidate.get("province_dir") or candidate.get("raw_province") or "—"),
                _md(", ".join(candidate.get("sources") or []) or "—"),
                _md(candidate.get("stream")),
                _md(verification.get("error") or "error desconocido"),
                _md(verification.get("status") if verification.get("status") is not None else "—"),
            ]
            lines.append("| " + " | ".join(fields) + " |")
    else:
        lines.append("Todas las candidatas evaluadas respondieron OK.")
    lines.append("")

    possible = [c for c in candidates if c.get("possible_duplicate")]
    lines += [
        f"## Posibles duplicadas por nombre con stream distinto ({len(possible)})",
        "",
        "No se descartan automáticamente: `apply --update-streams` las fusiona "
        "como stream alternativo de la radio existente (promoviendo primero el "
        "que funcione); sin esa opción `apply` las omite salvo que se pase "
        "`--include-name-duplicates`.",
        "",
    ]
    if possible:
        shown = possible[:100]
        lines += [
            "| Nombre | Provincia | Verificación | Stream | Motivo |",
            "|---|---|---|---|---|",
        ]
        for candidate in shown:
            verification = candidate.get("verification") or {}
            status = "OK" if verification.get("ok") else (
                (verification.get("error") or "error")
            )
            fields = [
                _md(candidate.get("name")),
                _md(candidate.get("province_dir") or candidate.get("raw_province") or "—"),
                _md(status),
                _md(candidate.get("stream") or "—"),
                _md(candidate.get("possible_duplicate") or "—"),
            ]
            lines.append("| " + " | ".join(fields) + " |")
        if len(possible) > len(shown):
            lines += ["", f"… y {len(possible) - len(shown)} más en `candidates.json`."]
    else:
        lines.append("Sin posibles duplicadas por nombre.")
    lines.append("")

    duplicates = doc.get("duplicates") or []
    lines += [f"## Duplicados descartados por stream ({len(duplicates)})", ""]
    if duplicates:
        shown = duplicates[:100]
        lines += [
            "| Nombre | Provincia | Fuentes | Stream | Motivo |",
            "|---|---|---|---|---|",
        ]
        for duplicate in shown:
            fields = [
                _md(duplicate.get("name") or "—"),
                _md(duplicate.get("province_dir") or duplicate.get("province") or "—"),
                _md(", ".join(duplicate.get("sources") or []) or "—"),
                _md(duplicate.get("stream") or "—"),
                _md(duplicate.get("reason") or "—"),
            ]
            lines.append("| " + " | ".join(fields) + " |")
        if len(duplicates) > len(shown):
            lines += ["", f"… y {len(duplicates) - len(shown)} duplicados más en `candidates.json`."]
    else:
        lines.append("Sin duplicados de stream.")
    lines.append("")
    return "\n".join(lines)


def cmd_discover(args: argparse.Namespace) -> int:
    prefer_ipv4()
    try:
        only = _parse_sources(args.sources)
    except ValueError as exc:
        print(f"[discover] {exc}", file=sys.stderr)
        return 2

    config = load_config(args.config) if args.config else load_config()
    raw_candidates, source_errors = collect_candidates(config, only)
    raw_candidates = [c for c in raw_candidates if isinstance(c, dict)]
    print(f"[discover] candidatas crudas: {len(raw_candidates)}")

    merged = _merge_candidates(raw_candidates)
    print(f"[discover] fusionadas por stream: {len(merged)}")

    catalog_entries = load_catalog()
    accepted, duplicates = _select_candidates(merged, catalog_entries)
    print(
        f"[discover] elegibles: {len(accepted)} "
        f"(duplicadas descartadas: {len(duplicates)})"
    )

    filtered_no_image = 0
    filtered_no_categories = 0
    pool: list[dict] = []
    for candidate in accepted:
        if args.require_image and not clean_text(candidate.get("image")).startswith("https://"):
            filtered_no_image += 1
            continue
        if args.require_categories and not candidate.get("categories"):
            filtered_no_categories += 1
            continue
        pool.append(candidate)

    excluded_without_province = 0
    if not args.include_without_province:
        with_province = [c for c in pool if c.get("province_dir")]
        excluded_without_province = len(pool) - len(with_province)
        pool = with_province

    # Las posibles duplicadas van al final: si el límite recorta, primero se
    # verifican las candidatas sin conflicto de nombre.
    pool.sort(
        key=lambda candidate: (
            1 if candidate.get("possible_duplicate") else 0,
            _candidate_sort_key(candidate),
        )
    )

    print(
        f"[discover] verificables: {len(pool)} "
        f"(sin imagen: {filtered_no_image}, sin categorías: {filtered_no_categories}, "
        f"sin provincia excluidas: {excluded_without_province})"
    )

    limited_out = 0
    if args.max_candidates and args.max_candidates > 0 and len(pool) > args.max_candidates:
        regular = [c for c in pool if not c.get("possible_duplicate")]
        updates = [c for c in pool if c.get("possible_duplicate")]
        # Reserva hasta 25% del límite para posibles duplicadas por nombre:
        # suelen ser radios existentes con un stream nuevo que conviene
        # actualizar aunque haya muchas candidatas nuevas.
        update_quota = min(len(updates), max(1, args.max_candidates // 4))
        regular_quota = args.max_candidates - update_quota
        selected = regular[:regular_quota] + updates[:update_quota]
        if len(selected) < args.max_candidates:
            remaining = args.max_candidates - len(selected)
            selected += updates[update_quota : update_quota + remaining]
            remaining = args.max_candidates - len(selected)
            if remaining > 0:
                selected += regular[regular_quota : regular_quota + remaining]
        limited_out = len(pool) - len(selected)
    else:
        selected = pool

    print(f"[discover] verificando {len(selected)} candidatas...")
    results = verify_many(
        [candidate.get("stream", "") for candidate in selected],
        timeout=args.timeout,
        workers=args.workers,
        progress=_progress("discover"),
    )
    for candidate in selected:
        _attach_verification(candidate, results.get(candidate.get("stream", "")))

    verified_count = sum(1 for c in selected if c.get("verified"))
    by_source = Counter(c.get("source", "desconocida") for c in raw_candidates)
    stats = {
        "raw_candidates": len(raw_candidates),
        "merged_candidates": len(merged),
        "duplicates_removed": len(duplicates),
        "eligible": len(accepted),
        "filtered_no_image": filtered_no_image,
        "filtered_no_categories": filtered_no_categories,
        "excluded_without_province": excluded_without_province,
        "limited_out": limited_out,
        "evaluated": len(selected),
        "verified": verified_count,
        "failed": len(selected) - verified_count,
        "possible_duplicates": sum(1 for c in selected if c.get("possible_duplicate")),
        "fallback_categories": sum(
            1
            for c in selected
            if c.get("categories") == [FALLBACK_CATEGORY]
        ),
        "fallback_province": sum(
            1 for c in selected if c.get("province_fallback")
        ),
        "without_province": sum(1 for c in selected if not c.get("province_dir")),
        "raw_by_source": dict(sorted(by_source.items())),
    }
    doc = {
        "generated_at": _iso_now(),
        "filters": {
            "max_candidates": args.max_candidates,
            "sources": only or [],
            "require_image": bool(args.require_image),
            "require_categories": bool(args.require_categories),
            "include_without_province": bool(args.include_without_province),
        },
        "stats": stats,
        "candidates": selected,
        "duplicates": duplicates,
        "source_errors": source_errors,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    candidates_path = out_dir / "candidates.json"
    report_path = out_dir / "report.md"
    _write_json(candidates_path, doc)
    report_path.write_text(_discover_report(doc), encoding="utf-8", newline="\n")

    print(
        f"[discover] OK {verified_count}/{len(selected)}; "
        f"reporte: {report_path}; datos: {candidates_path}"
    )
    return 0


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def _stream_fields(item: dict) -> list[str]:
    return [
        field
        for field in item_stream_fields(item)
        if isinstance(item.get(field), str) and item[field].strip()
    ]


def _health_report(doc: dict) -> str:
    stats = doc["stats"]
    filters = doc.get("filters") or {}
    province_filter = filters.get("province") or "todas"
    lines: list[str] = [
        "# Reporte de salud — Radios-ar",
        "",
        f"Generado: {doc['generated_at']}",
        f"Filtros: provincia={province_filter}, límite={filters.get('limit') or 'sin límite'}, "
        f"offset={filters.get('offset') or 0}",
        "",
        "## Resumen",
        "",
        f"- Radios revisadas: {stats['entries']}",
        f"- Streams únicos revisados: {stats['streams_unique']}",
        f"- Streams OK: {stats['streams_ok']}",
        f"- Streams con error: {stats['streams_failed']}",
        f"- Radios con todos sus streams OK: {stats['entries_ok']}",
        f"- Radios con algún error: {stats['entries_with_failures']}",
        f"- Radios sin stream declarado: {stats['entries_without_streams']}",
        f"- Streams reordenados/promovidos: {stats.get('streams_promoted', 0)}",
        "",
        "## Por provincia",
        "",
        "| Carpeta | Radios | OK | Con error | Streams con error |",
        "|---|---:|---:|---:|---:|",
    ]
    for row in doc.get("by_province") or []:
        lines.append(
            "| "
            + " | ".join(
                [
                    _md(row["province_dir"] or "—"),
                    str(row["entries"]),
                    str(row["entries_ok"]),
                    str(row["entries_with_failures"]),
                    str(row["streams_failed"]),
                ]
            )
            + " |"
        )
    lines += ["", "## Streams con error", ""]
    failures = doc.get("failures") or []
    if failures:
        lines += [
            "| Provincia | Zona | Radio | Campo | URL | Error | HTTP |",
            "|---|---|---|---|---|---|---|",
        ]
        for failure in failures:
            fields = [
                _md(failure.get("province_dir") or "—"),
                _md(failure.get("zone") or "—"),
                _md(failure.get("name") or "—"),
                _md(failure.get("field") or "—"),
                _md(failure.get("url") or "—"),
                _md(failure.get("error") or "error desconocido"),
                _md(failure.get("status") if failure.get("status") is not None else "—"),
            ]
            lines.append("| " + " | ".join(fields) + " |")
    else:
        lines.append("Sin errores detectados.")
    lines += ["", "## Streams reordenados/promovidos", ""]
    promoted = doc.get("promoted") or []
    if promoted:
        lines += [
            "| Provincia | Radio | Stream anterior | Stream ahora principal |",
            "|---|---|---|---|",
        ]
        for change in promoted:
            fields = [
                _md(change.get("province_dir") or "—"),
                _md(change.get("name") or "—"),
                _md(change.get("old_primary") or "—"),
                _md(change.get("new_primary") or "—"),
            ]
            lines.append("| " + " | ".join(fields) + " |")
    else:
        lines.append("Sin reordenamientos.")
    lines.append("")
    return "\n".join(lines)


def cmd_check(args: argparse.Namespace) -> int:
    prefer_ipv4()
    entries = load_catalog(include_refs=True)
    province_dir: str | None = None
    if args.province:
        province_dir = _resolve_province_filter(args.province)
        if province_dir is None:
            print(
                f"[check] provincia desconocida: {args.province}. "
                f"Opciones: {', '.join(sorted(_valid_province_dirs()))}",
                file=sys.stderr,
            )
            return 2
        entries = [entry for entry in entries if entry["province_dir"] == province_dir]

    offset = max(0, args.offset or 0)
    if offset:
        entries = entries[offset:]
    limit = args.limit or 0
    if limit > 0:
        entries = entries[:limit]

    urls: list[str] = []
    for entry in entries:
        item = entry["item"]
        for field in _stream_fields(item):
            urls.append(item[field])
    unique_urls = list(dict.fromkeys(urls))

    print(
        f"[check] revisando {len(entries)} radios y {len(unique_urls)} streams únicos..."
    )
    results = verify_many(
        unique_urls,
        timeout=args.timeout,
        workers=args.workers,
        progress=_progress("check"),
    )

    entry_results: list[dict] = []
    failures: list[dict] = []
    promoted: list[dict] = []
    modified_provinces: dict[str, tuple[Path, list[dict]]] = {}
    by_province: dict[str, dict] = {}
    entries_ok = 0
    entries_with_failures = 0
    entries_without_streams = 0

    for entry in entries:
        item = entry["item"]
        fields = _stream_fields(item)
        if fields and args.fix_stream_order:
            urls = [item[field] for field in fields]
            working = [url for url in urls if (results.get(url) or {}).get("ok")]
            failing = [url for url in urls if not (results.get(url) or {}).get("ok")]
            ordered = working + failing
            if [stream_key(url) for url in ordered] != [stream_key(url) for url in urls]:
                old_streams = list(urls)
                set_item_streams(item, ordered)
                fields = _stream_fields(item)
                promoted.append(
                    {
                        "province_dir": entry["province_dir"],
                        "zone": entry.get("zone", ""),
                        "id": item.get("id", ""),
                        "name": item.get("name", ""),
                        "old_primary": old_streams[0],
                        "new_primary": item.get("stream", ""),
                        "old_streams": old_streams,
                        "new_streams": item_stream_urls(item),
                    }
                )
                path = entry.get("path")
                zones_obj = entry.get("zones_obj")
                if path is not None and zones_obj is not None:
                    modified_provinces[entry["province_dir"]] = (path, zones_obj)
        base = {
            "province_dir": entry["province_dir"],
            "zone": entry.get("zone", ""),
            "id": item.get("id", ""),
            "name": item.get("name", ""),
        }
        row = by_province.setdefault(
            entry["province_dir"],
            {
                "province_dir": entry["province_dir"],
                "entries": 0,
                "entries_ok": 0,
                "entries_with_failures": 0,
                "streams_failed": 0,
            },
        )
        row["entries"] += 1

        if not fields:
            entries_without_streams += 1
            entries_with_failures += 1
            row["entries_with_failures"] += 1
            entry_results.append({**base, "ok": False, "streams": []})
            failures.append(
                {
                    **base,
                    "field": "",
                    "url": "",
                    "status": None,
                    "error": "sin stream declarado",
                }
            )
            continue

        streams_output: list[dict] = []
        entry_ok = True
        for field in fields:
            url = item[field]
            result = results.get(url) or {
                "ok": False,
                "status": None,
                "error": "sin resultado de verificación",
                "content_type": "",
                "codec": "",
                "bitrate": None,
                "icy": False,
                "icy_name": "",
                "final_url": url,
                "elapsed_ms": None,
                "checked_url": url,
            }
            streams_output.append({"field": field, "url": url, **result})
            if not result.get("ok"):
                entry_ok = False
                row["streams_failed"] += 1
                failures.append(
                    {
                        **base,
                        "field": field,
                        "url": url,
                        "status": result.get("status"),
                        "error": result.get("error"),
                        "content_type": result.get("content_type", ""),
                    }
                )

        entry_results.append({**base, "ok": entry_ok, "streams": streams_output})
        if entry_ok:
            entries_ok += 1
            row["entries_ok"] += 1
        else:
            entries_with_failures += 1
            row["entries_with_failures"] += 1

    if args.fix_stream_order and not args.dry_run:
        for _province, (path, zones_obj) in modified_provinces.items():
            _write_catalog_json(path, zones_obj)

    streams_ok = sum(1 for result in results.values() if result.get("ok"))
    stats = {
        "entries": len(entries),
        "streams_unique": len(unique_urls),
        "streams_ok": streams_ok,
        "streams_failed": len(unique_urls) - streams_ok,
        "entries_ok": entries_ok,
        "entries_with_failures": entries_with_failures,
        "entries_without_streams": entries_without_streams,
        "streams_promoted": len(promoted),
    }
    doc = {
        "generated_at": _iso_now(),
        "filters": {
            "province": province_dir or "",
            "limit": limit,
            "offset": offset,
            "fix_stream_order": bool(args.fix_stream_order),
            "dry_run": bool(args.dry_run),
        },
        "stats": stats,
        "by_province": [by_province[key] for key in sorted(by_province)],
        "failures": failures,
        "promoted": promoted,
        "entries": entry_results,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    health_path = out_dir / "health.json"
    report_path = out_dir / "health-report.md"
    _write_json(health_path, doc)
    report_path.write_text(_health_report(doc), encoding="utf-8", newline="\n")

    print(
        f"[check] streams OK {streams_ok}/{len(unique_urls)}; "
        f"radios con error: {entries_with_failures}/{len(entries)}; "
        f"reporte: {report_path}"
    )
    if promoted:
        action = "se promoverían" if args.dry_run else "promovidos"
        print(f"[check] streams {action}: {len(promoted)}")
    if args.fail_on_error and (stats["streams_failed"] or entries_without_streams):
        return 1
    return 0


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------


def _write_catalog_json(path: Path, zones: list[dict]) -> None:
    # El repo guarda LF en git (ver core.autocrlf/.gitattributes); escribimos LF
    # para que el diff sólo muestre las radios nuevas.
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(zones, handle, ensure_ascii=False, indent=4)


def _normalize_candidate_categories(raw: object) -> list[str]:
    categories: list[str] = []
    if not isinstance(raw, list):
        return [FALLBACK_CATEGORY]
    for value in raw:
        category = clean_text(value).lower()
        if category in CATEGORY_STEMS and category not in categories:
            categories.append(category)
    return categories or [FALLBACK_CATEGORY]


def cmd_apply(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    try:
        data = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[apply] no se pudo leer {input_path}: {exc}", file=sys.stderr)
        return 2
    raw_candidates = data if isinstance(data, list) else data.get("candidates")
    if not isinstance(raw_candidates, list):
        print(
            f"[apply] {input_path} no contiene una lista de candidatas",
            file=sys.stderr,
        )
        return 2

    valid_dirs = _valid_province_dirs()
    only_province: str | None = None
    if args.province:
        only_province = _resolve_province_filter(args.province)
        if only_province is None:
            print(
                f"[apply] provincia desconocida: {args.province}. "
                f"Opciones: {', '.join(sorted(valid_dirs))}",
                file=sys.stderr,
            )
            return 2

    default_province_dir: str | None = None
    if args.default_province_dir:
        default_province_dir = _resolve_province_filter(args.default_province_dir)
        if default_province_dir is None:
            print(
                f"[apply] provincia por defecto desconocida: {args.default_province_dir}",
                file=sys.stderr,
            )
            return 2

    only_verified = bool(args.only_verified) or not bool(args.include_unverified)

    catalog_entries = load_catalog(include_refs=True)
    base_index = build_catalog_index(catalog_entries)
    index = {
        "streams": set(base_index["streams"]),
        "streams_by_dir": {
            key: set(value) for key, value in base_index["streams_by_dir"].items()
        },
        "names_by_dir": {
            key: list(value) for key, value in base_index["names_by_dir"].items()
        },
        "names_global": list(base_index["names_global"]),
        "ids": set(base_index["ids"]),
    }
    working_entries = list(catalog_entries)
    province_zones: dict[str, list[dict]] = {}
    province_paths: dict[str, Path] = {}
    for entry in catalog_entries:
        pdir = entry["province_dir"]
        if pdir not in province_zones:
            province_zones[pdir] = entry["zones_obj"]
            province_paths[pdir] = entry["path"]

    def get_zones(province_dir: str) -> list[dict]:
        if province_dir not in province_zones:
            path = REPO_ROOT / province_dir / "data" / "radios.json"
            zones: list[dict] = []
            if path.exists():
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    zones = loaded
            province_zones[province_dir] = zones
            province_paths[province_dir] = path
        return province_zones[province_dir]

    probe_cache: dict[str, bool] = {}

    def stream_works(url: str) -> bool:
        key = stream_key(url)
        if not key:
            return False
        if key not in probe_cache:
            result = probe(url, timeout=getattr(args, "timeout", 6))
            probe_cache[key] = bool(result.get("ok"))
        return probe_cache[key]

    added: list[dict] = []
    updated: list[dict] = []
    skipped: list[dict] = []
    filtered_out = 0

    for original in raw_candidates:
        if not isinstance(original, dict):
            skipped.append({"name": "", "reason": "candidata inválida"})
            continue
        name = clean_station_name(original.get("name"))
        verification = original.get("verification") or {}
        is_verified = bool(verification.get("ok")) or original.get("verified") is True

        province_dir = clean_text(original.get("province_dir"))
        if province_dir not in valid_dirs:
            slug, _province = resolve_province(
                province_dir
                or original.get("raw_province")
                or original.get("province")
                or ""
            )
            province_dir = slug if slug in valid_dirs else ""
        if not province_dir and default_province_dir:
            province_dir = default_province_dir
        elif not province_dir:
            original["province_dir"] = ""
            if assign_default_province(original):
                province_dir = original["province_dir"]

        if only_province and province_dir != only_province:
            if province_dir:
                filtered_out += 1
            else:
                skipped.append(
                    {"name": name, "reason": "sin provincia reconocida"}
                )
            continue
        if not province_dir:
            skipped.append({"name": name, "reason": "sin provincia reconocida"})
            continue
        if not name:
            skipped.append({"name": name, "reason": "sin nombre"})
            continue
        if only_verified and not is_verified:
            skipped.append(
                {
                    "name": name,
                    "reason": "no verificada (usar --include-unverified para incluirla)",
                }
            )
            continue

        stream = clean_text(original.get("stream"))
        resolved = clean_text(original.get("resolved_url")) if is_verified else ""
        if is_verified and not resolved:
            resolved = clean_text(verification.get("checked_url")) or stream
        chosen_stream = (
            resolved if resolved.startswith(("http://", "https://")) else stream
        )
        if not chosen_stream.startswith(("http://", "https://")):
            skipped.append({"name": name, "reason": "stream inválido"})
            continue

        duplicate_probe = {
            "name": name,
            "stream": stream or chosen_stream,
            "resolved_url": chosen_stream,
            "province_dir": province_dir,
        }
        stream_reason = stream_duplicate_reason(duplicate_probe, index)
        if stream_reason:
            skipped.append({"name": name, "reason": f"duplicada: {stream_reason}"})
            continue

        if args.update_streams:
            matches = matching_catalog_entries(
                {"name": name, "province_dir": province_dir}, working_entries
            )
            if len(matches) > 1:
                skipped.append(
                    {
                        "name": name,
                        "reason": (
                            f"posible duplicada ambigua: {len(matches)} radios "
                            "existentes con nombre similar"
                        ),
                    }
                )
                continue
            if matches:
                existing_entry = matches[0]
                existing_item = existing_entry["item"]
                if not is_verified:
                    skipped.append(
                        {
                            "name": name,
                            "reason": (
                                "no verificada (no se actualiza un stream sin verificar)"
                            ),
                        }
                    )
                    continue
                if only_province and existing_entry["province_dir"] != only_province:
                    skipped.append(
                        {
                            "name": name,
                            "reason": "radio existente fuera de la provincia filtrada",
                        }
                    )
                    continue
                old_urls = [url for url in item_stream_urls(existing_item) if url]
                old_keys = {stream_key(url) for url in old_urls if stream_key(url)}
                chosen_key = stream_key(chosen_stream)
                if chosen_key in old_keys:
                    skipped.append(
                        {
                            "name": name,
                            "reason": "stream ya existe en la radio existente",
                        }
                    )
                    continue

                ordered_pairs: list[tuple[str, bool]] = []
                seen_old: set[str] = set()
                for url in old_urls:
                    key = stream_key(url)
                    if not key or key in seen_old:
                        continue
                    seen_old.add(key)
                    ordered_pairs.append((url, stream_works(url)))
                ordered_pairs.append((chosen_stream, True))
                # Los streams que funcionan van primero; los caídos quedan al
                # final como respaldo, conservando la URL anterior.
                ordered_urls = [
                    url
                    for url, _working in sorted(
                        ordered_pairs, key=lambda pair: 0 if pair[1] else 1
                    )
                ]
                set_item_streams(existing_item, ordered_urls)
                new_urls = [url for url in item_stream_urls(existing_item) if url]
                if new_urls == old_urls:
                    skipped.append(
                        {
                            "name": name,
                            "reason": "stream ya presente o sin cambios",
                        }
                    )
                    continue
                probe_cache[chosen_key] = True

                for stream_value in (stream, chosen_stream):
                    sk = stream_key(stream_value)
                    if not sk:
                        continue
                    index["streams"].add(sk)
                    index["streams_by_dir"].setdefault(
                        existing_entry["province_dir"], set()
                    ).add(sk)
                updated.append(
                    {
                        "province_dir": existing_entry["province_dir"],
                        "zone": existing_entry.get("zone", ""),
                        "id": existing_item.get("id", ""),
                        "name": existing_item.get("name", ""),
                        "old_streams": old_urls,
                        "new_streams": new_urls,
                        "stream_added": chosen_stream,
                        "sources": original.get("sources") or [],
                    }
                )
                continue

        image = clean_text(original.get("image"))
        if not image.startswith("https://"):
            image = ""
        if args.require_image and not image:
            skipped.append({"name": name, "reason": "sin imagen"})
            continue
        categories = _normalize_candidate_categories(original.get("categories"))
        if args.require_categories and not categories:
            skipped.append({"name": name, "reason": "sin categorías"})
            continue

        name_reason = name_duplicate_reason(duplicate_probe, index)
        if name_reason and not args.include_name_duplicates:
            skipped.append(
                {
                    "name": name,
                    "reason": (
                        f"posible duplicada: {name_reason} "
                        "(usar --include-name-duplicates para incluirla)"
                    ),
                }
            )
            continue

        zones = get_zones(province_dir)
        if args.zone:
            zone_name = clean_text(args.zone) or "Otras"
        elif len(zones) == 1 and clean_text(zones[0].get("zone")):
            zone_name = clean_text(zones[0].get("zone"))
        else:
            zone_name = "Otras"
        zone_obj = next(
            (
                zone
                for zone in zones
                if isinstance(zone, dict) and clean_text(zone.get("zone")) == zone_name
            ),
            None,
        )
        if zone_obj is None:
            zone_obj = {"zone": zone_name, "items": []}
            zones.append(zone_obj)
        if not isinstance(zone_obj.get("items"), list):
            zone_obj["items"] = []

        province_name = PROVINCES.get(province_dir, (clean_text(original.get("province")), []))[0]
        province_name = province_name or clean_text(original.get("province")) or province_dir
        city = clean_text(original.get("city")) or (
            "CABA" if province_dir == "caba" else province_name
        )
        web = clean_text(original.get("web"))
        if not web.startswith(("http://", "https://")):
            web = ""

        new_id = unique_id(province_dir, name, index["ids"])
        item = {
            "id": new_id,
            "name": name,
            "image": image,
            "city": city,
            "province": province_name,
            "stream": chosen_stream,
            "categories": categories,
        }
        if web:
            item["web"] = web
        zone_obj["items"].append(item)
        working_entries.append(
            {
                "province_dir": province_dir,
                "zone": zone_name,
                "item": item,
                "zone_obj": zone_obj,
                "zones_obj": zones,
            }
        )

        for stream_value in (stream, chosen_stream):
            sk = stream_key(stream_value)
            if not sk:
                continue
            index["streams"].add(sk)
            index["streams_by_dir"].setdefault(province_dir, set()).add(sk)
        if name:
            index["names_by_dir"].setdefault(province_dir, []).append(name)
            index["names_global"].append(name)

        added.append(
            {
                "province_dir": province_dir,
                "zone": zone_name,
                "id": new_id,
                "name": name,
                "stream": chosen_stream,
                "sources": original.get("sources") or [],
            }
        )

    modified_files: list[tuple[Path, int, int]] = []
    if not args.dry_run:
        for province_dir, zones in province_zones.items():
            added_count = sum(
                1 for entry in added if entry["province_dir"] == province_dir
            )
            updated_count = sum(
                1 for entry in updated if entry["province_dir"] == province_dir
            )
            if added_count or updated_count:
                path = province_paths[province_dir]
                _write_catalog_json(path, zones)
                modified_files.append((path, added_count, updated_count))

    mode = "SIMULACIÓN (sin escribir)" if args.dry_run else "APLICADO"
    print(
        f"[apply] {mode}: agregadas={len(added)} actualizadas={len(updated)} "
        f"omitidas={len(skipped)} fuera_de_filtro={filtered_out}"
    )
    if modified_files:
        for path, added_count, updated_count in modified_files:
            try:
                shown = path.relative_to(REPO_ROOT)
            except ValueError:
                shown = path
            print(
                f"[apply] {shown}: +{added_count} ~{updated_count}"
            )
    if args.dry_run and added:
        print("[apply] se agregarían:")
        for entry in added:
            print(
                f"  + [{entry['province_dir']}/{entry['zone']}] "
                f"{entry['name']} -> {entry['stream']}"
            )
    elif added:
        for entry in added:
            print(
                f"  + [{entry['province_dir']}/{entry['zone']}] "
                f"{entry['name']} ({entry['id']})"
            )
    if updated:
        title = (
            "[apply] se actualizarían streams:"
            if args.dry_run
            else "[apply] streams actualizados:"
        )
        print(title)
        for entry in updated:
            print(
                f"  ~ [{entry['province_dir']}/{entry['zone']}] "
                f"{entry['name']} ({entry['id']}): "
                f"{' | '.join(entry['old_streams']) or '—'} -> "
                f"{' | '.join(entry['new_streams'])}"
            )
    if skipped:
        reasons = Counter(entry["reason"] for entry in skipped)
        for reason, count in reasons.most_common():
            print(f"[apply] omitidas ({count}): {reason}")
    return 0


# ---------------------------------------------------------------------------
# argparse
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.run",
        description="Descubrimiento, verificación y aplicación de radios para Radios-ar.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    discover = subparsers.add_parser(
        "discover",
        help="Ejecuta las fuentes, deduplica contra el catálogo y verifica candidatas.",
    )
    discover.add_argument(
        "--out-dir",
        default="candidates",
        help="Carpeta de salida para candidates.json y report.md (default: candidates).",
    )
    discover.add_argument(
        "--max-candidates",
        type=int,
        default=200,
        help="Máximo de candidatas a verificar; 0 = sin límite (default: 200).",
    )
    discover.add_argument(
        "--sources",
        default="",
        help="Fuentes separadas por coma (default: todas las habilitadas en sources.json).",
    )
    discover.add_argument(
        "--config",
        default="",
        help="Ruta alternativa a sources.json.",
    )
    discover.add_argument(
        "--workers", type=int, default=16, help="Hilos de verificación (default: 16)."
    )
    discover.add_argument(
        "--timeout",
        type=float,
        default=6,
        help="Timeout por stream en segundos (default: 6).",
    )
    discover.add_argument(
        "--require-image",
        action="store_true",
        help="Descarta candidatas sin imagen https válida antes de verificar.",
    )
    discover.add_argument(
        "--require-categories",
        action="store_true",
        help="Descarta candidatas sin categorías reconocidas antes de verificar.",
    )
    discover.add_argument(
        "--include-without-province",
        action="store_true",
        help="Incluye candidatas sin provincia no argentinas en la verificación (las argentinas se asignan a buenosaires).",
    )

    check = subparsers.add_parser(
        "check", help="Chequea la salud de los streams del catálogo actual."
    )
    check.add_argument(
        "--out-dir",
        default="health",
        help="Carpeta de salida para health.json y health-report.md (default: health).",
    )
    check.add_argument(
        "--province",
        default="",
        help="Filtra por carpeta (caba, cordoba, ...) o nombre de provincia.",
    )
    check.add_argument(
        "--limit", type=int, default=0, help="Máximo de radios a revisar; 0 = todas."
    )
    check.add_argument(
        "--offset", type=int, default=0, help="Desplazamiento inicial sobre las radios."
    )
    check.add_argument(
        "--workers", type=int, default=16, help="Hilos de verificación (default: 16)."
    )
    check.add_argument(
        "--timeout",
        type=float,
        default=6,
        help="Timeout por stream en segundos (default: 6).",
    )
    check.add_argument(
        "--fail-on-error",
        action="store_true",
        help="Devuelve código 1 si hay streams caídos o radios sin stream.",
    )
    check.add_argument(
        "--fix-stream-order",
        action="store_true",
        help=(
            "Reordena los campos stream* para dejar primero los que funcionan "
            "y conservar los caídos como alternativos."
        ),
    )
    check.add_argument(
        "--dry-run",
        action="store_true",
        help="Con --fix-stream-order, muestra los cambios sin escribir el catálogo.",
    )

    apply_parser = subparsers.add_parser(
        "apply", help="Inserta candidatas verificadas en */data/radios.json."
    )
    apply_parser.add_argument(
        "input",
        help="Ruta a candidates.json (o un JSON con una lista de candidatas).",
    )
    apply_parser.add_argument(
        "--zone",
        default="",
        help='Zona destino; si se omite, usa la única zona existente o "Otras".',
    )
    apply_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Muestra qué se agregaría sin modificar archivos.",
    )
    apply_parser.add_argument(
        "--only-verified",
        action="store_true",
        help="Solo aplica candidatas verificadas OK (comportamiento por defecto).",
    )
    apply_parser.add_argument(
        "--include-unverified",
        action="store_true",
        help="Incluye también candidatas con verificación fallida.",
    )
    apply_parser.add_argument(
        "--province",
        default="",
        help="Limita la aplicación a una provincia (carpeta o nombre).",
    )
    apply_parser.add_argument(
        "--default-province-dir",
        default="",
        help="Carpeta destino para candidatas sin provincia (por defecto: buenosaires para candidatas argentinas).",
    )
    apply_parser.add_argument(
        "--require-image",
        action="store_true",
        help="Omite candidatas sin imagen https válida.",
    )
    apply_parser.add_argument(
        "--require-categories",
        action="store_true",
        help="Omite candidatas sin categorías reconocidas.",
    )
    apply_parser.add_argument(
        "--include-name-duplicates",
        action="store_true",
        help=(
            "Incluye candidatas con nombre similar pero stream distinto como "
            "radios nuevas (por defecto se omiten como posibles duplicadas)."
        ),
    )
    apply_parser.add_argument(
        "--update-streams",
        action="store_true",
        help=(
            "Fusiona candidatas verificadas con nombre similar en una radio "
            "existente: agrega el stream como alternativo y deja primero los "
            "que funcionan, conservando la URL anterior."
        ),
    )
    apply_parser.add_argument(
        "--timeout",
        type=float,
        default=6,
        help=(
            "Timeout al reverificar los streams existentes al actualizar "
            "(default: 6)."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "discover":
        return cmd_discover(args)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "apply":
        return cmd_apply(args)
    parser.error(f"comando desconocido: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
