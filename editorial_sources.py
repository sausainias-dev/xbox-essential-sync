"""Merge domain-owned editorial JSON sources into the durable local catalogue.

Microsoft owns all catalogue/product facts and media. These files only own
playtime estimates, gameplay classification and translations.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
EDITORIAL_DIR = ROOT / "data" / "editorial"

PLAYTIME_FIELDS = {
    "main_story_hours", "main_story_hours_display", "main_story_hours_type",
    "main_story_hours_estimate_type", "playtime_estimate_type",
    "playtime_source_url", "playtime_source_label", "playtime_confidence",
    "playtime_last_verified", "last_verified", "main_plus_extras_hours",
    "main_plus_extras_hours_type", "main_plus_extras_hours_estimate_type",
    "completionist_hours", "completionist_hours_type",
    "completionist_hours_estimate_type", "estimated_playtime_min_hours",
    "estimated_playtime_max_hours", "estimated_average_playtime_hours",
    "early_access_initial_content_hours", "early_access_initial_content_hours_type",
    "playtime_category", "playtime_hours",
}
CLASSIFICATION_FIELDS = {"game_modes", "game_style"}
DESCRIPTION_FILES = {
    "lt": "xbox-game-pass-ultimate-lt-descriptions.json",
    "en": "xbox-game-pass-ultimate-en-descriptions.json",
    "de": "xbox-game-pass-ultimate-de-descriptions.json",
    "fr": "xbox-game-pass-ultimate-fr-descriptions.json",
    "es": "xbox-game-pass-ultimate-es-descriptions.json",
}


def _normal_title(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[™®©]", "", text).casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _year(row: dict) -> str:
    value = row.get("year") or row.get("release_year")
    if value not in (None, ""):
        return str(value)
    match = re.search(r"\((19|20)\d{2}\)\s*$", str(row.get("name") or ""))
    return match.group(0).strip("() ") if match else ""


def _load(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot load editorial source {path.name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"Editorial source {path.name} must be a JSON object.")
    return payload


def _record_index(db: dict) -> tuple[dict, dict]:
    by_id, by_title = {}, {}
    for key, record in (db.get("games") or {}).items():
        if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
            continue
        pid = str(record.get("product_id") or key).strip().upper()
        data = record["data"]
        if pid:
            by_id[pid] = record
        title = _normal_title(data.get("name"))
        if title:
            by_title.setdefault(title, []).append(record)
    return by_id, by_title


def _match(row: dict, by_id: dict, by_title: dict) -> dict | None:
    pid = str(row.get("product_id") or row.get("canonical_product_id") or "").strip().upper()
    if pid and pid in by_id:
        return by_id[pid]
    title = _normal_title(row.get("name"))
    if not title:
        return None
    candidates = by_title.get(title, [])
    year = _year(row)
    if year:
        same_year = [
            record for record in candidates
            if _year(record.get("data") or {}) == year
        ]
        candidates = same_year
    return candidates[0] if len(candidates) == 1 else None


def _rows(payload: dict, label: str) -> list[dict]:
    rows = payload.get("games")
    if not isinstance(rows, list):
        raise RuntimeError(f"{label} must contain a games array.")
    return [row for row in rows if isinstance(row, dict)]


def _merge_domain_rows(
    payload: dict, label: str, fields: set[str], by_id: dict, by_title: dict
) -> tuple[int, int]:
    matched = changed = 0
    for row in _rows(payload, label):
        record = _match(row, by_id, by_title)
        if record is None:
            continue
        data = record["data"]
        incoming = {field: row[field] for field in fields if field in row}
        if not incoming:
            continue
        matched += 1
        for field, value in incoming.items():
            if data.get(field) != value:
                data[field] = value
                changed += 1
    return matched, changed


def apply_editorial_sources(catalogue: dict, db: dict, editorial_dir: Path | None = None) -> dict:
    """Apply each specialized JSON file only to fields owned by that data domain."""
    editorial = editorial_dir or EDITORIAL_DIR
    by_id, by_title = _record_index(db)
    report = {}

    playtime_path = editorial / "xbox-catalogue-playtime.json"
    if playtime_path.is_file():
        report["playtime"] = _merge_domain_rows(
            _load(playtime_path), playtime_path.name, PLAYTIME_FIELDS, by_id, by_title
        )

    metadata_path = editorial / "xbox-catalogue-local-metadata.json"
    if metadata_path.is_file():
        report["classification"] = _merge_domain_rows(
            _load(metadata_path), metadata_path.name, CLASSIFICATION_FIELDS, by_id, by_title
        )

    translation_matches = translation_changes = 0
    for locale, filename in DESCRIPTION_FILES.items():
        path = editorial / filename
        if not path.is_file():
            continue
        payload = _load(path)
        games = payload.get("games")
        if not isinstance(games, dict):
            raise RuntimeError(f"{filename} must contain a games object.")
        for name, value in games.items():
            if not isinstance(value, dict):
                continue
            description = value.get("description_en" if locale == "en" else "description")
            if not isinstance(description, str) or not description.strip():
                continue
            record = _match({"name": name}, by_id, by_title)
            if record is None:
                # Duplicate display names such as Dead Space are only merged
                # when the source key itself has an explicit year suffix.
                continue
            data = record["data"]
            localized = data.setdefault("localized_descriptions", {})
            if localized.get(locale) != description.strip():
                localized[locale] = description.strip()
                translation_changes += 1
            translation_matches += 1
    report["translations"] = {
        "matched": translation_matches,
        "changed": translation_changes,
    }

    # The DB record is canonical; mirror only explicit local editorial fields
    # onto the current storefront rows after matching by stable product ID.
    local_fields = PLAYTIME_FIELDS | CLASSIFICATION_FIELDS | {"localized_descriptions"}
    for row in catalogue.get("games", []):
        if not isinstance(row, dict):
            continue
        pid = str(row.get("product_id") or "").strip().upper()
        record = by_id.get(pid)
        if record is None:
            record = _match(row, by_id, by_title)
        if record is None:
            continue
        for field in local_fields:
            if field in record["data"]:
                row[field] = record["data"][field]

    report["database_records"] = len(by_id)
    return report
