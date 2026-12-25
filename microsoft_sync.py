#!/usr/bin/env python3
"""Build and validate Subli.one's production catalogue from Microsoft's public API."""
# Local-first architecture: Microsoft is a server-side membership source only.
from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from catalogue_helpers import PLAN_ORDER, render_upcoming_html
from microsoft_catalog import MicrosoftCatalog, _related_product_ids
from microsoft_compat import (
    build_added_dates_index, build_catalog, build_upcoming_feed, title_key,
    _all_images, _content_rating, _image, _screenshots, _size_bytes, _trailers,
)
from local_catalogue import (
    apply_specialized_editorial_data,
    filter_dlc_from_upcoming,
    load_local_database,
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
GAMEPASS_DLC_PATH = ROOT / "data" / "editorial" / "xbox-catalogue-gamepass-dlc.json"
SOURCE_NAME = "Microsoft Xbox Game Pass public catalog"
LEGACY_HOST = "gamescriptions.com"


def _count_plan_rows(games: list[dict]) -> dict[str, int]:
    return {
        plan: sum(plan in (game.get("plans") or []) for game in games)
        for plan in PLAN_ORDER
    }


def validate_outputs(snapshot: dict, catalog: dict, upcoming: dict) -> dict:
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

    catalogue_by_pid = {
        str(game.get("product_id") or "").strip().upper(): game for game in games
    }
    source_products = snapshot.get("products") or {}
    product_to_canonical = snapshot.get("product_to_canonical") or {}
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
        for field in ("genres", "game_modes", "game_style", "platforms", "related_games"):
            if not isinstance(game.get(field, []), list):
                raise RuntimeError(f"{field} must be an array for {name}.")
        source_product = source_products.get(str(game.get("product_id") or "").strip().upper())
        expected_related = set()
        if isinstance(source_product, dict):
            for related_id in _related_product_ids(source_product):
                canonical_id = str(product_to_canonical.get(related_id, related_id) or "").strip().upper()
                if canonical_id and canonical_id != str(game.get("product_id") or "").strip().upper() and canonical_id in catalogue_by_pid:
                    expected_related.add(canonical_id)
        actual_related = set()
        for relation in game.get("related_games", []):
            if not isinstance(relation, dict):
                raise RuntimeError(f"Related-game row is invalid for {name}.")
            related_id = str(relation.get("product_id") or "").strip().upper()
            if (
                not related_id
                or related_id == str(game.get("product_id") or "").strip().upper()
                or related_id in actual_related
                or related_id not in catalogue_by_pid
                or relation.get("name") != catalogue_by_pid[related_id].get("name")
            ):
                raise RuntimeError(f"Related-game Product ID does not reconcile with Microsoft for {name}.")
            relation_url = urlparse(str(relation.get("url") or ""))
            if relation_url.scheme != "https" or relation_url.hostname != "www.xbox.com":
                raise RuntimeError(f"Related-game Store URL is invalid for {name}.")
            actual_related.add(related_id)
        if actual_related != expected_related:
            raise RuntimeError(f"Related-game Product IDs differ from Microsoft's explicit relationships for {name}.")
        for field in ("plan_added_dates", "plan_added_date_sources", "plan_added_date_precision", "plan_added_date_platforms"):
            if not isinstance(game.get(field, {}), dict):
                raise RuntimeError(f"{field} must be an object for {name}.")

    if len(urls) != len(set(urls)):
        raise RuntimeError("Converted catalogue contains duplicate Microsoft Store URLs.")
    if len(normalized_titles) != len(set(normalized_titles)):
        raise RuntimeError("Converted catalogue contains duplicate normalized game titles.")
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

    return {
        "game_count": len(games),
        "service_counts": actual_counts,
        "upcoming_count": len(upcoming_games),
        "metadata_coverage": coverage,
    }


def validate_microsoft_field_flow(snapshot: dict, catalogue: dict, local_db: dict) -> dict:
    """Fail closed if Microsoft-owned fields disappear in mapping or local persistence."""
    products = snapshot.get("products")
    if not isinstance(products, dict):
        raise RuntimeError("Microsoft product hydration is missing from the validated snapshot.")
    local_games = local_db.get("games")
    if not isinstance(local_games, dict):
        raise RuntimeError("Local DB games collection is invalid during Microsoft field-flow validation.")

    records_by_pid = {}
    for key, record in local_games.items():
        if not isinstance(record, dict):
            continue
        data = record.get("data") if isinstance(record.get("data"), dict) else {}
        pid = str(record.get("product_id") or data.get("product_id") or key).strip().upper()
        if pid:
            records_by_pid[pid] = data

    fields = (
        "cover_url", "image_hero_url", "image_titled_hero_url", "images",
        "screenshot_urls", "trailers", "microsoft_trailers_raw", "approximate_size_bytes",
        "content_rating", "content_rating_system", "content_rating_value",
        "content_rating_age", "microsoft_product_type", "related_games",
    )
    checked = 0
    nonempty_source_fields = {field: 0 for field in fields}
    for game in catalogue.get("games", []):
        pid = str(game.get("product_id") or "").strip().upper()
        product = products.get(pid)
        local = records_by_pid.get(pid)
        if not pid or not isinstance(product, dict) or not isinstance(local, dict):
            raise RuntimeError(f"Cannot trace Microsoft game {game.get('name')!r} into its local DB record.")
        expected_rating = _content_rating(product)
        expected = {
            "cover_url": _image(product, "Image_Poster", "Image_Tile"),
            "image_hero_url": _image(product, "Image_Hero"),
            "image_titled_hero_url": _image(product, "Image_TitledHero"),
            "images": _all_images(product),
            "screenshot_urls": _screenshots(product),
            "trailers": _trailers(product),
            "microsoft_trailers_raw": copy.deepcopy(product.get("Trailers") or []),
            "approximate_size_bytes": _size_bytes(product),
            "content_rating": expected_rating[0],
            "content_rating_system": expected_rating[1],
            "content_rating_value": expected_rating[2],
            "content_rating_age": expected_rating[3],
            "microsoft_product_type": str(product.get("ProductType") or "Game"),
            "related_games": copy.deepcopy(game.get("related_games") or []),
        }
        for field in fields:
            value = expected[field]
            if value not in (None, "", [], {}):
                nonempty_source_fields[field] += 1
            if game.get(field) != value:
                raise RuntimeError(
                    f"Microsoft-to-catalogue mapping lost or changed {field} for {game.get('name')!r}."
                )
            if local.get(field) != value:
                raise RuntimeError(
                    f"Microsoft-to-local-DB persistence lost or changed {field} for {game.get('name')!r}."
                )
        checked += 1

    source_dlc = snapshot.get("gamepass_dlc", [])
    published_dlc = catalogue.get("gamepass_dlc", [])
    if not isinstance(source_dlc, list) or not isinstance(published_dlc, list):
        raise RuntimeError("Microsoft Game Pass DLC is not represented as an array.")
    source_ids = {str(item.get("product_id") or "").strip().upper() for item in source_dlc}
    published_ids = {str(item.get("product_id") or "").strip().upper() for item in published_dlc}
    if "" in source_ids or source_ids != published_ids:
        raise RuntimeError("Microsoft-listed Game Pass DLC IDs differ from the final catalogue.")
    active_dlc = {
        str(record.get("product_id") or "").strip().upper()
        for record in (local_db.get("dlc") or {}).values()
        if isinstance(record, dict) and (record.get("availability") or {}).get("is_current") is True
    }
    if source_ids != active_dlc:
        raise RuntimeError("Microsoft Game Pass DLC IDs differ from active local DB DLC records.")

    return {
        "microsoft_game_rows_checked": checked,
        "microsoft_fields_checked": list(fields),
        "nonempty_source_field_coverage": nonempty_source_fields,
        "gamepass_dlc_rows_checked": len(source_dlc),
        "gamepass_dlc_local_records_reconciled": len(active_dlc),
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

    # The durable local DB is the only persistence source. The generated
    # storefront JSON is an output, never a bootstrap or backup dependency.
    local_db_seed = load_local_database()
    snapshot = MicrosoftCatalog(args.market, args.language).snapshot()
    upcoming = build_upcoming_feed(snapshot)
    source_catalog = build_catalog(snapshot, upcoming_feed=upcoming)

    # First validate the complete upstream snapshot before any local mutation.
    summary = validate_outputs(snapshot, source_catalog, upcoming)

    catalog, local_db = merge_local_catalogue(
        source_catalog,
        non_game_products=snapshot.get("product_type_excluded_sample"),
        excluded_count=snapshot.get("product_type_excluded_count"),
        persist=False,
        local_database=local_db_seed,
    )
    specialized_summary = apply_specialized_editorial_data(catalog, local_db)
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

    summary["storefront"] = validate_storefront_catalogue(catalog)
    summary["specialized_editorial"] = specialized_summary
    summary["local_database"] = validate_local_database(local_db)
    summary["microsoft_field_flow"] = validate_microsoft_field_flow(snapshot, catalog, local_db)
    added_dates = build_added_dates_index(catalog)
    gamepass_dlc_payload = {
        "source": SOURCE_NAME,
        "updated_at": catalog.get("updated_at"),
        "count": len(catalog.get("gamepass_dlc", [])),
        "games": catalog.get("gamepass_dlc", []),
    }

    print("Microsoft catalogue validated.")
    print(json.dumps({
        "market": snapshot.get("market"),
        "language": snapshot.get("language"),
        "updated_at": snapshot.get("updated_at"),
        **summary,
        "added_date_entries": len(added_dates.get("games", {})),
        "gamepass_dlc_entries": gamepass_dlc_payload["count"],
        "specialized_editorial_sources": len(specialized_summary.get("sources", {})),
    }, ensure_ascii=False, indent=2))

    if args.check:
        print("Check mode: no production files were changed.")
        return

    outputs = (
        (CATALOG_PATH, _json_text(catalog)),
        (UPCOMING_JSON_PATH, _json_text(upcoming)),
        (ADDED_DATES_PATH, _json_text(added_dates)),
        (GAMEPASS_DLC_PATH, _json_text(gamepass_dlc_payload)),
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
