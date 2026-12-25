"""Persistent local catalogue store.

Microsoft is authoritative for product facts, Game Pass membership and Microsoft
store media. This module retains a durable record for every known game and never
deletes a record merely because it disappears from a Microsoft snapshot.
Independent editorial domains own translations, playtime, gameplay classification,
DLC relationship hints and community data.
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
# Unknown/new fields are preserved by default, keeping the merge forward-compatible
# without allowing local domain files to override Microsoft-owned facts.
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
    "developer", "publisher", "genres", "platforms", "description",
    "cover_url", "screenshot_urls", "image_hero_url", "image_titled_hero_url",
    "images", "trailers", "microsoft_trailers_raw", "approximate_size_bytes", "content_rating",
    "content_rating_system", "content_rating_value", "content_rating_age",
    "microsoft_product_type", "trailer_url", "gameplay_url", "related_games",
}

# Microsoft is authoritative for every field in MICROSOFT_FIELDS, including
# empty media and rating values. An API omission clears stale cached facts.

LOCAL_ENRICHMENT_FIELDS = {
    "localized_descriptions", "localized_description_sources", "locales",
    "playtime_category", "playtime_hours", "playtime",
    "playtime_source_label", "playtime_cross_check_url", "source_record_type",
    "playtime_archive_note", "last_verified",
    "main_story_hours", "main_story_with_extras_hours",
    "completionist_hours", "completion_100_hours",
    "game_modes", "game_style",
    "community_rating", "community_sentiment", "community_rating_count",
    "community_total", "community_status_counts",
    "is_dlc", "entity_type", "dlc", "dlc_for",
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
            "local": "dedicated JSON domains own translations and their provenance, playtime and its provenance, game modes/style, community data and editorial notes; Microsoft-owned product facts and media cannot be overridden",
            "dlc": "only Microsoft Durable products currently listed in a Game Pass plan are active; base-game relations require an explicit or unambiguous Microsoft product identity",
            "deletion": "records are never deleted by automated synchronization",
        },
        "games": records,
        "dlc": {},
        "non_game_products": {},
        "sync_history": [],
    }
    if persist:
        _atomic_json(path, db)
    return db


def _find_legacy_match(game: dict, records: dict, used: set[str]) -> str | None:
    """Match legacy records only on one exact normalized title and equal known year."""
    title = _normal_title(game.get("name"))
    year = game.get("year")
    if not title or year in (None, ""):
        return None
    matches = []
    for key, record in records.items():
        if key in used:
            continue
        data = record.get("data") if isinstance(record, dict) else None
        if not isinstance(data, dict) or _normal_title(data.get("name")) != title:
            continue
        old_year = data.get("year")
        if old_year in (None, "") or str(year) != str(old_year):
            continue
        matches.append(key)
    return matches[0] if len(matches) == 1 else None


def _merge_game_data(old_data: dict, fresh: dict) -> dict:
    """Replace Microsoft-owned values exactly, including empty values and maps."""
    merged = copy.deepcopy(old_data)
    for field in MICROSOFT_FIELDS:
        if field in fresh:
            # Microsoft is the only owner of these fields. Merging dictionaries
            # here would retain stale membership dates or artwork provenance.
            merged[field] = copy.deepcopy(fresh[field])

    pid = product_id_from_game(fresh) or product_id_from_game(merged)
    if pid:
        merged["product_id"] = pid
    return merged


def apply_specialized_editorial_data(catalog: dict, db: dict, editorial_dir: Path | None = None) -> dict:
    """Merge the dedicated JSON source for each locally owned data domain.

    Stable Microsoft product IDs are preferred. A unique exact title/year match
    is accepted only for legacy rows without an ID; ambiguous rows are skipped.
    Microsoft-owned facts and media are never edited by these sources.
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
        "unchanged_values": 0,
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
            candidates = [
                candidate for candidate in candidates
                if str(candidate[1].get("data", {}).get("year") or "") == str(year)
            ]
            if not candidates:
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
        unchanged = 0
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
                else:
                    unchanged += 1
                continue
            current = data.get(field)
            if overwrite or current in (None, "", [], {}):
                if current != value:
                    data[field] = copy.deepcopy(value)
                    row[field] = copy.deepcopy(value)
                    applied += 1
                else:
                    unchanged += 1
        source_map = item.get("localized_description_sources")
        if isinstance(source_map, dict):
            current_sources = data.get("localized_description_sources")
            merged_sources = copy.deepcopy(current_sources) if isinstance(current_sources, dict) else {}
            for locale, provenance in source_map.items():
                if (
                    isinstance(locale, str)
                    and re.fullmatch(r"[a-z]{2}", locale)
                    and isinstance(provenance, dict)
                    and provenance
                ):
                    merged_sources[locale] = copy.deepcopy(provenance)
            if merged_sources != current_sources:
                data["localized_description_sources"] = merged_sources
                row["localized_description_sources"] = copy.deepcopy(merged_sources)
                applied += 1
            else:
                unchanged += 1
        if applied or unchanged:
            stats["matched_records"] += 1
            stats["applied_values"] += applied
            stats["unchanged_values"] += unchanged

    local_fields = {"game_modes", "game_style"}
    playtime_fields = {
        "playtime_category", "playtime_hours", "main_story_hours",
        "main_story_hours_display", "main_story_hours_type",
        "main_story_hours_estimate_type", "playtime_estimate_type",
        "playtime_source_url", "playtime_source_label", "playtime_confidence",
        "playtime_last_verified", "last_verified", "source_record_type",
        "playtime_cross_check_url", "playtime_archive_note",
        "estimated_playtime_min_hours", "estimated_playtime_max_hours",
        "estimated_average_playtime_hours", "main_plus_extras_hours",
        "main_plus_extras_hours_type", "main_plus_extras_hours_estimate_type",
        "completionist_hours", "completionist_hours_type",
        "completionist_hours_estimate_type",
    }
    for filename, allowed in (
        ("xbox-catalogue-local-metadata.json", local_fields),
        ("xbox-catalogue-playtime.json", playtime_fields),
    ):
        rows = load_collection(filename)
        before = stats["applied_values"]
        before_matched = stats["matched_records"]
        before_unchanged = stats["unchanged_values"]
        for item in rows:
            if isinstance(item, dict):
                apply_item(filename, item, allowed)
        stats["sources"][filename] = {
            "rows": len(rows),
            "matched_records": stats["matched_records"] - before_matched,
            "applied_values": stats["applied_values"] - before,
            "unchanged_values": stats["unchanged_values"] - before_unchanged,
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
        before_matched = stats["matched_records"]
        before_unchanged = stats["unchanged_values"]
        for name, value in rows.items():
            if not isinstance(value, dict):
                continue
            text = value.get("description_en") if locale == "en" else value.get("description")
            if not isinstance(text, str) or not text.strip():
                continue
            editorial_provenance = value.get("editorial_provenance")
            item = {
                "product_id": value.get("product_id"),
                "name": name,
                "localized_descriptions": {locale: text.strip()},
            }
            if isinstance(editorial_provenance, dict) and editorial_provenance:
                item["localized_description_sources"] = {locale: editorial_provenance}
            apply_item(path.name, item, {"localized_descriptions"})
        stats["sources"][path.name] = {
            "rows": len(rows),
            "matched_records": stats["matched_records"] - before_matched,
            "applied_values": stats["applied_values"] - before,
            "unchanged_values": stats["unchanged_values"] - before_unchanged,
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
            base_game = active_by_pid.get(dlc["base_game_product_id"])
            base_game_url = (
                base_game.get("url") if isinstance(base_game, dict)
                else base_data.get("url") if isinstance(base_data, dict)
                else None
            )
            if isinstance(base_game_url, str) and base_game_url.startswith("https://www.xbox.com/"):
                dlc["base_game_url"] = base_game_url
        elif base_name:
            candidates = [
                game for game in catalog.get("games", [])
                if _normal_title(game.get("name")) == _normal_title(base_name)
            ]
            if len(candidates) == 1:
                dlc["base_game_product_id"] = product_id_from_game(candidates[0])
                dlc["base_game_name"] = candidates[0].get("name")
                dlc["base_game_url"] = candidates[0].get("url")

    return stats


def _quarantine_unverified_legacy_dlc(db: dict) -> int:
    """Deactivate legacy DLC rows that lack verified Microsoft Durable identity.

    The legacy database could mark curated editorial rows as active based on old
    title/plan data. Keep their metadata, IDs and former-game history intact, but
    do not expose them as Game Pass DLC until a current Microsoft snapshot proves
    an exact Product ID, Durable product type and active Game Pass membership.
    """
    collection = db.get("dlc")
    if not isinstance(collection, dict):
        raise RuntimeError("Local DB DLC collection is invalid.")

    quarantined = 0
    for key, record in collection.items():
        if not isinstance(record, dict):
            raise RuntimeError(f"Invalid DLC record: {key}")
        availability = record.get("availability")
        if not isinstance(availability, dict) or availability.get("is_current") is not True:
            continue

        product_id = str(record.get("product_id") or "").strip().upper()
        product_type = str(record.get("microsoft_product_type") or "").strip().casefold()
        plans = availability.get("plans")
        microsoft = record.get("microsoft")
        verified = (
            bool(product_id)
            and product_type == "durable"
            and isinstance(plans, list)
            and bool(plans)
            and set(plans).issubset(PLAN_ORDER)
            and isinstance(microsoft, dict)
            and str(microsoft.get("product_id") or "").strip().upper() == product_id
        )
        if verified:
            continue

        # Copy the legacy status exactly once, so repeated loads remain idempotent.
        if "legacy_unverified_availability" not in record:
            record["legacy_unverified_availability"] = copy.deepcopy(availability)
        record["availability"] = {
            **availability,
            "status": "unverified",
            "is_current": False,
            "plans": [],
            "last_sync_source": "legacy-dlc-quarantine",
        }
        record["eligibility_status"] = "awaiting_microsoft_confirmation"
        record["legacy_eligibility_reason"] = (
            "Legacy active status did not include a verified Microsoft Product ID, "
            "Durable product type and matching Microsoft product record."
        )
        quarantined += 1

    return quarantined


def load_local_database(db_path: Path | None = None) -> dict:
    """Load the durable DB and quarantine unverified legacy DLC without deleting it."""
    path = db_path or DEFAULT_DB_PATH
    db = _load_json(path)
    if db is None:
        raise RuntimeError(
            f"Persistent local database is missing: {path}. "
            "Refusing to bootstrap from a generated storefront catalogue."
        )
    _quarantine_unverified_legacy_dlc(db)
    validate_local_database(db)
    return db


def merge_local_catalogue(
    fresh_catalog: dict,
    previous_catalog: dict | None = None,
    db_path: Path | None = None,
    now: str | None = None,
    non_game_products: dict | None = None,
    excluded_count: int | None = None,
    persist: bool = True,
    local_database: dict | None = None,
) -> tuple[dict, dict]:
    """Upsert current Microsoft games into the durable local DB and return site view.

    Existing records absent from a snapshot are marked unavailable, never deleted.
    DLC and non-game records stay in their own collection and are not counted as games.
    """
    path = db_path or DEFAULT_DB_PATH
    timestamp = now or utc_now()
    db = copy.deepcopy(local_database) if isinstance(local_database, dict) else _load_json(path)
    if db is None:
        raise RuntimeError(
            "Persistent local database is missing. Refusing to regenerate it from xbox-essential.json."
        )
    if not isinstance(db, dict):
        raise RuntimeError("Persistent local database is invalid.")
    db.pop("manual_records", None)

    records = db.get("games")
    if not isinstance(records, dict):
        raise RuntimeError("Local DB games collection is invalid.")

    # The former overlay has been migrated into the dedicated playtime,
    # localization and gameplay-metadata sources. Remove its duplicated DB
    # shadow fields on the next validated sync; the domain loader re-applies
    # their current values and provenance later in the same pipeline.
    for record in records.values():
        if not isinstance(record, dict):
            continue
        data = record.get("data")
        if not isinstance(data, dict):
            continue
        data.pop("editorial", None)
        data.pop("manual_enrichment_updated_at", None)

    db["source_policy"] = {
        "microsoft": "product identity, Game Pass membership, official dates, descriptions, artwork, screenshots, trailers, approximate install size and content ratings",
        "local": "dedicated JSON domains own translations and their provenance, playtime and its provenance, game modes/style, community data and editorial notes; Microsoft-owned product facts and media cannot be overridden",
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
    """Exclude upcoming entries only when the exact Microsoft Product ID is active Durable DLC."""
    durable_ids = set()
    for record in (db.get("dlc") or {}).values():
        if not isinstance(record, dict):
            continue
        availability = record.get("availability") or {}
        if (
            availability.get("is_current") is not True
            or str(record.get("microsoft_product_type") or "").casefold() != "durable"
        ):
            continue
        product_ids = record.get("microsoft_product_ids") or []
        product_ids = [*product_ids, record.get("product_id")]
        durable_ids.update(
            str(pid).strip().upper()
            for pid in product_ids if isinstance(pid, str) and pid.strip()
        )

    result = copy.deepcopy(upcoming)
    games = result.get("games")
    if not isinstance(games, list):
        raise RuntimeError("Upcoming feed games collection is invalid.")
    result["games"] = [
        game for game in games
        if not isinstance(game, dict) or product_id_from_game(game) not in durable_ids
    ]
    result["count"] = len(result["games"])
    result["local_classification"] = {
        "excluded_dlc_count": len(games) - len(result["games"]),
        "source": "Microsoft active Durable product IDs",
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
    }
