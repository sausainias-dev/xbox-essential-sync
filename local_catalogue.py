"""Persistent local catalogue store.

Microsoft is an input for subscription facts only. This module keeps a durable
local record for every known game and never deletes a record when Microsoft
stops listing it. Editorial, localization, playtime, DLC and community fields
remain locally owned.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

from catalogue_helpers import PLAN_ORDER

ROOT = Path(__file__).resolve().parent
DEFAULT_DB_PATH = ROOT / "data" / "catalogue.local.json"

# Only these fields may be refreshed from the Microsoft snapshot.
# Unknown/new fields are preserved by default, which makes the merge
# forward-compatible and protects later manual enrichment fields.
MICROSOFT_FIELDS = {
    "product_id", "source_product_ids", "name", "url",
    "plans", "new_plans", "leaving_plans",
    "new_plan_order", "leaving_plan_order",
    "plan_added_dates", "leaving_dates",
    "plan_added_date_sources", "plan_added_date_precision",
    "plan_added_date_platforms",
    "essential", "pc_game_pass", "premium", "ultimate",
    "ea_play", "ubisoft_classics", "new", "leaving",
    "release_date", "year", "description",
    "developer", "publisher", "genres", "platforms",
    "cover_url", "hero_url", "titled_hero_url", "screenshot_urls",
    "trailers", "trailer_urls", "approximate_size_in_bytes",
    "content_rating", "content_rating_system", "content_rating_value",
}

DATE_MAP_FIELDS = {
    "plan_added_dates", "leaving_dates",
    "plan_added_date_sources", "plan_added_date_precision",
    "plan_added_date_platforms",
}

LOCAL_ENRICHMENT_FIELDS = {
    "localized_descriptions", "locales",
    "playtime_category", "playtime_hours", "playtime",
    "main_story_hours", "main_story_with_extras_hours",
    "completionist_hours", "completion_100_hours",
    "estimated_average_playtime_hours", "estimated_playtime_min_hours",
    "estimated_playtime_max_hours", "main_story_hours_display",
    "early_access_hours", "early_access_initial_content_hours",
    "game_modes", "game_style", "trailer_url", "gameplay_url",
    "community_rating", "community_sentiment", "community_rating_count",
    "community_total", "community_status_counts",
    "is_dlc", "entity_type", "dlc", "dlc_for", "related_games",
    "editorial", "manual", "seo", "local_notes",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normal_title(value: object) -> str:
    value = str(value or "").casefold()
    value = re.sub(r"[™®©]", "", value)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value).split())


def product_id_from_game(game: dict) -> str | None:
    value = game.get("product_id")
    if isinstance(value, str) and value.strip():
        return value.strip().upper()

    for candidate in game.get("source_product_ids", []) if isinstance(game.get("source_product_ids"), list) else []:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip().upper()

    url = game.get("url")
    if isinstance(url, str):
        path = unquote(urlparse(url).path)
        parts = [part for part in path.split("/") if part]
        if parts:
            last = parts[-1].strip()
            if re.fullmatch(r"[A-Za-z0-9]{8,32}", last):
                return last.upper()
    return None


def _dlc_alias_key(value: object) -> str:
    """Normalize explicit DLC aliases, collapsing only the known PC suffix."""
    return re.sub(r"\s+pc$", "", _normal_title(value))


def _stable_key(game: dict) -> str:
    product_id = product_id_from_game(game)
    if product_id:
        return product_id
    identity = f"{_normal_title(game.get('name'))}|{game.get('year') or ''}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    return f"legacy-{digest}"


def _load_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read local catalogue database {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"Local catalogue database must be a JSON object: {path}")
    return value


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def load_existing_local_database(db_path: Path | None = None) -> dict:
    """Load the canonical DB. Regular sync must never rebuild it from a generated feed."""
    path = db_path or DEFAULT_DB_PATH
    db = _load_json(path)
    if db is None:
        raise RuntimeError(
            f"Canonical local database is missing: {path}. "
            "Run the explicit one-time migration; generated catalogue files are not DB backups."
        )
    validate_local_database(db, allow_legacy_durable=True)
    return db


def _legacy_record(game: dict, now: str) -> dict:
    data = copy.deepcopy(game)
    product_id = product_id_from_game(data)
    if product_id:
        data["product_id"] = product_id
    return {
        "product_id": product_id,
        "entity_type": data.get("entity_type") or ("dlc" if data.get("is_dlc") else "game"),
        "availability": {
            "status": "legacy_unverified",
            "is_current": True,
            "plans": list(data.get("plans") or []),
            "first_imported_at": now,
            "last_seen_at": now,
        },
        "editorial_status": "existing_local_data",
        "data": data,
    }


def bootstrap_database(previous_catalog: dict, db_path: Path | None = None, persist: bool = True) -> dict:
    """One-time migration from the last published catalogue; no fields are discarded."""
    path = db_path or DEFAULT_DB_PATH
    existing = _load_json(path)
    if existing is not None:
        return existing

    now = utc_now()
    rows = previous_catalog.get("games", [])
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("Cannot bootstrap local DB: previous catalogue is empty or invalid.")

    records = {}
    for game in rows:
        if not isinstance(game, dict) or not game.get("name"):
            continue
        key = _stable_key(game)
        if key in records:
            raise RuntimeError(f"Duplicate stable local identity during migration: {key}")
        records[key] = _legacy_record(game, now)

    db = {
        "schema_version": 1,
        "database": "Subli.one local Xbox catalogue",
        "created_at": now,
        "updated_at": now,
        "source_policy": {
            "microsoft": "subscription membership, product identity and official dates only",
            "local": "editorial copy, translations, playtime, DLC links, screenshots, community data and manual fields",
            "deletion": "records are never deleted by automated synchronization",
        },
        "games": records,
        "dlc": {},
        "non_game_products": {},
        "manual_records": {},
        "sync_history": [],
    }
    if persist:
        _atomic_json(path, db)
    return db


def _find_legacy_match(game: dict, records: dict, used: set[str]) -> str | None:
    title = _normal_title(game.get("name"))
    year = game.get("year")
    matches = []
    for key, record in records.items():
        if key in used:
            continue
        data = record.get("data") if isinstance(record, dict) else None
        if not isinstance(data, dict) or _normal_title(data.get("name")) != title:
            continue
        old_year = data.get("year")
        if year and old_year and str(year) != str(old_year):
            continue
        matches.append(key)
    return matches[0] if len(matches) == 1 else None


def _merge_date_map(old: object, fresh: object) -> dict:
    # Microsoft owns these maps. An empty fresh map clears stale plan dates.
    return copy.deepcopy(fresh) if isinstance(fresh, dict) else {}


def _merge_game_data(old_data: dict, fresh: dict) -> dict:
    merged = copy.deepcopy(old_data)

    # Refresh the explicitly source-owned fields. The default behavior for
    # every unlisted field is preservation, not replacement.
    for field in MICROSOFT_FIELDS:
        if field not in fresh:
            # The caller only invokes this merge for a complete, validated
            # Microsoft snapshot. Missing source fields must not leave stale facts.
            merged.pop(field, None)
            continue
        value = fresh[field]
        if field in DATE_MAP_FIELDS:
            merged[field] = _merge_date_map(merged.get(field), value)
        else:
            merged[field] = copy.deepcopy(value)

    # Preserve the full legacy/local object while ensuring identity is explicit.
    pid = product_id_from_game(fresh) or product_id_from_game(merged)
    if pid:
        merged["product_id"] = pid

    return merged


MANUAL_LOCALES = {"lt", "en", "de", "fr", "es"}
MANUAL_FIELD_TYPES = {
    "game_modes": list,
    "game_style": list,
    "trailer_url": str,
    "gameplay_url": str,
    "community_rating": (int, float),
    "community_sentiment": str,
    "community_rating_count": int,
    "community_total": int,
    "community_status_counts": dict,
    "playtime_category": str,
    "local_notes": str,
    "seo": dict,
    "editorial": dict,
}


def load_manual_enrichment(path: Path | None = None) -> dict:
    """Load the human/assistant-owned overlay. Missing file means no overrides."""
    source = path or (ROOT / "data" / "editorial" / "manual-game-enrichment.json")
    if not source.is_file():
        return {"schema_version": 1, "games": {}}
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read manual game enrichment: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("games"), dict):
        raise RuntimeError("Manual game enrichment must contain a games object.")
    return payload


def _manual_numeric(value: object, field: str, product_id: str) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RuntimeError(f"{field} for {product_id} must be a number of hours.")
    if value <= 0 or value > 50000:
        raise RuntimeError(f"{field} for {product_id} must be between 0 and 50000.")
    return value


def apply_manual_enrichment(catalog: dict, db: dict, overlay: dict | None = None) -> dict:
    """Apply the shared manual overlay to the local DB and the published site rows.

    Only explicitly allowed editorial fields are accepted. Microsoft-owned
    identity, plans and dates cannot be changed through this editor.
    """
    overlay = overlay if isinstance(overlay, dict) else load_manual_enrichment()
    entries = overlay.get("games", {})
    if not isinstance(entries, dict):
        raise RuntimeError("Manual enrichment games must be an object.")

    active_rows = catalog.get("games")
    if not isinstance(active_rows, list):
        raise RuntimeError("Cannot apply manual enrichment to an invalid catalogue.")

    record_by_pid = {}
    for key, record in (db.get("games") or {}).items():
        if not isinstance(record, dict):
            continue
        pid = str(record.get("product_id") or key).strip().upper()
        if pid:
            record_by_pid[pid] = record

    active_by_pid = {
        str(row.get("product_id") or product_id_from_game(row) or "").strip().upper(): row
        for row in active_rows if isinstance(row, dict)
    }

    for raw_pid, raw_entry in entries.items():
        pid = str(raw_pid).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{8,32}", pid):
            raise RuntimeError(f"Invalid Microsoft product ID in manual enrichment: {raw_pid!r}")
        if not isinstance(raw_entry, dict):
            raise RuntimeError(f"Manual enrichment record for {pid} must be an object.")
        record = record_by_pid.get(pid)
        if record is None:
            raise RuntimeError(
                f"Manual enrichment references unknown product ID {pid}. "
                "Select a game from the local catalogue first."
            )

        data = record.setdefault("data", {})
        if not isinstance(data, dict):
            raise RuntimeError(f"Local game data for {pid} is invalid.")
        row = active_by_pid.get(pid)
        if row is None:
            row = data

        playtime = raw_entry.get("playtime", {})
        if playtime:
            if not isinstance(playtime, dict):
                raise RuntimeError(f"Playtime for {pid} must be an object.")
            numeric_fields = (
                "main_story_hours", "main_plus_extras_hours",
                "completionist_hours",
            )
            for field in numeric_fields:
                if playtime.get(field) not in (None, ""):
                    value = _manual_numeric(playtime[field], field, pid)
                    data[field] = value
                    row[field] = value

            metadata_fields = {
                "estimate_type": "playtime_estimate_type",
                "source_url": "playtime_source_url",
                "confidence": "playtime_confidence",
                "last_verified": "playtime_last_verified",
                "main_story_hours_type": "main_story_hours_type",
                "main_story_hours_estimate_type": "main_story_hours_estimate_type",
                "main_plus_extras_hours_type": "main_plus_extras_hours_type",
                "completionist_hours_type": "completionist_hours_type",
            }
            for source_field, target_field in metadata_fields.items():
                value = playtime.get(source_field)
                if value not in (None, ""):
                    if not isinstance(value, str) or len(value) > 2000:
                        raise RuntimeError(f"{source_field} for {pid} must be short text.")
                    data[target_field] = value.strip()
                    row[target_field] = value.strip()

            main = data.get("main_story_hours")
            complete = data.get("completionist_hours")
            if main is not None and complete is not None:
                low, high = sorted((main, complete))
                label = f"{low:g}-{high:g} Hours"
            elif main is not None:
                label = f"{main:g} Hours"
            else:
                label = data.get("playtime_hours")
            if label:
                data["playtime_hours"] = label
                row["playtime_hours"] = label

        descriptions = raw_entry.get("descriptions", {})
        if descriptions:
            if not isinstance(descriptions, dict):
                raise RuntimeError(f"Descriptions for {pid} must be keyed by language.")
            localized = data.get("localized_descriptions")
            if not isinstance(localized, dict):
                localized = {}
            for locale, text in descriptions.items():
                locale = str(locale).lower().strip()
                if locale not in MANUAL_LOCALES:
                    raise RuntimeError(f"Unsupported description locale {locale!r} for {pid}.")
                if not isinstance(text, str) or len(text) > 20000:
                    raise RuntimeError(f"Description for {pid}/{locale} must be text up to 20000 chars.")
                if text.strip():
                    localized[locale] = text.strip()
            data["localized_descriptions"] = localized
            row["localized_descriptions"] = copy.deepcopy(localized)

        fields = raw_entry.get("fields", {})
        if fields:
            if not isinstance(fields, dict):
                raise RuntimeError(f"Manual fields for {pid} must be an object.")
            for field, value in fields.items():
                expected_type = MANUAL_FIELD_TYPES.get(field)
                if expected_type is None:
                    raise RuntimeError(f"Field {field!r} is not editable through manual enrichment.")
                if not isinstance(value, expected_type):
                    raise RuntimeError(f"Field {field!r} has an invalid value for {pid}.")
                if isinstance(value, str) and len(value) > 20000:
                    raise RuntimeError(f"Field {field!r} is too long for {pid}.")
                data[field] = copy.deepcopy(value)
                row[field] = copy.deepcopy(value)

        dlc_items = raw_entry.get("dlc", [])
        if dlc_items:
            if not isinstance(dlc_items, list):
                raise RuntimeError(f"DLC for {pid} must be an array.")
            links = data.get("dlc")
            if not isinstance(links, list):
                links = []
            seen = {
                str(item.get("canonical_content_id"))
                for item in links if isinstance(item, dict)
            }
            for item in dlc_items:
                if not isinstance(item, dict) or not item.get("name"):
                    raise RuntimeError(f"Each DLC entry for {pid} needs a name.")
                name = str(item["name"]).strip()
                slug = str(item.get("slug") or _normal_title(name).replace(" ", "-")).strip("-").lower()
                if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,100}", slug):
                    raise RuntimeError(f"Invalid DLC slug for {pid}: {slug!r}")
                canonical_id = "manual-dlc:" + slug
                if canonical_id in seen:
                    continue
                dlc_record = {
                    "canonical_content_id": canonical_id,
                    "name": name,
                    "aliases": [name],
                    "year": item.get("year"),
                    "entity_type": "dlc",
                    "is_game": False,
                    "is_dlc": True,
                    "base_game_id": pid,
                    "base_game_name": data.get("name") or raw_entry.get("name"),
                    "requires_base_game": item.get("requires_base_game"),
                    "standalone_expansion": bool(item.get("standalone_expansion", False)),
                    "url": item.get("url") or None,
                    "availability": {"status": "manual", "is_current": None},
                    "manual": True,
                }
                existing = db.setdefault("dlc", {}).get(canonical_id)
                if isinstance(existing, dict):
                    existing.update(copy.deepcopy(dlc_record))
                else:
                    db["dlc"][canonical_id] = dlc_record
                links.append({
                    "canonical_content_id": canonical_id,
                    "name": name,
                    "url": item.get("url") or None,
                    "requires_base_game": item.get("requires_base_game"),
                    "standalone_expansion": bool(item.get("standalone_expansion", False)),
                })
                seen.add(canonical_id)
            data["dlc"] = links
            row["dlc"] = copy.deepcopy(links)

        data["manual_enrichment_updated_at"] = overlay.get("updated_at")
        row["manual_enrichment_updated_at"] = overlay.get("updated_at")
        record["data"] = data
        db.setdefault("manual_records", {})[pid] = copy.deepcopy(raw_entry)
        db["manual_records"][pid]["updated_at"] = overlay.get("updated_at")

    return {
        "manual_game_records": len(entries),
        "manual_dlc_records": sum(
            len(value.get("dlc") or []) for value in entries.values()
            if isinstance(value, dict)
        ),
    }


def build_manual_editorial_outputs(db: dict, overlay: dict | None = None) -> dict[Path, str]:
    """Render hand-entered data into existing playtime, translation and DLC assets."""
    overlay = overlay if isinstance(overlay, dict) else load_manual_enrichment()
    entries = overlay.get("games", {})
    if not isinstance(entries, dict):
        raise RuntimeError("Manual enrichment games must be an object.")

    products = {}
    for key, record in (db.get("games") or {}).items():
        if isinstance(record, dict):
            pid = str(record.get("product_id") or key).strip().upper()
            products[pid] = record.get("data") if isinstance(record.get("data"), dict) else {}

    outputs: dict[Path, str] = {}
    editorial = ROOT / "data" / "editorial"

    # Update the existing community playtime asset without dropping any records.
    playtime_path = editorial / "xbox-catalogue-playtime.json"
    if any((entry.get("playtime") or {}) for entry in entries.values() if isinstance(entry, dict)):
        payload = json.loads(playtime_path.read_text(encoding="utf-8")) if playtime_path.is_file() else {"games": []}
        rows = payload.setdefault("games", [])
        if not isinstance(rows, list):
            raise RuntimeError("The local playtime asset has an invalid games collection.")
        for raw_pid, entry in entries.items():
            if not isinstance(entry, dict) or not isinstance(entry.get("playtime"), dict):
                continue
            pid = str(raw_pid).strip().upper()
            data = products.get(pid, {})
            name = data.get("name") or entry.get("name")
            if not name:
                continue
            year = data.get("year")
            row = next((
                item for item in rows
                if isinstance(item, dict)
                and _normal_title(item.get("name")) == _normal_title(name)
                and (not year or not item.get("year") or str(item.get("year")) == str(year))
            ), None)
            if row is None:
                row = {"name": name}
                if year:
                    row["year"] = year
                rows.append(row)
            values = entry["playtime"]
            field_map = {
                "main_story_hours": "main_story_hours",
                "main_plus_extras_hours": "main_plus_extras_hours",
                "completionist_hours": "completionist_hours",
            }
            for source_field, target_field in field_map.items():
                if values.get(source_field) not in (None, ""):
                    row[target_field] = values[source_field]
            for field in (
                "main_story_hours_type",
                "main_story_hours_estimate_type",
                "main_plus_extras_hours_type",
                "completionist_hours_type",
            ):
                if values.get(field) not in (None, ""):
                    row[field] = values[field]
            if values.get("estimate_type"):
                row["playtime_estimate_type"] = values["estimate_type"]
            if values.get("source_url"):
                row["playtime_source_url"] = values["source_url"]
            if values.get("confidence"):
                row["playtime_confidence"] = values["confidence"]
            if values.get("last_verified"):
                row["last_verified"] = values["last_verified"]
        payload["updated_at"] = overlay.get("updated_at")
        outputs[playtime_path] = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    # Keep the existing per-language files in sync with the same manual text.
    locale_files = {
        "lt": ("xbox-game-pass-ultimate-lt-descriptions.json", "description"),
        "en": ("xbox-game-pass-ultimate-en-descriptions.json", "description_en"),
        "de": ("xbox-game-pass-ultimate-de-descriptions.json", "description"),
        "fr": ("xbox-game-pass-ultimate-fr-descriptions.json", "description"),
        "es": ("xbox-game-pass-ultimate-es-descriptions.json", "description"),
    }
    for locale, (filename, description_field) in locale_files.items():
        relevant = [
            (str(pid).strip().upper(), entry.get("descriptions", {}).get(locale))
            for pid, entry in entries.items()
            if isinstance(entry, dict)
            and isinstance(entry.get("descriptions"), dict)
            and entry["descriptions"].get(locale)
        ]
        if not relevant:
            continue
        path = editorial / filename
        if not path.is_file():
            raise RuntimeError(f"Cannot update missing localized description asset: {filename}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        games = payload.get("games")
        if not isinstance(games, dict):
            raise RuntimeError(f"Localized description asset has an invalid games object: {filename}")
        for pid, description in relevant:
            data = products.get(pid, {})
            source_entry = next(
                (value for key, value in entries.items() if str(key).strip().upper() == pid and isinstance(value, dict)),
                {},
            )
            name = data.get("name") or source_entry.get("name")
            if not name:
                raise RuntimeError(f"Cannot resolve game title for localized description {pid}/{locale}.")
            item = games.setdefault(name, {})
            if not isinstance(item, dict):
                item = {}
                games[name] = item
            item[description_field] = str(description).strip()
        payload["updated_at"] = overlay.get("updated_at")
        payload["description_count"] = len(games)
        outputs[path] = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    # Mirror hand-entered DLC relations into the existing separate DLC index.
    dlc_index_path = editorial / "xbox-catalogue-dlc-index.json"
    if any(entry.get("dlc") for entry in entries.values() if isinstance(entry, dict)):
        payload = json.loads(dlc_index_path.read_text(encoding="utf-8")) if dlc_index_path.is_file() else {"schema_version": 1, "records": []}
        records = payload.setdefault("records", [])
        if not isinstance(records, list):
            raise RuntimeError("The local DLC index has an invalid records collection.")
        by_id = {
            str(item.get("canonical_content_id")): item
            for item in records if isinstance(item, dict) and item.get("canonical_content_id")
        }
        for raw_pid, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            pid = str(raw_pid).strip().upper()
            base_data = products.get(pid, {})
            for item in entry.get("dlc") or []:
                slug = str(item.get("slug") or _normal_title(item.get("name")).replace(" ", "-")).strip("-").lower()
                canonical_id = "manual-dlc:" + slug
                record = {
                    "canonical_content_id": canonical_id,
                    "name": item["name"],
                    "aliases": [item["name"]],
                    "year": item.get("year"),
                    "entity_type": "dlc",
                    "is_game": False,
                    "is_dlc": True,
                    "base_game_id": pid,
                    "base_game_name": base_data.get("name") or entry.get("name"),
                    "requires_base_game": item.get("requires_base_game"),
                    "standalone_expansion": bool(item.get("standalone_expansion", False)),
                    "url": item.get("url") or None,
                    "manual": True,
                    "sources": [{"kind": "manual_game_enrichment"}],
                }
                if canonical_id in by_id:
                    by_id[canonical_id].update(record)
                else:
                    records.append(record)
                    by_id[canonical_id] = record
        payload["record_count"] = len(records)
        payload["updated_at"] = overlay.get("updated_at")
        outputs[dlc_index_path] = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    return outputs


def merge_local_catalogue(
    fresh_catalog: dict,
    previous_catalog: dict,
    db_path: Path | None = None,
    now: str | None = None,
    non_game_products: dict | None = None,
    excluded_count: int | None = None,
    persist: bool = True,
    fresh_dlc: list[dict] | None = None,
) -> tuple[dict, dict]:
    """Upsert current Microsoft games into the durable local DB and return site view.

    Existing records absent from a snapshot are marked unavailable, never deleted.
    DLC and non-game records stay in their own collection and are not counted as games.
    """
    path = db_path or DEFAULT_DB_PATH
    timestamp = now or utc_now()
    db = _load_json(path)
    if db is None:
        db = bootstrap_database(previous_catalog, path, persist=persist)

    records = db.get("games")
    if not isinstance(records, dict):
        raise RuntimeError("Local DB games collection is invalid.")
    if not isinstance(db.get("dlc", {}), dict):
        raise RuntimeError("Local DB DLC collection is invalid.")
    if not isinstance(db.get("non_game_products", {}), dict):
        db["non_game_products"] = {}
    db["source_policy"] = {
        "microsoft": "authoritative names, descriptions, artwork, screenshots, trailers, platforms, genres, release dates, developer/publisher facts, approximate size, original content ratings, and current Game Pass membership",
        "local": "playtime estimates, localized descriptions, community fields, game modes/style, editorial notes/SEO, and curated DLC metadata",
        "dlc_inclusion": "Microsoft ProductType=Durable plus explicit membership in a current core Game Pass plan SIGL; local DLC records never establish active membership",
        "relationships": "Only explicit Microsoft parent/base-game relationships or separately reviewed local product-ID links; never title-inferred",
        "deletion": "game, DLC and local editorial records are retained when absent from a single Microsoft snapshot; active status is refreshed separately",
    }

    # Seed only missing records from the recovered, explicitly curated DLC index.
    # Existing manual DLC records always win and are never overwritten here.
    dlc_index_path = ROOT / "data" / "editorial" / "xbox-catalogue-dlc-index.json"
    if dlc_index_path.is_file():
        try:
            dlc_index = json.loads(dlc_index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot read local DLC index: {exc}") from exc
        for dlc in dlc_index.get("records", []) if isinstance(dlc_index, dict) else []:
            if not isinstance(dlc, dict) or not dlc.get("is_dlc"):
                continue
            dlc_key = str(dlc.get("canonical_content_id") or "").strip()
            if not dlc_key:
                continue
            db["dlc"].setdefault(dlc_key, copy.deepcopy(dlc))

    # Index aliases only from the manually reviewed DLC registry or explicit
    # local is_dlc metadata. No title-based guess is allowed to create a DLC.
    dlc_alias_lookup: dict[str, list[str]] = {}
    for dlc_key, dlc_record in db["dlc"].items():
        if not isinstance(dlc_record, dict):
            continue
        dlc_record.setdefault("entity_type", "dlc")
        dlc_record["is_game"] = False
        dlc_record["is_dlc"] = True
        aliases = [dlc_record.get("name"), *(dlc_record.get("aliases") or [])]
        local_data = dlc_record.get("local_data")
        if isinstance(local_data, dict):
            aliases.append(local_data.get("name"))
        for alias in aliases:
            alias_key = _dlc_alias_key(alias)
            if alias_key:
                dlc_alias_lookup.setdefault(alias_key, []).append(dlc_key)

    # A recovered record may have been counted as a game by an older feed.
    # Reclassify it into the DLC collection while preserving the complete old
    # record under former_game_records for audit and data continuity.
    for old_key, old_record in list(records.items()):
        if not isinstance(old_record, dict) or not isinstance(old_record.get("data"), dict):
            continue
        old_data = old_record["data"]
        # One-time recovery only: reclassify explicit historical DLC flags.
        # A title/alias match alone is never sufficient to classify a game as DLC.
        if old_data.get("is_dlc") is not True:
            continue
        alias_key = _dlc_alias_key(old_data.get("name"))
        alias_matches = list(dict.fromkeys(dlc_alias_lookup.get(alias_key, [])))
        dlc_key = alias_matches[0] if len(alias_matches) == 1 else None
        if not dlc_key:
            # Explicit local is_dlc=true is sufficient to create a distinct DLC
            # identity, even when it has not yet been added to the curated index.
            identity = _stable_key(old_data)
            dlc_key = "dlc:" + identity.removeprefix("legacy-")
            db["dlc"].setdefault(dlc_key, {
                "canonical_content_id": dlc_key,
                "name": old_data.get("name"),
                "year": old_data.get("year"),
                "entity_type": "dlc",
                "is_game": False,
                "is_dlc": True,
                "aliases": [old_data.get("name")],
                "sources": [{"kind": "local_catalogue_explicit_is_dlc"}],
            })
            dlc_alias_lookup.setdefault(alias_key, []).append(dlc_key)

        dlc_record = db["dlc"][dlc_key]
        former = dlc_record.setdefault("former_game_records", {})
        former.setdefault(str(old_key), copy.deepcopy(old_record))
        pid = old_record.get("product_id") or product_id_from_game(old_data)
        if pid:
            product_ids = dlc_record.setdefault("microsoft_product_ids", [])
            if pid not in product_ids:
                product_ids.append(pid)
        old_availability = old_record.get("availability")
        if isinstance(old_availability, dict) and old_availability.get("is_current"):
            dlc_record["availability"] = {
                "status": "active",
                "is_current": True,
                "plans": list(old_availability.get("plans") or old_data.get("plans") or []),
                "first_imported_at": old_availability.get("first_imported_at"),
                "last_seen_at": old_availability.get("last_seen_at"),
            }
        records.pop(old_key, None)

    # Microsoft's API explicitly identifies some non-game product types, but
    # only a sample is exposed in the snapshot. Keep an append-only audit
    # registry; do not pretend this sample is a complete DLC catalogue.
    excluded = non_game_products or fresh_catalog.get("product_type_excluded_sample") or {}
    if isinstance(excluded, dict):
        for product_id, product_type in excluded.items():
            pid = str(product_id).strip().upper()
            if not pid:
                continue
            existing = db["non_game_products"].get(pid, {})
            if not isinstance(existing, dict):
                existing = {}
            existing.update({
                "product_id": pid,
                "microsoft_product_type": str(product_type),
                "last_seen_at": timestamp,
                "source": "Microsoft product hydration",
                "classification_status": existing.get("classification_status", "needs_manual_classification"),
            })
            db["non_game_products"][pid] = existing
    db["non_game_product_audit"] = {
        "last_seen_at": timestamp,
        "excluded_count_reported": (
            excluded_count if excluded_count is not None
            else fresh_catalog.get("product_type_excluded_count", 0)
        ),
        "sample_count_received": len(excluded) if isinstance(excluded, dict) else 0,
        "sample_is_complete": bool(
            isinstance(excluded, dict)
            and len(excluded) == (
                excluded_count if excluded_count is not None
                else fresh_catalog.get("product_type_excluded_count", -1)
            )
        ),
    }

    fresh_games = fresh_catalog.get("games")
    if not isinstance(fresh_games, list) or not fresh_games:
        raise RuntimeError("Refusing to merge an empty Microsoft catalogue.")

    used: set[str] = set()
    active_rows: list[dict] = []
    active_dlc_keys: set[str] = set()
    new_count = 0

    # Microsoft's plan SIGLs are the inclusion gate for DLC. The local DLC
    # index only contributes curated metadata and aliases; it never creates
    # active catalogue entries by itself.
    fresh_dlc = fresh_dlc or []
    fresh_game_ids = {
        product_id_from_game(row) for row in fresh_games if isinstance(row, dict)
    }
    active_dlc_product_ids: set[str] = set()
    for record in db["dlc"].values():
        if isinstance(record, dict):
            record["active_microsoft_product_ids"] = []
    for fresh in fresh_dlc:
        if not isinstance(fresh, dict) or not fresh.get("name"):
            raise RuntimeError("Microsoft DLC catalogue contains an invalid row.")
        if str(fresh.get("product_type") or "").casefold() != "durable":
            raise RuntimeError(f"Non-Durable product entered the DLC feed: {fresh.get('product_id')!r}")
        pid = product_id_from_game(fresh)
        plans = fresh.get("plans")
        if not pid or not isinstance(plans, list) or not plans or not set(plans).issubset({"essential", "pc", "premium", "ultimate"}):
            raise RuntimeError(f"Microsoft DLC {fresh.get('name')!r} has no valid Game Pass product identity or plan membership.")
        if pid in fresh_game_ids:
            raise RuntimeError(f"Microsoft product {pid} appears as both a game and DLC.")
        if pid in active_dlc_product_ids:
            raise RuntimeError(f"Duplicate Microsoft DLC product ID: {pid}")
        active_dlc_product_ids.add(pid)

        matching_keys = [
            key for key, row in db["dlc"].items()
            if isinstance(row, dict) and pid in (row.get("microsoft_product_ids") or [])
        ]
        if len(matching_keys) > 1:
            raise RuntimeError(f"DLC product ID {pid} is linked to multiple local DLC records.")
        dlc_key = matching_keys[0] if matching_keys else None
        if dlc_key is None:
            alias = _dlc_alias_key(fresh.get("name"))
            alias_matches = list(dict.fromkeys(dlc_alias_lookup.get(alias, [])))
            if len(alias_matches) == 1:
                dlc_key = alias_matches[0]
        if dlc_key is None:
            dlc_key = "dlc:" + pid.casefold()
            if dlc_key in db["dlc"] and pid not in (db["dlc"][dlc_key].get("microsoft_product_ids") or []):
                raise RuntimeError(f"Stable DLC key collision for Microsoft product {pid}.")
            db["dlc"].setdefault(dlc_key, {
                "canonical_content_id": dlc_key,
                "name": fresh["name"],
                "year": fresh.get("year"),
                "entity_type": "dlc",
                "is_game": False,
                "is_dlc": True,
                "aliases": [fresh["name"]],
                "sources": [{"kind": "Microsoft Game Pass Durable product"}],
                "local_data": {},
            })

        dlc_record = db["dlc"][dlc_key]
        dlc_record["entity_type"] = "dlc"
        dlc_record["is_game"] = False
        dlc_record["is_dlc"] = True
        aliases = dlc_record.setdefault("aliases", [])
        if fresh["name"] not in aliases:
            aliases.append(fresh["name"])
        product_ids = dlc_record.setdefault("microsoft_product_ids", [])
        if pid not in product_ids:
            product_ids.append(pid)
        active_ids = dlc_record.setdefault("active_microsoft_product_ids", [])
        if pid not in active_ids:
            active_ids.append(pid)
        microsoft_products = dlc_record.setdefault("microsoft_products", {})
        microsoft_products[pid] = copy.deepcopy(fresh)

        previous_availability = dlc_record.get("availability")
        first_seen = (
            previous_availability.get("first_imported_at")
            if isinstance(previous_availability, dict) else None
        ) or timestamp
        previous_plans = (
            previous_availability.get("plans", [])
            if isinstance(previous_availability, dict) else []
        )
        merged_plans = sorted(set(plans), key=lambda plan: ("essential", "pc", "premium", "ultimate").index(plan))
        dlc_record["availability"] = {
            "status": "active",
            "is_current": True,
            "plans": merged_plans,
            "first_imported_at": first_seen,
            "last_seen_at": timestamp,
            "last_sync_source": "Microsoft Xbox Game Pass public catalog Durable products",
        }
        dlc_record["product_id"] = pid
        dlc_record["name"] = fresh["name"]
        dlc_record["year"] = fresh.get("year")
        dlc_record["microsoft"] = copy.deepcopy(fresh)

        # If this exact Microsoft product ID was previously stored as a normal
        # game, reclassify it into the DLC collection without discarding history.
        former_game_keys = [
            key for key, game_record in records.items()
            if isinstance(game_record, dict)
            and str(game_record.get("product_id") or key).strip().upper() == pid
        ]
        if len(former_game_keys) > 1:
            raise RuntimeError(f"Microsoft Durable product {pid} exists in multiple local game records.")
        for former_key in former_game_keys:
            dlc_record.setdefault("former_game_records", {}).setdefault(
                str(former_key), copy.deepcopy(records[former_key])
            )
            records.pop(former_key, None)

        parent_pid = fresh.get("base_game_product_id")
        if parent_pid:
            parent_key = parent_pid if parent_pid in records else None
            if parent_key is None:
                for candidate_key, candidate in records.items():
                    candidate_data = candidate.get("data", {}) if isinstance(candidate, dict) else {}
                    source_ids = candidate_data.get("source_product_ids", []) if isinstance(candidate_data, dict) else []
                    if parent_pid == product_id_from_game(candidate_data) or parent_pid in source_ids:
                        parent_key = candidate_key
                        break
            dlc_record["base_game_product_id"] = parent_pid
            dlc_record["base_game_id"] = parent_key
            parent_record = records.get(parent_key) if parent_key else None
            parent_data = parent_record.get("data", {}) if isinstance(parent_record, dict) else {}
            dlc_record["base_game_name"] = (
                parent_data.get("name") if isinstance(parent_data, dict) else None
            ) or fresh.get("base_game_name")
            dlc_record["base_game_url"] = (
                parent_data.get("url") if isinstance(parent_data, dict) else None
            ) or fresh.get("base_game_url")
            dlc_record["relationship_source"] = fresh.get("relationship_source")
        else:
            # Preserve only a previously explicit/curated relationship. Do not
            # manufacture a parent from a similar title or shared XCloudTitleId.
            dlc_record.setdefault("base_game_product_id", None)
            dlc_record.setdefault("base_game_id", None)
            dlc_record.setdefault("base_game_name", None)

        # Older versions kept Durable IDs in the generic non-game audit set.
        legacy_audit = db["non_game_products"].pop(pid, None)
        if legacy_audit:
            dlc_record.setdefault("previous_non_game_audit", {})[pid] = legacy_audit
        active_dlc_keys.add(dlc_key)

    # Any old generic Durable records have now moved into the dedicated DLC
    # collection. Keep only genuinely non-Durable product types in this audit.
    for pid, row in list(db["non_game_products"].items()):
        if isinstance(row, dict) and str(row.get("microsoft_product_type") or "").casefold() == "durable":
            if pid not in active_dlc_product_ids:
                prior_matches = [
                    key for key, value in db["dlc"].items()
                    if isinstance(value, dict) and pid in (value.get("microsoft_product_ids") or [])
                ]
                if len(prior_matches) > 1:
                    raise RuntimeError(f"Inactive Durable product ID {pid} is linked to multiple DLC records.")
                dlc_key = prior_matches[0] if prior_matches else "dlc:" + str(pid).casefold()
                record = db["dlc"].setdefault(dlc_key, {
                    "canonical_content_id": dlc_key,
                    "product_id": pid,
                    "microsoft_product_ids": [pid],
                    "name": row.get("name") or pid,
                    "entity_type": "dlc",
                    "is_game": False,
                    "is_dlc": True,
                    "availability": {"status": "not_currently_in_game_pass", "is_current": False},
                    "previous_non_game_audit": {},
                })
                record.setdefault("previous_non_game_audit", {})[pid] = row
                db["non_game_products"].pop(pid, None)

    for fresh in fresh_games:
        if not isinstance(fresh, dict) or not fresh.get("name"):
            raise RuntimeError("Microsoft catalogue contains an invalid game row.")
        pid = product_id_from_game(fresh)
        if not pid:
            raise RuntimeError(f"Microsoft game has no stable product ID: {fresh.get('name')!r}")

        key = pid
        old_key = key if key in records else None
        if old_key is None:
            old_key = _find_legacy_match(fresh, records, used)

        old_record = records.get(old_key) if old_key else None
        old_data = old_record.get("data", {}) if isinstance(old_record, dict) else {}
        if not isinstance(old_data, dict):
            old_data = {}

        merged = _merge_game_data(old_data, fresh)
        merged["product_id"] = pid

        record_key = old_key or key
        if record_key not in records:
            new_count += 1
        previous_availability = old_record.get("availability", {}) if isinstance(old_record, dict) else {}
        first_seen = previous_availability.get("first_imported_at") or timestamp

        record = copy.deepcopy(old_record) if isinstance(old_record, dict) else {}
        record.update({
            "product_id": pid,
            "entity_type": "game",
            "availability": {
                "status": "active",
                "is_current": True,
                "plans": list(fresh.get("plans") or []),
                "first_imported_at": first_seen,
                "last_seen_at": timestamp,
                "last_sync_source": "Microsoft Xbox Game Pass public catalog",
            },
            "data": merged,
        })
        if not record.get("editorial_status"):
            record["editorial_status"] = "needs_enrichment" if not any(
                merged.get(field) for field in LOCAL_ENRICHMENT_FIELDS
            ) else "existing_local_data"

        records[record_key] = record
        used.add(record_key)
        active_rows.append(merged)

    # DLC is retained separately and only marked inactive when Microsoft no longer
    # lists it. Its editorial metadata and playtime are never removed.
    for dlc_key, dlc_record in db["dlc"].items():
        if not isinstance(dlc_record, dict):
            continue
        availability = dlc_record.get("availability")
        if dlc_key in active_dlc_keys:
            continue
        if isinstance(availability, dict) and availability.get("is_current"):
            availability.update({
                "status": "not_currently_in_game_pass",
                "is_current": False,
                "last_known_plans": list(availability.get("plans") or []),
                "removed_from_current_feed_at": timestamp,
            })

    current_keys = set(used)
    removed_count = 0
    for key, record in list(records.items()):
        if key in current_keys or not isinstance(record, dict):
            continue
        availability = record.get("availability") or {}
        if availability.get("is_current"):
            removed_count += 1
        was_current = bool(availability.get("is_current", True))
        availability.update({
            "status": "not_currently_in_game_pass",
            "is_current": False,
            "last_known_plans": list(availability.get("plans") or
                (record.get("data", {}).get("plans", []) if isinstance(record.get("data"), dict) else [])),
        })
        if was_current:
            availability["removed_from_current_feed_at"] = timestamp
        record["availability"] = availability
        records[key] = record

    # Keep a lightweight, append-only sync history for audits.
    history = db.get("sync_history")
    if not isinstance(history, list):
        history = []
    history.append({
        "at": timestamp,
        "source": "Microsoft Xbox Game Pass public catalog",
        "active_games": len(active_rows),
        "new_local_records": new_count,
        "marked_not_current": removed_count,
    })
    db["sync_history"] = history
    db["updated_at"] = timestamp
    db["games"] = records

    site_view = copy.deepcopy(fresh_catalog)
    site_view["games"] = active_rows
    active_dlc_rows = []
    for dlc_key in sorted(active_dlc_keys):
        record = db["dlc"].get(dlc_key)
        if not isinstance(record, dict):
            raise RuntimeError(f"Active DLC record disappeared from the DB: {dlc_key}")
        microsoft = record.get("microsoft")
        if not isinstance(microsoft, dict):
            raise RuntimeError(f"Active DLC record has no Microsoft snapshot: {dlc_key}")
        row = copy.deepcopy(microsoft)
        row.update({
            "canonical_content_id": dlc_key,
            "entity_type": "dlc",
            "is_dlc": True,
            "product_type": "Durable",
            "product_ids": list(record.get("active_microsoft_product_ids") or []),
            "availability": copy.deepcopy(record.get("availability") or {}),
            "base_game_product_id": record.get("base_game_product_id"),
            "base_game_id": record.get("base_game_id"),
            "base_game_name": record.get("base_game_name"),
            "base_game_url": record.get("base_game_url"),
            "relationship_source": record.get("relationship_source"),
            "playtime": copy.deepcopy(record.get("playtime") or {}),
        })
        local_data = record.get("local_data")
        if isinstance(local_data, dict):
            for field in SPECIALIZED_DLC_LOCAL_FIELDS:
                if field in local_data:
                    row[field] = copy.deepcopy(local_data[field])
        active_dlc_rows.append(row)
    site_view["dlc"] = active_dlc_rows
    site_view["dlc_count"] = len(active_dlc_rows)

    # Recalculate storefront counts after explicit DLC rows are excluded.
    site_counts = {
        plan: sum(plan in (game.get("plans") or []) for game in active_rows)
        for plan in PLAN_ORDER
    }
    site_genre_counts = {}
    for plan in PLAN_ORDER:
        values: dict[str, int] = {}
        for game in active_rows:
            if plan not in (game.get("plans") or []):
                continue
            for genre in game.get("genres") or []:
                values[genre] = values.get(genre, 0) + 1
        site_genre_counts[plan] = dict(sorted(values.items(), key=lambda item: (-item[1], item[0].casefold())))
    site_view["service_counts"] = site_counts
    site_view["genre_counts"] = site_genre_counts

    ultimate_page = (site_view.get("service_pages") or {}).get("ultimate")
    if isinstance(ultimate_page, dict):
        ultimate_games = [game for game in active_rows if "ultimate" in (game.get("plans") or [])]
        ultimate_page["available_count"] = site_counts["ultimate"]
        ultimate_page["genre_counts"] = site_genre_counts["ultimate"]
        ultimate_page["available_games"] = [
            {"name": game.get("name", ""), **({"year": game["year"]} if game.get("year") else {})}
            for game in ultimate_games
        ]
        ultimate_page["new_releases"] = [
            {"name": game.get("name", ""), **({"year": game["year"]} if game.get("year") else {}),
             "date_label": (game.get("plan_added_dates") or {}).get("ultimate", ""), "date_type": "added"}
            for game in active_rows if "ultimate" in (game.get("new_plans") or [])
        ]
        ultimate_page["leaving_soon"] = [
            {"name": game.get("name", ""), **({"year": game["year"]} if game.get("year") else {}),
             "date_label": (game.get("leaving_dates") or {}).get("ultimate", ""), "date_type": "leaves"}
            for game in active_rows if "ultimate" in (game.get("leaving_plans") or [])
        ]

    site_view["game_count_unique"] = len(active_rows)
    site_view["local_catalogue"] = {
        "source": "Subli.one persistent local catalogue",
        "generated_at": timestamp,
        "record_count": len(records),
        "active_count": len(active_rows),
        "dlc_record_count": len(db["dlc"]),
        "active_dlc_count": len(active_dlc_keys),
        "non_game_product_count": len(db.get("non_game_products") or {}),
        "retained_unavailable_count": sum(
            1 for value in records.values()
            if isinstance(value, dict) and not (value.get("availability") or {}).get("is_current")
        ),
    }

    if persist:
        _atomic_json(path, db)
    return site_view, db


def save_local_database(db: dict, db_path: Path | None = None) -> None:
    """Persist only after the caller has validated the full sync candidate."""
    path = db_path or DEFAULT_DB_PATH
    _atomic_json(path, db)


def filter_dlc_from_upcoming(upcoming: dict, db: dict) -> dict:
    """Remove only manually classified DLC from the Upcoming games feed."""
    aliases = set()
    for record in (db.get("dlc") or {}).values():
        if not isinstance(record, dict):
            continue
        values = [record.get("name"), *(record.get("aliases") or [])]
        local_data = record.get("local_data")
        if isinstance(local_data, dict):
            values.append(local_data.get("name"))
        for value in values:
            key = _dlc_alias_key(value)
            if key:
                aliases.add(key)

    result = copy.deepcopy(upcoming)
    games = result.get("games")
    if not isinstance(games, list):
        raise RuntimeError("Upcoming feed games collection is invalid.")
    result["games"] = [
        game for game in games
        if not isinstance(game, dict) or _dlc_alias_key(game.get("name")) not in aliases
    ]
    result["count"] = len(result["games"])
    result["local_classification"] = {
        "excluded_dlc_count": len(games) - len(result["games"]),
        "source": "Subli.one local DLC registry",
    }
    return result


SPECIALIZED_LOCAL_FIELDS = {
    "game_modes", "game_style", "community_rating", "community_sentiment",
    "community_rating_count", "community_total", "community_status_counts",
    "editorial", "seo", "local_notes",
}
SPECIALIZED_PLAYTIME_FIELDS = {
    "main_story_hours", "main_story_hours_type", "main_story_hours_estimate_type",
    "main_plus_extras_hours", "main_plus_extras_hours_type",
    "completionist_hours", "completionist_hours_type", "completion_100_hours",
    "playtime_category", "playtime_hours", "playtime_estimate_type",
    "playtime_source_url", "playtime_confidence", "last_verified",
    "estimated_average_playtime_hours", "estimated_playtime_min_hours",
    "estimated_playtime_max_hours", "main_story_hours_display",
    "early_access_hours", "early_access_hours_type",
    "early_access_initial_content_hours",
}
SPECIALIZED_DLC_LOCAL_FIELDS = SPECIALIZED_LOCAL_FIELDS | {
    "standalone_expansion", "requires_base_game",
}


def _specialized_rows(payload: object, filename: str) -> list[dict]:
    if not isinstance(payload, dict):
        raise RuntimeError(f"Specialized data file {filename} must contain a JSON object.")
    rows = payload.get("games")
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, dict)]
    if isinstance(rows, dict):
        output = []
        for name, value in rows.items():
            if isinstance(value, dict):
                output.append({"name": name, **value})
            elif isinstance(value, str):
                output.append({"name": name, "description": value})
        return output
    if isinstance(payload.get("records"), list):
        return [row for row in payload["records"] if isinstance(row, dict)]
    raise RuntimeError(f"Specialized data file {filename} has no games/records collection.")


def _specialized_match(row: dict, records: dict) -> str | None:
    explicit_id = None
    for field in ("product_id", "xbox_product_id", "store_product_id", "productId", "ProductId"):
        explicit_id = product_id_from_game({"product_id": row.get(field)})
        if explicit_id:
            break
    if explicit_id:
        candidates = [
            key for key, record in records.items()
            if isinstance(record, dict)
            and str(record.get("product_id") or key).strip().upper() == explicit_id
        ]
        return candidates[0] if len(candidates) == 1 else None

    title = _normal_title(row.get("name") or row.get("title"))
    if not title:
        return None
    year = row.get("year") or row.get("release_year")
    matches = []
    for key, record in records.items():
        data = record.get("data") if isinstance(record, dict) else None
        if not isinstance(data, dict) or _normal_title(data.get("name")) != title:
            continue
        if year and data.get("year") and str(year) != str(data.get("year")):
            continue
        matches.append(key)
    return matches[0] if len(matches) == 1 else None


def _read_specialized_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read specialized local data {path.name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"Specialized local data {path.name} must be a JSON object.")
    return payload


def apply_specialized_catalogue_sources(
    catalogue: dict,
    db: dict,
    root: Path | None = None,
) -> dict:
    """Merge each local JSON domain into only its owned fields.

    Microsoft-owned game facts are intentionally absent from the editable
    allow-lists. Ambiguous title matches are skipped rather than guessed.
    """
    base = root or ROOT
    editorial = base / "data" / "editorial"
    games = db.get("games")
    dlc_records = db.get("dlc")
    if not isinstance(games, dict) or not isinstance(dlc_records, dict):
        raise RuntimeError("Canonical DB must contain games and dlc objects.")

    counts = {"local_metadata": 0, "playtime": 0, "translations": {}, "ambiguous_or_unmatched": 0}

    def apply_rows(filename: str, allowed_fields: set[str], target: str) -> None:
        path = editorial / filename
        if not path.is_file():
            raise RuntimeError(f"Required specialized local data file is missing: {path}")
        payload = _read_specialized_json(path)
        for row in _specialized_rows(payload, filename):
            name = row.get("name") or row.get("title")
            if row.get("is_dlc") is True or row.get("entity_type") == "dlc":
                alias = _dlc_alias_key(name)
                matches = []
                for key, record in dlc_records.items():
                    aliases = [record.get("name"), *(record.get("aliases") or [])]
                    local_data = record.get("local_data")
                    if isinstance(local_data, dict):
                        aliases.append(local_data.get("name"))
                    if alias and alias in {_dlc_alias_key(value) for value in aliases if value}:
                        matches.append(key)
                if len(matches) != 1:
                    counts["ambiguous_or_unmatched"] += 1
                    continue
                record = dlc_records[matches[0]]
                target_key = "playtime" if target == "playtime" else "local_data"
                target_obj = record.setdefault(target_key, {})
                if not isinstance(target_obj, dict):
                    raise RuntimeError(f"DLC {matches[0]} has invalid {target_key} data.")
                for field in allowed_fields:
                    value = row.get(field)
                    if value not in (None, "", [], {}):
                        target_obj[field] = copy.deepcopy(value)
                continue

            key = _specialized_match(row, games)
            if key is None:
                counts["ambiguous_or_unmatched"] += 1
                continue
            record = games[key]
            data = record.setdefault("data", {})
            if not isinstance(data, dict):
                raise RuntimeError(f"Canonical game {key} has invalid data.")
            for field in allowed_fields:
                value = row.get(field)
                if value not in (None, "", [], {}):
                    data[field] = copy.deepcopy(value)
            if target == "playtime":
                playtime = {
                    field: copy.deepcopy(row[field])
                    for field in allowed_fields if field in row and row[field] not in (None, "", [], {})
                }
                data["playtime"] = {**(data.get("playtime") if isinstance(data.get("playtime"), dict) else {}), **playtime}
            counts[target] += 1

    apply_rows("xbox-catalogue-local-metadata.json", SPECIALIZED_LOCAL_FIELDS, "local_metadata")
    apply_rows("xbox-catalogue-playtime.json", SPECIALIZED_PLAYTIME_FIELDS, "playtime")

    locale_files = {
        "lt": "xbox-game-pass-ultimate-lt-descriptions.json",
        "en": "xbox-game-pass-ultimate-en-descriptions.json",
        "de": "xbox-game-pass-ultimate-de-descriptions.json",
        "fr": "xbox-game-pass-ultimate-fr-descriptions.json",
        "es": "xbox-game-pass-ultimate-es-descriptions.json",
    }
    for locale, filename in locale_files.items():
        path = editorial / filename
        if not path.is_file():
            raise RuntimeError(f"Required localization source is missing: {path}")
        payload = _read_specialized_json(path)
        if not isinstance(payload.get("by_product_id", {}), dict):
            raise RuntimeError(f"{filename} by_product_id must be an object.")
        applied_ids = set()
        applied = 0

        # Exact identity wins. This prevents translations from being attached
        # to a different edition that happens to share a store title.
        records_by_pid = {}
        for record_key, record in games.items():
            if isinstance(record, dict):
                record_pid = str(record.get("product_id") or record_key).strip().upper()
                records_by_pid.setdefault(record_pid, []).append(record_key)
        for raw_pid, value in (payload.get("by_product_id") or {}).items():
            pid = str(raw_pid).strip().upper()
            matching_keys = records_by_pid.get(pid, [])
            if len(matching_keys) != 1 or not isinstance(value, dict):
                counts["ambiguous_or_unmatched"] += 1
                continue
            description = value.get("description") or value.get("description_" + locale)
            if not isinstance(description, str) or not description.strip():
                continue
            key = matching_keys[0]
            data = games[key].setdefault("data", {})
            translations = data.setdefault("localized_descriptions", {})
            if not isinstance(translations, dict):
                raise RuntimeError(f"Game {key} has invalid localized_descriptions.")
            translations[locale] = description.strip()
            applied_ids.add(pid)
            applied += 1

        # Retain backwards compatibility for title-keyed files only when
        # the name/year lookup identifies one and only one local game.
        for row in _specialized_rows(payload, filename):
            key = _specialized_match(row, games)
            if key is None:
                counts["ambiguous_or_unmatched"] += 1
                continue
            record = games[key]
            pid = str(record.get("product_id") or key).strip().upper()
            if pid in applied_ids:
                continue
            description = row.get("description") or row.get("description_" + locale)
            if not isinstance(description, str) or not description.strip():
                continue
            data = record.setdefault("data", {})
            translations = data.setdefault("localized_descriptions", {})
            if not isinstance(translations, dict):
                raise RuntimeError(f"Game {key} has invalid localized_descriptions.")
            translations[locale] = description.strip()
            applied += 1
        counts["translations"][locale] = applied

    # The local DLC index owns editorial metadata only. It never determines
    # current Game Pass membership; only this sync's Microsoft Durable snapshot does.
    dlc_path = editorial / "xbox-catalogue-dlc-index.json"
    if dlc_path.is_file():
        payload = _read_specialized_json(dlc_path)
        rows = payload.get("records")
        if not isinstance(rows, list):
            raise RuntimeError("DLC index records must be an array.")
        for row in rows:
            if not isinstance(row, dict) or not row.get("is_dlc"):
                continue
            canonical_id = str(row.get("canonical_content_id") or "").strip()
            record = dlc_records.get(canonical_id)
            if record is None:
                aliases = {_dlc_alias_key(value) for value in [row.get("name"), *(row.get("aliases") or [])] if value}
                matching = [
                    value for value in dlc_records.values()
                    if aliases & {_dlc_alias_key(alias) for alias in [value.get("name"), *(value.get("aliases") or [])] if alias}
                ]
                if len(matching) == 1:
                    record = matching[0]
            if record is None:
                # Local research does not create an active DLC record.
                continue
            local_data = record.setdefault("local_data", {})
            for field in SPECIALIZED_DLC_LOCAL_FIELDS:
                value = row.get(field)
                if value not in (None, "", [], {}):
                    local_data[field] = copy.deepcopy(value)
            # The playtime file owns all duration values; the DLC index owns
            # classification and an optional explicit parent Product ID only.
            local_parent_id = str(row.get("base_game_product_id") or "").strip().upper()
            if local_parent_id and not record.get("base_game_product_id"):
                record["base_game_product_id"] = local_parent_id
                parent_matches = [
                    game_key for game_key, game_record in games.items()
                    if isinstance(game_record, dict)
                    and (
                        str(game_record.get("product_id") or game_key).strip().upper() == local_parent_id
                        or local_parent_id in [
                            str(value).strip().upper()
                            for value in (game_record.get("data") or {}).get("source_product_ids", [])
                        ]
                    )
                ]
                if len(parent_matches) > 1:
                    raise RuntimeError(f"Local DLC parent Product ID {local_parent_id} matches multiple games.")
                if len(parent_matches) == 1:
                    record["base_game_id"] = parent_matches[0]
                    record["base_game_name"] = games[parent_matches[0]]["data"].get("name")
                    record["base_game_url"] = games[parent_matches[0]]["data"].get("url")
                elif _nonempty(row.get("base_game_name")):
                    record["base_game_name"] = row["base_game_name"]
            for field in ("requires_base_game", "standalone_expansion"):
                if row.get(field) not in (None, "") and record.get(field) in (None, ""):
                    record[field] = copy.deepcopy(row[field])

    active_by_pid = {
        product_id_from_game(row): row
        for row in catalogue.get("games", [])
        if isinstance(row, dict) and product_id_from_game(row)
    }
    for key, record in games.items():
        if not isinstance(record, dict) or not (record.get("availability") or {}).get("is_current"):
            continue
        pid = str(record.get("product_id") or key).strip().upper()
        row = active_by_pid.get(pid)
        if row is not None and isinstance(record.get("data"), dict):
            for field in LOCAL_ENRICHMENT_FIELDS:
                if field in record["data"]:
                    row[field] = copy.deepcopy(record["data"][field])

    for row in catalogue.get("dlc", []) if isinstance(catalogue.get("dlc"), list) else []:
        if not isinstance(row, dict):
            continue
        canonical_id = row.get("canonical_content_id")
        record = dlc_records.get(canonical_id) if canonical_id else None
        if not isinstance(record, dict):
            continue
        row["playtime"] = copy.deepcopy(record.get("playtime") or {})
        for field in ("base_game_product_id", "base_game_id", "base_game_name", "requires_base_game", "standalone_expansion"):
            if record.get(field) not in (None, ""):
                row[field] = copy.deepcopy(record[field])
    return counts


def validate_storefront_catalogue(catalogue: dict) -> dict:
    """Validate the filtered, local-first feed that is actually published."""
    games = catalogue.get("games")
    if not isinstance(games, list) or not games:
        raise RuntimeError("Storefront catalogue must contain at least one game.")
    seen_ids = set()
    for game in games:
        if not isinstance(game, dict) or not game.get("name"):
            raise RuntimeError("Storefront catalogue contains an invalid game.")
        if game.get("is_dlc") is True or game.get("entity_type") == "dlc":
            raise RuntimeError(f"DLC leaked into the game feed: {game.get('name')}")
        pid = product_id_from_game(game)
        if pid:
            if pid in seen_ids:
                raise RuntimeError(f"Duplicate product ID in storefront catalogue: {pid}")
            seen_ids.add(pid)

    expected_counts = {
        plan: sum(plan in (game.get("plans") or []) for game in games)
        for plan in PLAN_ORDER
    }
    if catalogue.get("service_counts") != expected_counts:
        raise RuntimeError("Storefront plan counts do not match the filtered local game rows.")
    if catalogue.get("game_count_unique") != len(games):
        raise RuntimeError("Storefront unique game count does not match its game rows.")

    dlc_rows = catalogue.get("dlc", [])
    if not isinstance(dlc_rows, list):
        raise RuntimeError("Storefront DLC collection must be an array.")
    seen_dlc_ids = set()
    for row in dlc_rows:
        if not isinstance(row, dict) or row.get("entity_type") != "dlc" or row.get("is_dlc") is not True:
            raise RuntimeError("Storefront DLC contains a non-DLC record.")
        if str(row.get("product_type") or "").casefold() != "durable":
            raise RuntimeError(f"Storefront DLC is not a Microsoft Durable product: {row.get('name')!r}")
        pid = product_id_from_game(row)
        plans = row.get("plans")
        if not pid or pid in seen_dlc_ids or pid in seen_ids:
            raise RuntimeError(f"Storefront DLC has a missing or duplicate product ID: {pid!r}")
        if not isinstance(plans, list) or not plans or not set(plans).issubset({"essential", "pc", "premium", "ultimate"}):
            raise RuntimeError(f"Storefront DLC has invalid Game Pass membership: {row.get('name')!r}")
        seen_dlc_ids.add(pid)
    if catalogue.get("dlc_count", len(dlc_rows)) != len(dlc_rows):
        raise RuntimeError("Storefront DLC count does not match the DLC rows.")
    return {
        "storefront_game_count": len(games),
        "storefront_plan_counts": expected_counts,
        "storefront_dlc_count": len(dlc_rows),
    }


def validate_local_database(db: dict, allow_legacy_durable: bool = False) -> dict:
    if db.get("schema_version") != 1:
        raise RuntimeError("Unsupported local catalogue schema version.")
    games = db.get("games")
    dlc = db.get("dlc")
    non_game = db.get("non_game_products", {})
    if not isinstance(games, dict) or not isinstance(dlc, dict) or not isinstance(non_game, dict):
        raise RuntimeError("Local catalogue games/DLC/non-game collections must be objects.")

    ids = set()
    active = 0
    for key, record in games.items():
        if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
            raise RuntimeError(f"Invalid local game record: {key}")
        data = record["data"]
        pid = record.get("product_id") or product_id_from_game(data)
        if pid:
            if pid in ids:
                raise RuntimeError(f"Duplicate Microsoft product ID in local DB: {pid}")
            ids.add(pid)
        source_ids = data.get("source_product_ids") if isinstance(data.get("source_product_ids"), list) else []
        for source_pid in source_ids:
            source_pid = str(source_pid).strip().upper()
            if not source_pid or source_pid == str(pid or "").strip().upper():
                continue
            if source_pid in ids:
                raise RuntimeError(f"Duplicate Microsoft source product ID in local DB: {source_pid}")
            ids.add(source_pid)
        if record.get("entity_type") == "dlc" or data.get("is_dlc"):
            raise RuntimeError(f"DLC is stored in the games collection: {key}")
        if (record.get("availability") or {}).get("is_current"):
            active += 1

    dlc_product_ids = set()
    active_dlc = 0
    for key, record in dlc.items():
        if not isinstance(record, dict):
            raise RuntimeError(f"Invalid DLC record: {key}")
        if record.get("entity_type", "dlc") != "dlc" or record.get("is_game") is True:
            raise RuntimeError(f"Non-DLC record found in DLC collection: {key}")
        product_ids = record.get("microsoft_product_ids") or []
        if not isinstance(product_ids, list):
            raise RuntimeError(f"DLC Microsoft product IDs must be an array: {key}")
        if len(product_ids) != len(set(str(value).upper() for value in product_ids)):
            raise RuntimeError(f"DLC contains duplicate Microsoft product IDs: {key}")
        for raw_pid in product_ids:
            pid = str(raw_pid).strip().upper()
            if not pid or pid in ids or pid in dlc_product_ids:
                raise RuntimeError(f"DLC product ID is missing or duplicated across catalogue entities: {pid!r}")
            dlc_product_ids.add(pid)
        availability = record.get("availability") or {}
        if availability.get("is_current"):
            active_dlc += 1
            microsoft = record.get("microsoft")
            if not isinstance(microsoft, dict) or (
                not allow_legacy_durable
                and str(microsoft.get("product_type") or "").casefold() != "durable"
            ):
                raise RuntimeError(f"Active DLC has no validated Microsoft Durable snapshot: {key}")
            plans = availability.get("plans") or []
            if not plans or not set(plans).issubset({"essential", "pc", "premium", "ultimate"}):
                raise RuntimeError(f"Active DLC has invalid Game Pass membership: {key}")
            parent_key = record.get("base_game_id")
            if parent_key and parent_key not in games:
                raise RuntimeError(f"DLC base-game local identity does not exist: {key} -> {parent_key}")

    durable_leftovers = [
        key for key, row in non_game.items()
        if isinstance(row, dict) and str(row.get("microsoft_product_type") or "").casefold() == "durable"
    ]
    if durable_leftovers and not allow_legacy_durable:
        raise RuntimeError("Microsoft Durable products remain in the generic non-game collection.")

    return {
        "game_records": len(games),
        "active_game_records": active,
        "retained_unavailable_records": len(games) - active,
        "dlc_records": len(dlc),
        "active_dlc_records": active_dlc,
        "non_game_product_records": len(non_game),
        "manual_records": len(db.get("manual_records") or {}),
    }
