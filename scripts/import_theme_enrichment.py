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

REQUIRED = {
    "xbox-catalogue-local-metadata.json",
    "xbox-catalogue-playtime.json",
    "xbox-catalogue-fallback.json",
    "xbox-game-pass-ultimate-lt-catalog.json",
    "xbox-game-pass-ultimate-lt-descriptions.json",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme-dir", required=True, type=Path)
    parser.add_argument("--output", default=Path("data/editorial"), type=Path)
    args = parser.parse_args()

    source_dir = args.theme_dir / "assets"
    if not (args.theme_dir / "layouts" / "master.njk").is_file():
        raise SystemExit(f"SellAuth theme has not been pulled completely: {args.theme_dir}")

    args.output.mkdir(parents=True, exist_ok=True)
    imported, retained, missing = [], [], []
    manifest = {}

    for name in KNOWN_ASSETS:
        source = source_dir / name
        target = args.output / name
        if not source.is_file():
            missing.append(name)
            continue

        if not target.exists():
            shutil.copy2(source, target)
            imported.append(name)
        elif name == "xbox-catalogue-dlc-index.json":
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
                target.write_text(json.dumps(target_payload, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
                imported.append(name + " (merged additions)")
            else:
                retained.append(name)
        else:
            retained.append(name)

        current = target if target.exists() else source
        manifest[name] = {
            "sha256": sha256(current),
            "bytes": current.stat().st_size,
            "origin": "SellAuth theme bootstrap" if name in imported else "Git local editorial store",
        }

    absent_required = REQUIRED.intersection(missing)
    if absent_required:
        raise SystemExit(
            "Required local enrichment assets are missing from the pulled theme: "
            + ", ".join(sorted(absent_required))
            + ". Refusing to publish a reduced local catalogue."
        )

    manifest_path = args.output / "import-manifest.json"
    if not manifest_path.exists():
        manifest_path.write_text(
            json.dumps({
                "schema_version": 1,
                "policy": "Import once; repository copies are authoritative afterwards.",
                "assets": manifest,
                "missing_optional_assets": sorted(set(missing) - REQUIRED),
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(json.dumps({
        "imported": imported,
        "retained_existing": retained,
        "missing_optional": sorted(set(missing) - REQUIRED),
        "editorial_directory": str(args.output),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
