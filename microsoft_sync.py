#!/usr/bin/env python3
"""Build and validate Subli.one's production catalogue from Microsoft's public API."""
# Local-first architecture: Microsoft is a server-side membership source only.
from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from catalogue_helpers import PLAN_ORDER, render_upcoming_html
from microsoft_catalog import MicrosoftCatalog
from microsoft_compat import (
    _image, _screenshots, build_added_dates_index, build_catalog,
    build_dlc_catalog, build_upcoming_feed, title_key,
)
from local_catalogue import (
    apply_specialized_catalogue_sources,
    filter_dlc_from_upcoming,
    load_existing_local_database,
    merge_local_catalogue,
    save_local_database,
    validate_local_database,
    validate_storefront_catalogue,
)

ROOT = Path(__file__).resolve().parent
CATALOG_PATH = ROOT / "xbox-essential.json"
UPCOMING_JSON_PATH = ROOT / "upcoming-game-pass-games.json"
UPCOMING_HTML_PATH = ROOT / "upcoming-game-pass-games.html"
ADDED_DATES_PATH = ROOT / "xbox-essential-added-dates.json"
SOURCE_NAME = "Microsoft Xbox Game Pass public catalog"
LEGACY_HOST = "gamescriptions.com"


def load_previous_catalog() -> dict:
    if not CATALOG_PATH.exists():
        raise RuntimeError(
            "The previous published catalogue is missing. Refusing to publish without a metadata cache."
        )
    try:
        payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot read the previous published catalogue: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("games"), list):
        raise RuntimeError("The previous catalogue does not match the expected site schema.")
    return payload


def _count_plan_rows(games: list[dict]) -> dict[str, int]:
    return {
        plan: sum(plan in (game.get("plans") or []) for game in games)
        for plan in PLAN_ORDER
    }


