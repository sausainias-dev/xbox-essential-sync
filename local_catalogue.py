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
    "release_date", "year",
    "developer", "publisher", "genres", "platforms",
    "cover_url", "screenshot_urls", "image_hero_url", "image_titled_hero_url",
    "images", "trailers", "microsoft_trailers_raw", "approximate_size_bytes", "content_rating",
    "content_rating_system", "content_rating_value", "content_rating_age",
    "microsoft_product_type", "trailer_url", "gameplay_url",
}

# Empty API fields must not erase a researched value. Plan membership and
# flags are intentionally excluded: those are authoritative source facts.
KEEP_EXISTING_WHEN_EMPTY = {
    "developer", "publisher", "genres", "platforms", "release_date", "year",
    "description",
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
    "game_modes", "game_style",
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
            "microsoft": "product identity, Game Pass membership, official dates, descriptions, artwork, screenshots, trailers, approximate install size and content ratings",
            "local": "specialized translations, playtime, community data, game modes/style and editorial notes; Microsoft-owned media and product facts cannot be overridden",
            "dlc": "only Microsoft Durable products currently listed in a Game Pass plan are active; base-game relations require an explicit or unambiguous Microsoft product identity",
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
    result = copy.deepcopy(old) if isinstance(old, dict) else {}
    if isinstance(fresh, dict):
        result.update(copy.deepcopy(fresh))
    return result


def _merge_game_data(old_data: dict, fresh: dict) -> dict:
    merged = copy.deepcopy(old_data)

    # Refresh the explicitly source-owned fields. The default behavior for
    # every unlisted field is preservation, not replacement.
    for field in MICROSOFT_FIELDS:
        if field not in fresh:
            continue
        value = fresh[field]
        if field in KEEP_EXISTING_WHEN_EMPTY and (value is None or value == "" or value == []):
            if merged.get(field) not in (None, "", []):
                continue
        if field in DATE_MAP_FIELDS:
            merged[field] = _merge_date_map(merged.get(field), value)
        else:
            merged[field] = copy.deepcopy(value)

    # Descriptive fallback is retained only for text fields. Artwork and video
    # are Microsoft-owned and explicitly cleared when the API no longer returns them.
    for field in ("description", "developer", "publisher", "genres", "platforms"):
        value = fresh.get(field)
        if (merged.get(field) in (None, "", []) or field not in merged) and value not in (None, "", []):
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
                # Older manual enrichment exports may still contain artwork or
                # trailer fields. Ignore them: Microsoft Store media is now the
                # sole source of truth for covers, galleries and trailers.
                if field in {
                    "cover_url", "regional_cover_url", "screenshot_urls", "images",
                    "image_hero_url", "image_titled_hero_url", "trailers",
                    "trailer_url", "gameplay_url",
                }:
                    continue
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



def apply_specialized_editorial_data(catalog: dict, db: dict, editorial_dir: Path | None = None) -> dict:
    """Merge each established editorial JSON from its own domain-specific source.

    This deliberately does not generate or promote manual-game-enrichment.json.
    Stable Microsoft IDs are preferred; otherwise a unique exact title/year
    match is required. Ambiguous legacy title matches are skipped, never guessed.
    """
    editorial = editorial_dir or (ROOT / "data" / "editorial")
    records = db.get("games")
    if not isinstance(records, dict):
        raise RuntimeError("Cannot merge editorial files into an invalid local games collection.")

    record_by_pid: dict[str, dict] = {}
    by_title: dict[str, list[tuple[str, dict]]] = {}
    for key, record in records.items():
        if not isinstance(record, dict) or not isinstance(record.get("data"), dict):
            continue
        data = record["data"]
        pid = str(record.get("product_id") or product_id_from_game(data) or key).strip().upper()
        if pid:
            record_by_pid[pid] = record
        title = _normal_title(data.get("name"))
        if title:
            by_title.setdefault(title, []).append((pid, record))

    active_by_pid = {
        str(row.get("product_id") or product_id_from_game(row) or "").strip().upper(): row
        for row in catalog.get("games", []) if isinstance(row, dict)
    }

    stats = {
        "sources": {},
        "matched_records": 0,
        "applied_values": 0,
        "ambiguous_matches": 0,
        "unmatched_records": 0,
    }

    def load_collection(filename: str, key: str = "games", *, required: bool = False):
        path = editorial / filename
        if not path.is_file():
            if required:
                raise RuntimeError(f"Required specialized editorial source is missing: {filename}")
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot read specialized editorial source {filename}: {exc}") from exc
        values = payload.get(key) if isinstance(payload, dict) else None
        if isinstance(values, dict):
            return values
        if isinstance(values, list):
            return values
        raise RuntimeError(f"Specialized editorial source {filename} must contain a {key} collection.")

    def resolve(item: dict):
        pid = str(item.get("product_id") or product_id_from_game(item) or "").strip().upper()
        if pid and pid in record_by_pid:
            return pid, record_by_pid[pid], None
        title = _normal_title(item.get("name"))
        if not title:
            return None, None, "unmatched"
        candidates = by_title.get(title, [])
        year = item.get("year") or item.get("release_year")
        if year:
            same_year = [
                candidate for candidate in candidates
                if str(candidate[1].get("data", {}).get("year") or "") == str(year)
            ]
            if same_year:
                candidates = same_year
            elif any(candidate[1].get("data", {}).get("year") for candidate in candidates):
                return None, None, "unmatched"
        if len(candidates) == 1:
            return candidates[0][0], candidates[0][1], None
        return None, None, "ambiguous" if candidates else "unmatched"

    def apply_item(source_name: str, item: dict, allowed: set[str], *, overwrite: bool = True):
        pid, record, issue = resolve(item)
        if issue:
            stats["ambiguous_matches" if issue == "ambiguous" else "unmatched_records"] += 1
            return
        data = record.setdefault("data", {})
        row = active_by_pid.get(pid, data)
        applied = 0
        for field in allowed:
            value = item.get(field)
            if value in (None, "", [] , {}):
                continue
            if field == "localized_descriptions" and isinstance(value, dict):
                current = data.get(field) if isinstance(data.get(field), dict) else {}
                merged_locales = copy.deepcopy(current)
                for locale, description in value.items():
                    if not isinstance(locale, str) or not re.fullmatch(r"[a-z]{2}", locale):
                        continue
                    if isinstance(description, str) and description.strip():
                        merged_locales[locale] = description.strip()
                if merged_locales != current:
                    data[field] = merged_locales
                    row[field] = copy.deepcopy(merged_locales)
                    applied += 1
                continue
            if field in DATE_MAP_FIELDS and isinstance(value, dict):
                current = data.get(field) if isinstance(data.get(field), dict) else {}
                merged_map = copy.deepcopy(current)
                for map_key, map_value in value.items():
                    if map_value in (None, "", [], {}):
                        continue
                    # Microsoft owns current plan membership and official dates.
                    # Legacy/specialized date indexes may only fill missing values.
                    if map_key not in merged_map or merged_map[map_key] in (None, "", [], {}):
                        merged_map[map_key] = copy.deepcopy(map_value)
                if merged_map != current:
                    data[field] = merged_map
                    row[field] = copy.deepcopy(merged_map)
                    applied += 1
                continue
            current = data.get(field)
            if overwrite or current in (None, "", [], {}):
                if current != value:
                    data[field] = copy.deepcopy(value)
                    row[field] = copy.deepcopy(value)
                    applied += 1
        if applied:
            stats["matched_records"] += 1
            stats["applied_values"] += applied

    local_fields = {
        "game_modes", "game_style", "community_rating", "community_sentiment",
        "community_rating_count", "community_total", "community_status_counts",
        "local_notes", "seo", "editorial", "description_en",
        "plan_added_dates", "plan_added_date_sources", "plan_added_date_precision",
        "plan_added_date_platforms", "plan_added_date_years", "plan_added_date_notes",
    }
    fallback_fields = {
        "game_modes", "game_style", "community_rating", "community_sentiment",
        "community_rating_count", "community_total", "community_status_counts",
        "local_notes", "description_en",
    }
    playtime_fields = {
        "playtime_category", "playtime_hours", "main_story_hours",
        "main_story_hours_display", "main_story_hours_type",
        "main_story_hours_estimate_type", "playtime_estimate_type",
        "playtime_source_url", "playtime_confidence", "playtime_last_verified",
        "estimated_playtime_min_hours", "estimated_playtime_max_hours",
        "estimated_average_playtime_hours", "main_plus_extras_hours",
        "main_plus_extras_hours_type", "main_plus_extras_hours_estimate_type",
        "completionist_hours", "completionist_hours_type",
        "completionist_hours_estimate_type",
    }
    overlay_fields = {
        "game_modes", "game_style", "community_rating", "community_sentiment",
        "community_rating_count", "community_total", "community_status_counts",
        "local_notes", "editorial", "seo",
    }

    for filename, allowed in (
        ("xbox-catalogue-local-metadata.json", local_fields),
        ("xbox-catalogue-fallback.json", fallback_fields),
        ("xbox-ea-play-verified-overlay.json", overlay_fields),
        ("xbox-catalogue-playtime.json", playtime_fields),
    ):
        rows = load_collection(filename)
        before = stats["applied_values"]
        for item in rows:
            if isinstance(item, dict):
                apply_item(filename, item, allowed, overwrite=filename != "xbox-catalogue-fallback.json")
        stats["sources"][filename] = {
            "rows": len(rows),
            "applied_values": stats["applied_values"] - before,
        }

    # Language-specific files own only their language's description text.
    # Every language file owns only its language-specific description field.
    # This glob intentionally includes future/legacy language codes, so adding a
    # specialized translation source does not require changing the merge pipeline.
    for path in sorted(editorial.glob("xbox-game-pass-ultimate-*-descriptions.json")):
        match = re.fullmatch(r"xbox-game-pass-ultimate-([a-z]{2})-descriptions\.json", path.name)
        if not match:
            continue
        locale = match.group(1).lower()
        rows = load_collection(path.name)
        before = stats["applied_values"]
        for name, value in rows.items():
            if not isinstance(value, dict):
                continue
            text = value.get("description_en") if locale == "en" else value.get("description")
            if not isinstance(text, str) or not text.strip():
                continue
            apply_item(path.name, {"name": name, "localized_descriptions": {locale: text.strip()}},
                       {"localized_descriptions"})
        stats["sources"][path.name] = {
            "rows": len(rows),
            "applied_values": stats["applied_values"] - before,
        }

    # The historic added-date index is keyed by its old page URL. Apply it only
    # when that exact URL is still present in the local record; never fuzzy-match it.
    date_path = editorial / "xbox-catalogue-added-dates.json"
    if date_path.is_file():
        try:
            payload = json.loads(date_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot read specialized editorial source xbox-catalogue-added-dates.json: {exc}") from exc
        date_rows = payload.get("games") if isinstance(payload, dict) else None
        if not isinstance(date_rows, dict):
            raise RuntimeError("xbox-catalogue-added-dates.json must contain a games object.")
        before = stats["applied_values"]
        by_url = {
            str(record.get("data", {}).get("url")): (pid, record)
            for pid, record in record_by_pid.items()
            if isinstance(record.get("data"), dict) and record["data"].get("url")
        }
        for url, values in date_rows.items():
            matched = by_url.get(str(url))
            if not matched or not isinstance(values, dict):
                stats["unmatched_records"] += 1
                continue
            pid, record = matched
            apply_item("xbox-catalogue-added-dates.json",
                       {"product_id": pid, **values}, DATE_MAP_FIELDS)
        stats["sources"]["xbox-catalogue-added-dates.json"] = {
            "rows": len(date_rows),
            "applied_values": stats["applied_values"] - before,
        }

    # Editorial DLC metadata may enrich a Microsoft-listed Durable row, but it
    # cannot create Game Pass membership or publish an inactive DLC.
    dlc_index = load_collection("xbox-catalogue-dlc-index.json", key="records")
    dlc_by_alias = {}
    for entry in dlc_index:
        if not isinstance(entry, dict):
            continue
        for alias in [entry.get("name"), *(entry.get("aliases") or [])]:
            key = _dlc_alias_key(alias)
            if key:
                dlc_by_alias[key] = entry
    for dlc in catalog.get("gamepass_dlc", []):
        if not isinstance(dlc, dict):
            continue
        entry = dlc_by_alias.get(_dlc_alias_key(dlc.get("name")))
        if not entry:
            continue
        base_id = entry.get("base_game_product_id") or entry.get("base_game_id")
        base_name = entry.get("base_game_name")
        if base_id and str(base_id).strip().upper() in record_by_pid:
            dlc["base_game_product_id"] = str(base_id).strip().upper()
            base_data = record_by_pid[dlc["base_game_product_id"]].get("data", {})
            dlc["base_game_name"] = base_data.get("name") or base_name
        elif base_name:
            candidates = [
                game for game in catalog.get("games", [])
                if _normal_title(game.get("name")) == _normal_title(base_name)
            ]
            if len(candidates) == 1:
                dlc["base_game_product_id"] = product_id_from_game(candidates[0])
                dlc["base_game_name"] = candidates[0].get("name")

    return stats


def merge_local_catalogue(
    fresh_catalog: dict,
    previous_catalog: dict,
    db_path: Path | None = None,
    now: str | None = None,
    non_game_products: dict | None = None,
    excluded_count: int | None = None,
    persist: bool = True,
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
    db["source_policy"] = {
        "microsoft": "product identity, Game Pass membership, official dates, descriptions, artwork, screenshots, trailers, approximate install size and content ratings",
        "local": "specialized translations, playtime, community data, game modes/style and editorial notes; Microsoft-owned media and product facts cannot be overridden",
        "dlc": "only Microsoft Durable products currently listed in a Game Pass plan are active; base-game relations require an explicit or unambiguous Microsoft product identity",
        "deletion": "records are never deleted by automated synchronization",
    }
    if not isinstance(db.get("dlc", {}), dict):
        raise RuntimeError("Local DB DLC collection is invalid.")
    if not isinstance(db.get("non_game_products", {}), dict):
        db["non_game_products"] = {}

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
    dlc_alias_lookup: dict[str, str] = {}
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
                dlc_alias_lookup[alias_key] = dlc_key

    # A recovered record may have been counted as a game by an older feed.
    # Reclassify it into the DLC collection while preserving the complete old
    # record under former_game_records for audit and data continuity.
    for old_key, old_record in list(records.items()):
        if not isinstance(old_record, dict) or not isinstance(old_record.get("data"), dict):
            continue
        old_data = old_record["data"]
        alias_key = _dlc_alias_key(old_data.get("name"))
        if old_data.get("is_dlc") is not True and alias_key not in dlc_alias_lookup:
            continue
        dlc_key = dlc_alias_lookup.get(alias_key)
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
            dlc_alias_lookup[alias_key] = dlc_key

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

    for fresh in fresh_games:
        if not isinstance(fresh, dict) or not fresh.get("name"):
            raise RuntimeError("Microsoft catalogue contains an invalid game row.")
        pid = product_id_from_game(fresh)
        if not pid:
            raise RuntimeError(f"Microsoft game has no stable product ID: {fresh.get('name')!r}")

        # A Microsoft ProductType=Game row is always a game, even when a
        # similarly named editorial DLC record exists. Only the separate
        # Microsoft-listed Durable feed below can activate a DLC record.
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

    # Upsert only Durable products Microsoft explicitly lists in a Game Pass
    # plan. The editorial DLC registry is a metadata hint, never a membership source.
    fresh_dlc = fresh_catalog.get("gamepass_dlc", [])
    if not isinstance(fresh_dlc, list):
        raise RuntimeError("Microsoft Game Pass DLC collection must be an array.")
    seen_dlc_products = set()
    for fresh_item in fresh_dlc:
        if not isinstance(fresh_item, dict):
            raise RuntimeError("Microsoft Game Pass DLC contains an invalid record.")
        product_id = str(fresh_item.get("product_id") or "").strip().upper()
        name = str(fresh_item.get("name") or "").strip()
        plans = fresh_item.get("plans")
        if not product_id or not name or not isinstance(plans, list) or not plans:
            raise RuntimeError("Microsoft Game Pass DLC requires a product ID, name and active plan.")
        if str(fresh_item.get("microsoft_product_type") or fresh_item.get("product_type") or "").casefold() != "durable":
            raise RuntimeError(f"Non-Durable product was included in the DLC feed: {name}")
        if product_id in seen_dlc_products:
            raise RuntimeError(f"Duplicate Microsoft DLC product ID: {product_id}")
        seen_dlc_products.add(product_id)

        key = "microsoft-dlc:" + product_id
        old_key = next((
            candidate_key for candidate_key, candidate in db["dlc"].items()
            if isinstance(candidate, dict) and (
                str(candidate.get("product_id") or "").strip().upper() == product_id
                or product_id in {
                    str(value).strip().upper()
                    for value in (candidate.get("microsoft_product_ids") or [])
                }
            )
        ), None)
        if old_key and old_key != key:
            key = old_key
        record = copy.deepcopy(db["dlc"].get(key) or {})
        previous_availability = record.get("availability")
        first_seen = (
            previous_availability.get("first_imported_at")
            if isinstance(previous_availability, dict) else None
        ) or timestamp
        record.update({
            "canonical_content_id": record.get("canonical_content_id") or key,
            "product_id": product_id,
            "microsoft_product_ids": [product_id],
            "name": name,
            "aliases": list(dict.fromkeys([name, *(record.get("aliases") or [])])),
            "year": fresh_item.get("year"),
            "entity_type": "dlc",
            "is_game": False,
            "is_dlc": True,
            "base_game_product_id": fresh_item.get("base_game_product_id"),
            "base_game_name": fresh_item.get("base_game_name"),
            "microsoft_product_type": "Durable",
            "microsoft": copy.deepcopy(fresh_item),
            "availability": {
                "status": "active",
                "is_current": True,
                "plans": list(plans),
                "first_imported_at": first_seen,
                "last_seen_at": timestamp,
                "last_sync_source": "Microsoft Xbox Game Pass public catalog",
            },
        })
        db["dlc"][key] = record
        active_dlc_keys.add(key)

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
    site_view["gamepass_dlc"] = [
        copy.deepcopy(record.get("microsoft"))
        for record in db["dlc"].values()
        if isinstance(record, dict)
        and (record.get("availability") or {}).get("is_current") is True
        and isinstance(record.get("microsoft"), dict)
    ]
    site_view["gamepass_dlc_count"] = len(site_view["gamepass_dlc"])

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


    dlc_rows = catalogue.get("gamepass_dlc", [])
    if not isinstance(dlc_rows, list):
        raise RuntimeError("Storefront Game Pass DLC collection must be an array.")
    seen_dlc_ids = set()
    for dlc in dlc_rows:
        if not isinstance(dlc, dict) or not dlc.get("name"):
            raise RuntimeError("Storefront Game Pass DLC contains an invalid row.")
        pid = str(dlc.get("product_id") or "").strip().upper()
        if not pid or pid in seen_dlc_ids:
            raise RuntimeError(f"Storefront Game Pass DLC has a missing or duplicate product ID: {pid!r}")
        seen_dlc_ids.add(pid)
        if str(dlc.get("microsoft_product_type") or "").casefold() != "durable":
            raise RuntimeError(f"Non-Durable product leaked into Game Pass DLC: {dlc.get('name')}")
        plans = dlc.get("plans")
        if not isinstance(plans, list) or not plans or not set(plans).issubset(PLAN_ORDER):
            raise RuntimeError(f"Game Pass DLC has invalid membership plans: {dlc.get('name')}")
        if dlc.get("is_dlc") is not True or dlc.get("entity_type") != "dlc":
            raise RuntimeError(f"Game Pass DLC has no explicit DLC classification: {dlc.get('name')}")
    if catalogue.get("gamepass_dlc_count", len(dlc_rows)) != len(dlc_rows):
        raise RuntimeError("Game Pass DLC count does not match the published DLC rows.")

    expected_counts = {
        plan: sum(plan in (game.get("plans") or []) for game in games)
        for plan in PLAN_ORDER
    }
    if catalogue.get("service_counts") != expected_counts:
        raise RuntimeError("Storefront plan counts do not match the filtered local game rows.")
    if catalogue.get("game_count_unique") != len(games):
        raise RuntimeError("Storefront unique game count does not match its game rows.")
    return {
        "storefront_game_count": len(games),
        "storefront_plan_counts": expected_counts,
    }


def validate_local_database(db: dict) -> dict:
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
        if record.get("entity_type") == "dlc" or data.get("is_dlc"):
            raise RuntimeError(f"DLC is stored in the games collection: {key}")
        if (record.get("availability") or {}).get("is_current"):
            active += 1

    active_dlc_ids = set()
    for key, record in dlc.items():
        if not isinstance(record, dict):
            raise RuntimeError(f"Invalid DLC record: {key}")
        if record.get("entity_type", "dlc") != "dlc":
            raise RuntimeError(f"Non-DLC record found in DLC collection: {key}")
        availability = record.get("availability") or {}
        if availability.get("is_current") is True:
            pid = str(record.get("product_id") or "").strip().upper()
            if not pid or pid in active_dlc_ids:
                raise RuntimeError(f"Active DLC has a missing or duplicate Microsoft product ID: {key}")
            active_dlc_ids.add(pid)
            if str(record.get("microsoft_product_type") or "").casefold() != "durable":
                raise RuntimeError(f"Active DLC is not a Microsoft Durable product: {key}")
            plans = availability.get("plans")
            if not isinstance(plans, list) or not plans or not set(plans).issubset(PLAN_ORDER):
                raise RuntimeError(f"Active DLC has invalid Game Pass membership: {key}")
            if not isinstance(record.get("microsoft"), dict):
                raise RuntimeError(f"Active DLC is missing its Microsoft product data: {key}")

    return {
        "game_records": len(games),
        "active_game_records": active,
        "retained_unavailable_records": len(games) - active,
        "dlc_records": len(dlc),
        "non_game_product_records": len(non_game),
        "manual_records": len(db.get("manual_records") or {}),
    }
