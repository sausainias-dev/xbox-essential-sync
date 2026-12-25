#!/usr/bin/env python3
"""One-time, non-destructive migration from the retired shared enrichment overlay."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EDITORIAL = ROOT / "data" / "editorial"
OVERLAY = EDITORIAL / "manual-game-enrichment.json"
DATABASE = ROOT / "data" / "catalogue.local.json"
MANIFEST = EDITORIAL / "manual-enrichment-migration-manifest.json"

LOCAL_FIELDS = {
    "game_modes", "game_style", "community_rating", "community_sentiment",
    "community_rating_count", "community_total", "community_status_counts",
    "editorial", "seo", "local_notes",
}
PLAYTIME_FIELDS = {
    "main_story_hours", "main_story_hours_type", "main_story_hours_estimate_type",
    "main_plus_extras_hours", "main_plus_extras_hours_type",
    "completionist_hours", "completionist_hours_type",
    "completion_100_hours", "early_access_hours", "early_access_hours_type",
    "playtime_category", "playtime_hours", "playtime_estimate_type",
    "playtime_source_url", "playtime_confidence", "last_verified",
}
LEGACY_META_PLAYTIME_FIELDS = PLAYTIME_FIELDS | {
    "estimated_average_playtime_hours", "estimated_playtime_min_hours",
    "estimated_playtime_max_hours", "main_story_hours_display",
    "early_access_initial_content_hours",
}
MICROSOFT_OWNED_METADATA_FIELDS = {
    "url", "plans", "plan_added_dates", "plan_added_date_years",
    "plan_added_date_precision", "plan_added_date_sources", "plan_added_date_notes",
    "plan_added_date_force", "description", "description_en", "release_date",
    "release_date_precision", "release_date_note", "release_date_region",
    "original_release_year", "developer", "publisher", "genres", "platforms",
    "cover_url", "new_plans", "new_plan_order", "leaving_plans", "leaving_dates",
    "leaving", "essential", "pc_game_pass", "premium", "ultimate", "ea_play",
    "ubisoft_classics", "new", "platform_re_release_date", "platform_release_year",
    "platform_re_release_note", "year_force",
}


def _json(path: Path, default):
    if not path.is_file():
        return copy.deepcopy(default)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read {path.name}: {exc}") from exc
    if not isinstance(value, (dict, list)):
        raise RuntimeError(f"{path.name} has an invalid JSON root.")
    return value


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
        Path(temporary).replace(path)
    except Exception:
        Path(temporary).unlink(missing_ok=True)
        raise


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _title(value: object) -> str:
    import unicodedata
    text = re.sub(r"[™®©]", "", str(value or "")).casefold()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _row_key(row: dict) -> tuple[str, str]:
    return _title(row.get("name") or row.get("title")), str(row.get("year") or row.get("release_year") or "")


def _find_row(rows: list[dict], name: str, year: object = None, product_id: str | None = None) -> dict | None:
    if product_id:
        matches = [row for row in rows if str(row.get("product_id") or "").upper() == product_id.upper()]
        if len(matches) == 1:
            return matches[0]
    key = _title(name)
    if not key:
        return None
    candidates = [row for row in rows if _title(row.get("name") or row.get("title")) == key]
    if year:
        exact = [row for row in candidates if str(row.get("year") or row.get("release_year") or "") == str(year)]
        if len(exact) == 1:
            return exact[0]
        if exact:
            return None
    return candidates[0] if len(candidates) == 1 else None


def _nonempty(value) -> bool:
    return value not in (None, "", [], {})


def _add_missing(existing: dict, source: dict, allowed: set[str]) -> int:
    added = 0
    for field in allowed:
        value = source.get(field)
        if _nonempty(value) and not _nonempty(existing.get(field)):
            existing[field] = copy.deepcopy(value)
            added += 1
    return added


def migrate(root: Path = ROOT) -> dict:
    editorial = root / "data" / "editorial"
    overlay_path = editorial / "manual-game-enrichment.json"
    manifest_path = editorial / "manual-enrichment-migration-manifest.json"
    if not overlay_path.is_file():
        return {"status": "no legacy overlay present", "migrated_games": 0}

    source_hash = _sha256(overlay_path)
    if manifest_path.is_file():
        manifest = _json(manifest_path, {})
        if manifest.get("source_sha256") != source_hash:
            raise RuntimeError(
                "The legacy overlay changed after its one-time migration. "
                "It is frozen; edit the specialized domain files instead."
            )
        return {
            "status": "already migrated",
            "migrated_games": manifest.get("migrated_games", 0),
            "source_sha256": source_hash,
            "counts": manifest.get("counts", {}),
        }

    overlay = _json(overlay_path, {})
    entries = overlay.get("games") if isinstance(overlay, dict) else None
    if not isinstance(entries, dict):
        raise RuntimeError("Legacy enrichment overlay must contain a games object.")

    db = _json(root / "data" / "catalogue.local.json", {})
    db_games = db.get("games") if isinstance(db, dict) else None
    if not isinstance(db_games, dict) or not db_games:
        raise RuntimeError("Canonical local database is missing; refusing overlay migration.")

    identities = {}
    for key, record in db_games.items():
        data = record.get("data") if isinstance(record, dict) else None
        if isinstance(data, dict):
            pid = str(record.get("product_id") or key).upper()
            identities[pid] = {
                "product_id": pid,
                "name": data.get("name"),
                "year": data.get("year"),
            }

    metadata_path = editorial / "xbox-catalogue-local-metadata.json"
    playtime_path = editorial / "xbox-catalogue-playtime.json"
    metadata = _json(metadata_path, {"updated_at": datetime.now(timezone.utc).date().isoformat(), "games": []})
    playtime = _json(playtime_path, {"updated_at": datetime.now(timezone.utc).date().isoformat(), "games": []})
    if not isinstance(metadata.get("games"), list) or not isinstance(playtime.get("games"), list):
        raise RuntimeError("Specialized metadata/playtime files must contain games arrays.")

    metadata_rows = metadata["games"]
    playtime_rows = playtime["games"]
    counts = {
        "migrated_games": 0,
        "local_metadata_fields_added": 0,
        "playtime_fields_added": 0,
        "legacy_metadata_playtime_fields_moved": 0,
        "localized_descriptions_added": {},
        "unmatched_product_ids": [],
        "dlc_rows_added": 0,
    }

    # Move legacy playtime columns out of the broad metadata file into the
    # dedicated playtime store. Existing non-empty playtime values win.
    for source_row in metadata_rows:
        if not isinstance(source_row, dict):
            continue
        name = source_row.get("name")
        if not name or not any(field in source_row for field in LEGACY_META_PLAYTIME_FIELDS):
            continue
        target = _find_row(playtime_rows, str(name), source_row.get("year"), source_row.get("product_id"))
        if target is None:
            target = {
                "name": name,
                **({"year": source_row["year"]} if source_row.get("year") else {}),
                **({"product_id": source_row["product_id"]} if source_row.get("product_id") else {}),
                **({"is_dlc": True} if source_row.get("is_dlc") is True else {}),
            }
            playtime_rows.append(target)
        elif source_row.get("is_dlc") is True:
            target["is_dlc"] = True
        moved = _add_missing(target, source_row, LEGACY_META_PLAYTIME_FIELDS)
        counts["legacy_metadata_playtime_fields_moved"] += moved

    locale_payloads = {}
    locale_files = {
        "lt": "xbox-game-pass-ultimate-lt-descriptions.json",
        "en": "xbox-game-pass-ultimate-en-descriptions.json",
        "de": "xbox-game-pass-ultimate-de-descriptions.json",
        "fr": "xbox-game-pass-ultimate-fr-descriptions.json",
        "es": "xbox-game-pass-ultimate-es-descriptions.json",
    }
    for locale, filename in locale_files.items():
        payload = _json(editorial / filename, {})
        if not isinstance(payload.get("games"), dict):
            raise RuntimeError(f"{filename} must contain a games object.")
        if not isinstance(payload.get("by_product_id", {}), dict):
            raise RuntimeError(f"{filename} by_product_id must be an object.")
        payload.setdefault("by_product_id", {})
        locale_payloads[locale] = payload
        counts["localized_descriptions_added"][locale] = 0

    dlc_path = editorial / "xbox-catalogue-dlc-index.json"
    dlc_index = _json(dlc_path, {"schema_version": 1, "records": []})
    if not isinstance(dlc_index.get("records"), list):
        raise RuntimeError("DLC index records must be an array.")
    dlc_by_key = {
        _title(row.get("name")): row
        for row in dlc_index["records"]
        if isinstance(row, dict) and row.get("name")
    }

    # Recover rows explicitly marked as DLC in the old local metadata file.
    # This preserves local classification/playtime data, but these index rows
    # never establish active Game Pass membership.
    for source_row in metadata_rows:
        if not isinstance(source_row, dict) or source_row.get("is_dlc") is not True:
            continue
        dlc_name = str(source_row.get("name") or "").strip()
        if not dlc_name:
            continue
        dlc_year = str(source_row.get("year") or "")
        normalized = _title(dlc_name)
        candidates = [
            record for record in dlc_index["records"]
            if isinstance(record, dict)
            and _title(record.get("name")) == normalized
            and (
                not dlc_year
                or not record.get("year")
                or str(record.get("year")) == dlc_year
            )
        ]
        if len(candidates) > 1:
            raise RuntimeError(f"Ambiguous explicit DLC row in local metadata: {dlc_name} ({dlc_year}).")
        record = candidates[0] if candidates else None
        if record is None:
            slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-") or "unknown"
            canonical = "dlc:" + slug + ("-" + dlc_year if dlc_year else "")
            collision = next(
                (value for value in dlc_index["records"]
                 if isinstance(value, dict) and value.get("canonical_content_id") == canonical),
                None,
            )
            if collision:
                if _title(collision.get("name")) != normalized:
                    raise RuntimeError(f"Stable DLC metadata key collision: {canonical}")
                record = collision
            else:
                record = {
                    "canonical_content_id": canonical,
                    "name": dlc_name,
                    "year": int(dlc_year) if dlc_year.isdigit() else None,
                    "entity_type": "dlc",
                    "is_game": False,
                    "is_dlc": True,
                    "aliases": [dlc_name],
                    "base_game_product_id": (
                        str(source_row["base_game_product_id"]).strip().upper()
                        if _nonempty(source_row.get("base_game_product_id")) else None
                    ),
                    "requires_base_game": source_row.get("requires_base_game"),
                    "standalone_expansion": source_row.get("standalone_expansion"),
                    "local_data": {},
                    "sources": [{"kind": "explicit_is_dlc_local_metadata"}],
                }
                dlc_index["records"].append(record)
                counts["dlc_rows_added"] += 1
        aliases = record.setdefault("aliases", [])
        if dlc_name not in aliases:
            aliases.append(dlc_name)
        record["entity_type"] = "dlc"
        record["is_game"] = False
        record["is_dlc"] = True
        local_data = record.setdefault("local_data", {})
        for field in ("requires_base_game", "standalone_expansion"):
            if _nonempty(source_row.get(field)) and not _nonempty(local_data.get(field)):
                local_data[field] = copy.deepcopy(source_row[field])
        explicit_parent = str(source_row.get("base_game_product_id") or "").strip().upper()
        if explicit_parent and not record.get("base_game_product_id"):
            record["base_game_product_id"] = explicit_parent
        dlc_by_key[normalized] = record

    for raw_pid, entry in entries.items():
        pid = str(raw_pid).strip().upper()
        if not isinstance(entry, dict):
            raise RuntimeError(f"Legacy enrichment record {pid} must be an object.")
        identity = identities.get(pid)
        if identity is None:
            counts["unmatched_product_ids"].append(pid)
            continue
        name, year = identity["name"], identity["year"]
        if not name:
            counts["unmatched_product_ids"].append(pid)
            continue
        counts["migrated_games"] += 1

        # Local-only data. Microsoft descriptions, identity, release facts,
        # artwork, genres, platforms and plans are deliberately not imported.
        local_row = _find_row(metadata_rows, name, year, pid)
        if local_row is None:
            local_row = {"name": name, "product_id": pid}
            if year:
                local_row["year"] = year
            metadata_rows.append(local_row)
        local_row["product_id"] = pid
        counts["local_metadata_fields_added"] += _add_missing(
            local_row, entry.get("fields") if isinstance(entry.get("fields"), dict) else {}, LOCAL_FIELDS
        )
        editorial_note = entry.get("playtime", {}).get("archive_note") if isinstance(entry.get("playtime"), dict) else None
        if _nonempty(editorial_note):
            editorial_data = local_row.setdefault("editorial", {})
            if isinstance(editorial_data, dict) and not _nonempty(editorial_data.get("archive_note")):
                editorial_data["archive_note"] = editorial_note
                counts["local_metadata_fields_added"] += 1

        # Merge playtime into its own file; never overwrite existing researched values.
        raw_playtime = entry.get("playtime") if isinstance(entry.get("playtime"), dict) else {}
        play_row = _find_row(playtime_rows, name, year, pid)
        if play_row is None:
            play_row = {"name": name, "product_id": pid}
            if year:
                play_row["year"] = year
            playtime_rows.append(play_row)
        play_row["product_id"] = pid
        mapped_playtime = dict(raw_playtime)
        if "estimate_type" in mapped_playtime:
            mapped_playtime.setdefault("playtime_estimate_type", mapped_playtime["estimate_type"])
        if "source_url" in mapped_playtime:
            mapped_playtime.setdefault("playtime_source_url", mapped_playtime["source_url"])
        if "confidence" in mapped_playtime:
            mapped_playtime.setdefault("playtime_confidence", mapped_playtime["confidence"])
        counts["playtime_fields_added"] += _add_missing(play_row, mapped_playtime, PLAYTIME_FIELDS)

        # A localized file is a domain source, not a generic overlay. Fill
        # only missing language entries and retain the original translations.
        descriptions = entry.get("descriptions") if isinstance(entry.get("descriptions"), dict) else {}
        same_title_records = [
            value for value in identities.values()
            if _title(value.get("name")) == _title(name)
        ]
        for locale, text in descriptions.items():
            locale = str(locale).lower()
            if locale not in locale_payloads or not isinstance(text, str) or not text.strip():
                continue
            description_field = "description_en" if locale == "en" else "description"
            payload = locale_payloads[locale]
            by_id = payload["by_product_id"].setdefault(pid, {})
            if not _nonempty(by_id.get(description_field)):
                by_id[description_field] = text.strip()
                counts["localized_descriptions_added"][locale] += 1

            # Legacy title-keyed frontend compatibility is safe only when the
            # canonical DB has exactly one edition with this normalized name.
            if len(same_title_records) == 1:
                games = payload["games"]
                old = games.get(name)
                old_text = None
                if isinstance(old, dict):
                    old_text = old.get("description") or old.get("description_en")
                elif isinstance(old, str):
                    old_text = old
                if not _nonempty(old_text):
                    games[name] = {description_field: text.strip()}

        # The local DLC index is allowed to hold curated DLC metadata, but it
        # cannot establish Game Pass membership. Only explicit parent IDs are kept.
        dlc_items = entry.get("dlc") if isinstance(entry.get("dlc"), list) else []
        for dlc in dlc_items:
            if not isinstance(dlc, dict) or not str(dlc.get("name") or "").strip():
                continue
            dlc_name = str(dlc["name"]).strip()
            key = _title(dlc_name)
            record = dlc_by_key.get(key)
            if record is None:
                slug = re.sub(r"[^a-z0-9]+", "-", key).strip("-") or "unknown"
                canonical = "manual-dlc:" + slug
                record = {
                    "canonical_content_id": canonical,
                    "name": dlc_name,
                    "entity_type": "dlc",
                    "is_game": False,
                    "is_dlc": True,
                    "aliases": [dlc_name],
                    "base_game_product_id": dlc.get("base_game_product_id"),
                    "requires_base_game": dlc.get("requires_base_game"),
                    "standalone_expansion": dlc.get("standalone_expansion"),
                    "local_data": {},
                    "sources": [{"kind": "migrated_manual_overlay", "product_id": pid}],
                }
                dlc_index["records"].append(record)
                dlc_by_key[key] = record
                counts["dlc_rows_added"] += 1
            local_data = record.setdefault("local_data", {})
            for field in ("url", "year", "requires_base_game", "standalone_expansion"):
                if _nonempty(dlc.get(field)) and not _nonempty(local_data.get(field)):
                    local_data[field] = copy.deepcopy(dlc[field])
            # Parent relations are imported only when the legacy record explicitly
            # contains a Microsoft product ID; titles are never used as a relation.
            if _nonempty(dlc.get("base_game_product_id")) and not _nonempty(record.get("base_game_product_id")):
                record["base_game_product_id"] = str(dlc["base_game_product_id"]).upper()

    # Strip legacy playtime and Microsoft-owned facts from the broad metadata
    # file only after the values are preserved in their correct domain or Git
    # history. Keep name/year/product_id solely as migration/matching keys.
    for row in metadata_rows:
        if isinstance(row, dict):
            for field in LEGACY_META_PLAYTIME_FIELDS | MICROSOFT_OWNED_METADATA_FIELDS:
                row.pop(field, None)

    metadata["updated_at"] = datetime.now(timezone.utc).date().isoformat()
    playtime["updated_at"] = datetime.now(timezone.utc).date().isoformat()
    dlc_index["updated_at"] = datetime.now(timezone.utc).date().isoformat()
    dlc_index["record_count"] = len(dlc_index["records"])
    for locale, payload in locale_payloads.items():
        payload["updated_at"] = datetime.now(timezone.utc).date().isoformat()
        payload["description_count"] = len(payload["games"])

    _write(metadata_path, metadata)
    _write(playtime_path, playtime)
    _write(dlc_path, dlc_index)
    for locale, filename in locale_files.items():
        _write(editorial / filename, locale_payloads[locale])

    manifest = {
        "schema_version": 1,
        "source_file": "data/editorial/manual-game-enrichment.json",
        "source_sha256": source_hash,
        "migrated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "migrated_games": counts["migrated_games"],
        "counts": counts,
        "policy": "One-time migration only. Microsoft-owned fields are ignored. Specialized domain files become the only inputs; the legacy overlay remains frozen as an audit source.",
    }
    _write(manifest_path, manifest)
    return {"status": "migrated", **counts, "source_sha256": source_hash}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(migrate(args.root), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
