#!/usr/bin/env python3
"""Import the existing SellAuth theme's editorial JSON into the Git-owned local store.

This is a one-time, non-destructive migration: existing repository copies win.
It never deletes or overwrites local editorial files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

KNOWN_ASSETS = (
    "xbox-catalogue-local-metadata.json",
    "xbox-catalogue-playtime.json",
    "xbox-catalogue-fallback.json",
    "xbox-catalogue-added-dates.json",
    "xbox-ea-play-verified-overlay.json",
    "xbox-catalogue-dlc-index.json",
    "xbox-catalogue-data-contract.json",
    "xbox-catalogue-local-data-manifest.json",
    "xbox-game-pass-ultimate-lt-catalog.json",
    "xbox-game-pass-ultimate-lt-descriptions.json",
    "xbox-game-pass-ultimate-en-descriptions.json",
    "xbox-game-pass-ultimate-de-descriptions.json",
    "xbox-game-pass-ultimate-fr-descriptions.json",
    "xbox-game-pass-ultimate-es-descriptions.json",
    "xbox-game-pass-ultimate-pl-descriptions.json",
    "xbox-game-pass-ultimate-it-descriptions.json",
    "xbox-game-pass-ultimate-nl-descriptions.json",
    "xbox-game-pass-ultimate-pt-descriptions.json",
    "xbox-game-pass-ultimate-de-descriptions.js",
    "xbox-game-pass-ultimate-es-descriptions.js",
    "xbox-game-pass-ultimate-fr-descriptions.js",
    "upcoming-game-pass-games-lt-descriptions.json",
    "upcoming-translations-en.json",
    "upcoming-translations-de.json",
    "upcoming-translations-fr.json",
    "upcoming-translations-es.json",
)

REQUIRED = set(KNOWN_ASSETS) - {
    # These three files were introduced by the local-catalogue migration,
    # so they are created in Git and are not expected in the pre-existing theme.
    "xbox-catalogue-dlc-index.json",
    "xbox-catalogue-data-contract.json",
    "xbox-catalogue-local-data-manifest.json",
}

MINIMUM_GAME_COUNTS = {
    "xbox-catalogue-local-metadata.json": 1392,
    "xbox-catalogue-playtime.json": 468,
    "xbox-catalogue-fallback.json": 690,
    "xbox-catalogue-added-dates.json": 431,
    "xbox-game-pass-ultimate-lt-catalog.json": 660,
    "xbox-game-pass-ultimate-lt-descriptions.json": 721,
    "xbox-game-pass-ultimate-en-descriptions.json": 701,
    "xbox-game-pass-ultimate-de-descriptions.json": 721,
    "xbox-game-pass-ultimate-fr-descriptions.json": 725,
    "xbox-game-pass-ultimate-es-descriptions.json": 726,
    "upcoming-game-pass-games-lt-descriptions.json": 112,
    "upcoming-translations-en.json": 2,
    "upcoming-translations-de.json": 112,
    "upcoming-translations-fr.json": 112,
    "upcoming-translations-es.json": 112,
}


def payload_count(payload: object) -> int:
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, dict):
        for key in ("games", "records", "descriptions", "items"):
            value = payload.get(key)
            if isinstance(value, (list, dict)):
                return len(value)
    return 0


def load_recovery_archive(archive_path: Path | None) -> dict[str, bytes]:
    """Read verified original editorial files from the optional recovery ZIP."""
    if archive_path is None or not archive_path.is_file():
        return {}

    allowed_paths = {f"assets/{name}" for name in KNOWN_ASSETS}
    allowed_paths.update({"locales/lt.json", "locales/en.json", "locales/de.json"})
    try:
        with zipfile.ZipFile(archive_path, "r") as archive:
            names = set(archive.namelist())
            if "manifest.json" not in names:
                raise RuntimeError("Recovery ZIP is missing manifest.json.")
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            files = manifest.get("files") if isinstance(manifest, dict) else None
            if not isinstance(files, dict) or not files:
                raise RuntimeError("Recovery ZIP manifest has no file checksums.")
            unlisted = names - {"manifest.json"} - set(files)
            if unlisted:
                raise RuntimeError(
                    "Recovery ZIP contains files not listed in its manifest: "
                    + ", ".join(sorted(unlisted))
                )

            recovered: dict[str, bytes] = {}
            for path, expected in files.items():
                if path not in allowed_paths:
                    raise RuntimeError(f"Recovery ZIP contains a non-approved path: {path}")
                if path not in names:
                    raise RuntimeError(f"Recovery ZIP manifest file is missing: {path}")
                data = archive.read(path)
                actual_hash = hashlib.sha256(data).hexdigest()
                if not isinstance(expected, dict) or actual_hash != expected.get("sha256"):
                    raise RuntimeError(f"Recovery ZIP checksum mismatch: {path}")
                if expected.get("bytes") != len(data):
                    raise RuntimeError(f"Recovery ZIP size mismatch: {path}")
                if path.startswith("assets/") and path.endswith(".json"):
                    try:
                        json.loads(data.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise RuntimeError(f"Recovery ZIP JSON is invalid: {path}: {exc}") from exc
                recovered[path] = data

            required_archive_paths = {f"assets/{name}" for name in REQUIRED}
            missing = required_archive_paths - set(recovered)
            if missing:
                raise RuntimeError(
                    "Recovery ZIP is missing required original assets: "
                    + ", ".join(sorted(missing))
                )
            return recovered
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read original editorial recovery ZIP: {exc}") from exc


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_dlc_title(value: object) -> str:
    import re
    import unicodedata
    text = str(value or "").casefold()
    text = re.sub(r"\s*\(\s*pc\s*\)$", "", text)
    text = re.sub(r"[™®©]", "", text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def merge_recovered_dlc_assets(editorial_dir: Path) -> dict:
    """Import only rows explicitly marked is_dlc=true; preserve curated rows."""
    import re

    index_path = editorial_dir / "xbox-catalogue-dlc-index.json"
    if index_path.exists():
        index = json.loads(index_path.read_text(encoding="utf-8"))
    else:
        index = {"schema_version": 1, "records": []}
    if not isinstance(index, dict) or not isinstance(index.get("records"), list):
        raise SystemExit("Local DLC index is invalid; refusing to publish.")

    records = index["records"]
    by_title = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        for alias in [record.get("name"), *(record.get("aliases") or [])]:
            key = normalize_dlc_title(alias)
            if key:
                by_title[key] = record

    metadata_path = editorial_dir / "xbox-catalogue-local-metadata.json"
    playtime_path = editorial_dir / "xbox-catalogue-playtime.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    playtime = json.loads(playtime_path.read_text(encoding="utf-8"))

    metadata_rows = metadata.get("games", [])
    playtime_rows = playtime.get("games", [])
    playtime_by_title = {}
    for position, row in enumerate(playtime_rows):
        if isinstance(row, dict) and row.get("is_dlc") is True:
            key = (normalize_dlc_title(row.get("name")), str(row.get("year") or ""))
            playtime_by_title.setdefault(key, []).append((position, row))

    imported = 0
    for position, row in enumerate(metadata_rows):
        if not isinstance(row, dict) or row.get("is_dlc") is not True:
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        year = str(row.get("year") or "")
        title_key = normalize_dlc_title(name)
        record = by_title.get(title_key)
        if record is None:
            slug = re.sub(r"[^a-z0-9]+", "-", title_key).strip("-") or "unknown"
            canonical_id = "dlc:" + slug + ("-" + year if year else "")
            record = {
                "canonical_content_id": canonical_id,
                "name": name.removesuffix(" (PC)").strip(),
                "year": int(year) if year.isdigit() else None,
                "entity_type": "dlc",
                "is_game": False,
                "is_dlc": True,
                "aliases": [],
                "playtime": {},
                "sources": [],
            }
            records.append(record)
            by_title[title_key] = record

        aliases = record.setdefault("aliases", [])
        if name not in aliases:
            aliases.append(name)
        record.setdefault("entity_type", "dlc")
        record["is_game"] = False
        record["is_dlc"] = True

        # Preserve the complete recovered local metadata row, not just playtime.
        local_data = record.setdefault("local_data", {})
        if not isinstance(local_data, dict):
            local_data = {}
            record["local_data"] = local_data
        for field, value in row.items():
            local_data.setdefault(field, value)

        record_sources = record.setdefault("sources", [])
        metadata_source = {"file": metadata_path.name, "row": position, "kind": "explicit_dlc_metadata"}
        if metadata_source not in record_sources:
            record_sources.append(metadata_source)

        matches = playtime_by_title.get((title_key, year), [])
        if not matches:
            matches = playtime_by_title.get((title_key, ""), [])
        if matches:
            playtime_row_index, playtime_row = matches[0]
            playtime_data = record.setdefault("playtime", {})
            for field in (
                "main_story_hours", "main_story_hours_type", "main_story_hours_estimate_type",
                "main_plus_extras_hours", "main_plus_extras_hours_type",
                "completionist_hours", "completionist_hours_type",
                "playtime_category", "playtime_hours",
            ):
                if field in playtime_row:
                    playtime_data.setdefault(field, playtime_row[field])
            source = {"file": playtime_path.name, "row": playtime_row_index, "kind": "explicit_dlc_playtime"}
            if source not in record_sources:
                record_sources.append(source)

        # The local metadata row already carries the explicit DLC marker. Do not
        # infer parent-game relationships where the source has none.
        record.setdefault("base_game_id", None)
        record.setdefault("base_game_name", None)
        record.setdefault("requires_base_game", None)
        imported += 1

    index["record_count"] = len(records)
    index["updated_at"] = index.get("updated_at") or metadata.get("updated_at")
    index["recovery"] = {
        "source": "SellAuth recovered local metadata and playtime",
        "explicit_dlc_rows_imported": imported,
        "policy": "Only explicit is_dlc=true flags are classified; no parent-game relationship is fabricated.",
    }
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index["recovery"]


def import_theme_locales(
    theme_dir: Path,
    editorial_dir: Path,
    recovery_files: dict[str, bytes] | None = None,
) -> dict:
    """Import original UI locale JSON first, then fall back to the live theme."""
    source_dir = theme_dir / "locales"
    target_dir = editorial_dir / "locales"
    required = {"lt.json", "en.json", "de.json"}
    recovery_files = recovery_files or {}
    recovered_names = {
        path.removeprefix("locales/")
        for path in recovery_files
        if path.startswith("locales/")
    }
    source_names = {path.name for path in source_dir.glob("*.json")} if source_dir.is_dir() else set()
    available = recovered_names | source_names
    missing = required - available
    if missing:
        raise SystemExit("Required interface locale files are missing: " + ", ".join(sorted(missing)))
    target_dir.mkdir(parents=True, exist_ok=True)

    imported, retained, manifest = [], [], {}
    for name in sorted(available):
        target = target_dir / name
        archived = recovery_files.get(f"locales/{name}")
        source = source_dir / name
        if not target.exists():
            if archived is not None:
                target.write_bytes(archived)
                imported.append(name)
            elif source.is_file():
                shutil.copy2(source, target)
                imported.append(name)
            else:
                continue
        else:
            retained.append(name)

        current = target
        try:
            payload = json.loads(current.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(f"Locale file is invalid JSON: {name}: {exc}") from exc
        manifest[name] = {
            "sha256": sha256(current),
            "bytes": current.stat().st_size,
            "keys": len(payload) if isinstance(payload, dict) else None,
            "origin": (
                "original theme recovery ZIP" if archived is not None and name in imported
                else "SellAuth theme bootstrap" if name in imported
                else "Git local editorial store"
            ),
        }
    return {
        "imported": imported,
        "retained_existing": retained,
        "files": manifest,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme-dir", required=True, type=Path)
    parser.add_argument("--output", default=Path("data/editorial"), type=Path)
    parser.add_argument(
        "--recovery-archive",
        default=Path("data/editorial/subli-original-editorial-recovery.zip"),
        type=Path,
        help="Verified original-theme data ZIP; when present it takes precedence over a reduced live-theme copy.",
    )
    args = parser.parse_args()

    recovery_files = load_recovery_archive(args.recovery_archive)
    source_dir = args.theme_dir / "assets"
    if not (args.theme_dir / "layouts" / "master.njk").is_file():
        raise SystemExit(f"SellAuth theme has not been pulled completely: {args.theme_dir}")

    args.output.mkdir(parents=True, exist_ok=True)
    imported, retained, missing = [], [], []
    manifest = {}

    for name in KNOWN_ASSETS:
        source = source_dir / name
        target = args.output / name
        archived = recovery_files.get(f"assets/{name}")
        if not target.exists():
            if archived is not None:
                target.write_bytes(archived)
                imported.append(name)
            elif source.is_file():
                shutil.copy2(source, target)
                imported.append(name)
            else:
                missing.append(name)
                continue
        elif not source.is_file() and archived is None:
            missing.append(name)
            continue

        if name == "xbox-catalogue-dlc-index.json" and source.is_file():
            # DLC is an additive registry. Merge missing records from the live
            # theme into Git without replacing manually edited Git-owned rows.
            source_payload = json.loads(source.read_text(encoding="utf-8"))
            target_payload = json.loads(target.read_text(encoding="utf-8"))
            existing = target_payload.setdefault("records", [])
            known = {
                str(row.get("canonical_content_id"))
                for row in existing if isinstance(row, dict) and row.get("canonical_content_id")
            }
            added = [
                row for row in source_payload.get("records", [])
                if isinstance(row, dict)
                and row.get("canonical_content_id")
                and str(row["canonical_content_id"]) not in known
            ]
            if added:
                existing.extend(added)
                target_payload["record_count"] = len(existing)
                target_payload["updated_at"] = source_payload.get("updated_at") or target_payload.get("updated_at")
                target.write_text(json.dumps(target_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                imported.append(name + " (merged additions)")
            else:
                retained.append(name)
        else:
            retained.append(name)

        current = target if target.exists() else source
        if name in MINIMUM_GAME_COUNTS and current.suffix.lower() == ".json":
            try:
                payload = json.loads(current.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise SystemExit(f"Editorial asset is not valid JSON: {name}: {exc}") from exc
            actual_count = payload_count(payload)
            minimum_count = MINIMUM_GAME_COUNTS[name]
            if actual_count < minimum_count:
                if not recovery_files:
                    raise SystemExit(
                        f"Live SellAuth theme is missing recovered local data: {name} has "
                        f"{actual_count}, expected at least {minimum_count}. "
                        "Upload subli-original-editorial-recovery.zip to "
                        "data/editorial/ and rerun the workflow. The live theme was not changed."
                    )
                raise SystemExit(
                    f"Git-owned editorial asset is shorter than its recovered baseline: "
                    f"{name} has {actual_count}, expected at least {minimum_count}. "
                    "The original recovery ZIP cannot overwrite an existing local file. "
                    "Review the Git file manually before publishing."
                )
        manifest[name] = {
            "sha256": sha256(current),
            "bytes": current.stat().st_size,
            "origin": (
                "original theme recovery ZIP" if archived is not None and name in imported
                else "SellAuth theme bootstrap" if name in imported
                else "Git local editorial store"
            ),
        }

    absent_required = REQUIRED.intersection(missing)
    if absent_required:
        raise SystemExit(
            "Required local enrichment assets are missing from the pulled theme: "
            + ", ".join(sorted(absent_required))
            + ". Refusing to publish a reduced local catalogue."
        )

    dlc_recovery = merge_recovered_dlc_assets(args.output)
    locale_import = import_theme_locales(args.theme_dir, args.output, recovery_files)

    manifest_path = args.output / "import-manifest.json"
    if not manifest_path.exists():
        manifest_path.write_text(
            json.dumps({
                "schema_version": 1,
                "policy": "Import once; repository copies are authoritative afterwards.",
                "assets": manifest,
                "dlc_recovery": dlc_recovery,
                "locales": locale_import,
                "missing_optional_assets": sorted(set(missing) - REQUIRED),
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(json.dumps({
        "imported": imported,
        "retained_existing": retained,
        "missing_optional": sorted(set(missing) - REQUIRED),
        "recovery_archive_used": bool(recovery_files),
        "recovery_files_loaded": len(recovery_files),
        "locales": locale_import,
        "editorial_directory": str(args.output),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