def validate_outputs(snapshot: dict, catalog: dict, upcoming: dict, dlc_catalog: list[dict] | None = None) -> dict:
    """Fail closed on partial, inconsistent, duplicated or legacy-linked output."""
    if snapshot.get("source") != SOURCE_NAME or catalog.get("source") != SOURCE_NAME:
        raise RuntimeError("The Microsoft source identity is missing or inconsistent.")

    source_games = snapshot.get("games")
    games = catalog.get("games")
    if not isinstance(source_games, list) or not source_games:
        raise RuntimeError("Microsoft returned an empty game catalogue.")
    if not isinstance(games, list) or len(games) != len(source_games):
        raise RuntimeError("Converted catalogue size differs from the Microsoft source.")

    expected_counts = snapshot.get("service_counts")
    actual_counts = catalog.get("service_counts")
    if not isinstance(expected_counts, dict) or actual_counts != expected_counts:
        raise RuntimeError(f"Plan counts differ from Microsoft's source: {actual_counts!r} != {expected_counts!r}")
    if _count_plan_rows(games) != expected_counts:
        raise RuntimeError("Plan membership totals do not reconcile with the converted catalogue.")

    ids = [str(game.get("product_id", "")).strip() for game in source_games]
    if any(not value for value in ids) or len(ids) != len(set(ids)):
        raise RuntimeError("Microsoft source contains missing or duplicate canonical product IDs.")

    urls = []
    normalized_titles = []
    for game in games:
        name = str(game.get("name") or "").strip()
        plans = game.get("plans")
        if not name or not isinstance(plans, list) or not plans or not set(plans).issubset(PLAN_ORDER):
            raise RuntimeError(f"Invalid game identity or plan membership: {game!r}")
        if not set(game.get("new_plans") or []).issubset(plans):
            raise RuntimeError(f"New-release flags exceed plan membership for {name}.")
        if not set(game.get("leaving_plans") or []).issubset(plans):
            raise RuntimeError(f"Leaving-soon flags exceed plan membership for {name}.")
        if bool(game.get("new")) != bool(game.get("new_plans")):
            raise RuntimeError(f"Derived new flag is inconsistent for {name}.")
        if bool(game.get("leaving")) != bool(game.get("leaving_plans")):
            raise RuntimeError(f"Derived leaving flag is inconsistent for {name}.")
        url = str(game.get("url") or "")
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "www.xbox.com":
            raise RuntimeError(f"Non-Microsoft game URL found for {name}: {url}")
        urls.append(url)
        normalized_titles.append(title_key(name))
        for field in ("genres", "game_modes", "game_style", "platforms"):
            if not isinstance(game.get(field, []), list):
                raise RuntimeError(f"{field} must be an array for {name}.")
        for field in ("plan_added_dates", "plan_added_date_sources", "plan_added_date_precision", "plan_added_date_platforms"):
            if not isinstance(game.get(field, {}), dict):
                raise RuntimeError(f"{field} must be an object for {name}.")

    if len(urls) != len(set(urls)):
        raise RuntimeError("Converted catalogue contains duplicate Microsoft Store URLs.")
    if len(normalized_titles) != len(set(normalized_titles)):
        raise RuntimeError("Converted catalogue contains duplicate normalized game titles.")

    # Verify lossless propagation of every populated Microsoft-owned media/fact
    # field. Optional source gaps remain optional; populated source values may
    # never silently disappear between hydration and the generated catalogue.
    products = snapshot.get("products") or {}
    for source_game in source_games:
        pid = str(source_game.get("product_id") or "").upper()
        product = products.get(pid) or products.get(pid.lower())
        converted = next((row for row in games if str(row.get("product_id") or "").upper() == pid), None)
        if not isinstance(product, dict) or not isinstance(converted, dict):
            raise RuntimeError(f"Microsoft product {pid} is missing from the converted product mapping.")
        parity = {
            "approximate_size_in_bytes": product.get("ApproximateSizeInBytes"),
            "content_rating": product.get("ContentRating"),
            "trailers": product.get("Trailers") if isinstance(product.get("Trailers"), list) else [],
            "screenshot_urls": _screenshots(product),
            "hero_url": _image(product, "Image_Hero"),
            "titled_hero_url": _image(product, "Image_TitledHero"),
            "cover_url": _image(product, "Image_Poster", "Image_Tile"),
        }
        for field, expected in parity.items():
            if expected not in (None, "", [], {}) and converted.get(field) != expected:
                raise RuntimeError(f"Microsoft field {field} was not preserved for {converted.get('name')}.")
        if product.get("ProductDescriptionShort") or product.get("ProductDescription"):
            if not converted.get("description"):
                raise RuntimeError(f"Microsoft description was lost for {converted.get('name')}.")
    if any(not key for key in normalized_titles):
        raise RuntimeError("Converted catalogue contains an empty normalized title.")

    upcoming_games = upcoming.get("games")
    if upcoming.get("source") != SOURCE_NAME or not isinstance(upcoming_games, list):
        raise RuntimeError("Upcoming games feed is not Microsoft-backed.")
    if upcoming.get("count") != len(upcoming_games):
        raise RuntimeError("Upcoming games count does not match the payload.")
    upcoming_keys = [title_key(str(game.get("name", ""))) for game in upcoming_games]
    if any(not key for key in upcoming_keys) or len(upcoming_keys) != len(set(upcoming_keys)):
        raise RuntimeError("Upcoming games contain empty or duplicate titles.")

    # Ensure no legacy provider URLs or provenance survive in the production data.
    for field in ("source", "source_pages"):
        if LEGACY_HOST in json.dumps(catalog.get(field, ""), ensure_ascii=False).lower():
            raise RuntimeError("Legacy source reference remains in catalogue provenance.")
    for game in games:
        for field in ("url", "plan_added_date_sources"):
            if LEGACY_HOST in json.dumps(game.get(field, ""), ensure_ascii=False).lower():
                raise RuntimeError(f"Legacy source reference remains in {field} for {game.get('name')}.")

    coverage = {
        field: sum(bool(game.get(field)) for game in games)
        for field in ("description", "cover_url", "screenshot_urls", "genres")
    }
    minimums = {
        "description": 0.90,
        "cover_url": 0.90,
        "screenshot_urls": 0.75,
        "genres": 0.90,
    }
    for field, ratio in minimums.items():
        if coverage[field] / len(games) < ratio:
            raise RuntimeError(
                f"Microsoft catalogue metadata coverage for {field} is too low: "
                f"{coverage[field]}/{len(games)} (minimum {ratio:.0%})."
            )

    dlc_catalog = dlc_catalog or []
    durable_rows = snapshot.get("durable_products", [])
    source_dlc_ids = [str(row.get("product_id") or "").upper() for row in durable_rows]
    converted_dlc_ids = [str(row.get("product_id") or "").upper() for row in dlc_catalog]
    if any(not value for value in source_dlc_ids) or len(source_dlc_ids) != len(set(source_dlc_ids)):
        raise RuntimeError("Microsoft Durable snapshot contains missing or duplicate product IDs.")
    if set(source_dlc_ids) != set(converted_dlc_ids) or len(converted_dlc_ids) != len(set(converted_dlc_ids)):
        raise RuntimeError("The converted DLC feed does not exactly match Microsoft's eligible Durable products.")
    game_ids = {str(row.get("product_id") or "").upper() for row in games}
    if game_ids.intersection(converted_dlc_ids):
        raise RuntimeError("A Microsoft Durable product leaked into the normal game feed.")
    for row in dlc_catalog:
        if row.get("product_type") != "Durable" or not row.get("plans"):
            raise RuntimeError(f"Invalid Game Pass DLC row: {row.get('name')!r}")
        if not set(row["plans"]).issubset({"essential", "pc", "premium", "ultimate"}):
            raise RuntimeError(f"DLC contains a non-Game Pass membership: {row.get('name')!r}")

    return {
        "game_count": len(games),
        "service_counts": actual_counts,
        "upcoming_count": len(upcoming_games),
        "dlc_count": len(dlc_catalog),
        "metadata_coverage": coverage,
    }


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _json_text(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fetch and validate without writing production files.")
    parser.add_argument("--market", default=os.getenv("XBOX_MARKET", "US"))
    parser.add_argument("--language", default=os.getenv("XBOX_LANGUAGE", "en-US"))
    args = parser.parse_args()

    # The canonical database must exist before a sync. A generated storefront
    # file is never accepted as a replacement or recovery source.
    load_existing_local_database()
    snapshot = MicrosoftCatalog(args.market, args.language).snapshot()
    empty_previous = {"games": [], "service_pages": {}, "addition_date_coverage": {}}
    upcoming = build_upcoming_feed(snapshot, empty_previous)
    source_catalog = build_catalog(snapshot, empty_previous, upcoming)
    dlc_catalog = build_dlc_catalog(snapshot)

    # Validate the complete Microsoft snapshot and all game/DLC transformations
    # before touching persistent data.
    summary = validate_outputs(snapshot, source_catalog, upcoming, dlc_catalog)

    # Microsoft-owned fields are refreshed authoritatively. Local domain data
    # is merged afterwards from its dedicated, independently owned JSON files.
    catalog, local_db = merge_local_catalogue(
        source_catalog,
        empty_previous,
        non_game_products=snapshot.get("product_type_excluded_sample"),
        excluded_count=snapshot.get("product_type_excluded_count"),
        persist=False,
        fresh_dlc=dlc_catalog,
    )
    specialized_summary = apply_specialized_catalogue_sources(catalog, local_db)
    upcoming = filter_dlc_from_upcoming(upcoming, local_db)
    ultimate_page = (catalog.get("service_pages") or {}).get("ultimate")
    if isinstance(ultimate_page, dict):
        ultimate_page["upcoming_games"] = upcoming.get("games", [])
        ultimate_page["coming_soon"] = [
            {"name": game.get("name", ""),
             **({"year": game["year"]} if game.get("year") else {}),
             "date_label": game.get("availability_date", "TBD"),
             "date_type": game.get("availability_date_type", "tbd")}
            for game in upcoming.get("games", [])
        ]

    catalog["dlc"] = [
        row for row in catalog.get("dlc", [])
        if isinstance(row, dict) and (row.get("availability") or {}).get("is_current")
    ]
    catalog["dlc_count"] = len(catalog["dlc"])
    summary["storefront"] = validate_storefront_catalogue(catalog)
    summary["specialized_local_sources"] = specialized_summary
    summary["local_database"] = validate_local_database(local_db)
    summary["relationship_hydration"] = snapshot.get("relationship_hydration", {})
    added_dates = build_added_dates_index(catalog)

    print("Microsoft catalogue validated.")
    print(json.dumps({
        "market": snapshot.get("market"),
        "language": snapshot.get("language"),
        "updated_at": snapshot.get("updated_at"),
        **summary,
        "added_date_entries": len(added_dates.get("games", {})),
    }, ensure_ascii=False, indent=2))

    if args.check:
        print("Check mode: no production files were changed.")
        return

    outputs = (
        (CATALOG_PATH, _json_text(catalog)),
        (UPCOMING_JSON_PATH, _json_text(upcoming)),
        (ADDED_DATES_PATH, _json_text(added_dates)),
        (UPCOMING_HTML_PATH, render_upcoming_html(upcoming)),
    )
    changed = []
    for path, content in outputs:
        existing = path.read_text(encoding="utf-8") if path.exists() else None
        if existing == content:
            continue
        _atomic_write(path, content)
        changed.append(path.name)
    # Commit the durable DB only after all rendered outputs have been written.
    save_local_database(local_db)
    print("Updated production outputs: " + (", ".join(changed) if changed else "no changes"))


if __name__ == "__main__":
    main()
