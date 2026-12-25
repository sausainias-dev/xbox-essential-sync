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
from microsoft_compat import build_added_dates_index, build_catalog, build_dlc_feed, build_upcoming_feed, title_key
from local_catalogue import (
    apply_manual_enrichment,
    build_manual_editorial_outputs,
    filter_dlc_from_upcoming,
    merge_local_catalogue,
    save_local_database,
    build_active_dlc_catalogue,
    validate_dlc_catalogue,
    validate_local_database,
    validate_storefront_catalogue,
)

ROOT = Path(__file__).resolve().parent
CATALOG_PATH = ROOT / "xbox-essential.json"
UPCOMING_JSON_PATH = ROOT / "upcoming-game-pass-games.json"
UPCOMING_HTML_PATH = ROOT / "upcoming-game-pass-games.html"
ADDED_DATES_PATH = ROOT / "xbox-essential-added-dates.json"
DLC_CATALOG_PATH = ROOT / "xbox-essential-dlc.json"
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


def validate_outputs(snapshot: dict, catalog: dict, upcoming: dict, dlc_feed: dict | None = None) -> dict:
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
        for field in ("genres", "game_modes", "game_style", "platforms", "screenshot_urls", "trailer_urls"):
            if not isinstance(game.get(field, []), list):
                raise RuntimeError(f"{field} must be an array for {name}.")
        for field in ("cover_url", "poster_url", "tile_url", "hero_url", "titled_hero_url"):
            value = game.get(field)
            if value:
                parsed_image = urlparse(str(value))
                if parsed_image.scheme != "https" or not parsed_image.netloc:
                    raise RuntimeError(f"{field} must be an HTTPS URL for {name}.")
        for field in ("screenshot_urls", "trailer_urls"):
            for media_url in game.get(field, []):
                parsed_media = urlparse(str(media_url))
                if parsed_media.scheme != "https" or not parsed_media.netloc:
                    raise RuntimeError(f"{field} contains a non-HTTPS URL for {name}.")
        size_bytes = game.get("size_bytes")
        if size_bytes is not None and (
            isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0
        ):
            raise RuntimeError(f"size_bytes must be a non-negative integer for {name}.")
        if game.get("content_rating") is not None and not isinstance(
            game.get("content_rating"), (dict, list, str, int, float)
        ):
            raise RuntimeError(f"content_rating must preserve Microsoft's raw value for {name}.")
        for field in ("plan_added_dates", "plan_added_date_sources", "plan_added_date_precision", "plan_added_date_platforms"):
            if not isinstance(game.get(field, {}), dict):
                raise RuntimeError(f"{field} must be an object for {name}.")

    if len(urls) != len(set(urls)):
        raise RuntimeError("Converted catalogue contains duplicate Microsoft Store URLs.")
    if len(normalized_titles) != len(set(normalized_titles)):
        raise RuntimeError("Converted catalogue contains duplicate normalized game titles.")
    if any(not key for key in normalized_titles):
        raise RuntimeError("Converted catalogue contains an empty normalized title.")

    dlc_feed = dlc_feed if isinstance(dlc_feed, dict) else build_dlc_feed(snapshot)
    durable_source = snapshot.get("durable_products", [])
    dlc_rows = dlc_feed.get("products", [])
    if not isinstance(durable_source, list) or not isinstance(dlc_rows, list):
        raise RuntimeError("Microsoft Durable DLC source/output must be arrays.")
    source_dlc_ids = [str(row.get("product_id") or "").strip().upper()
                      for row in durable_source if isinstance(row, dict)]
    output_dlc_ids = [str(row.get("product_id") or "").strip().upper()
                      for row in dlc_rows if isinstance(row, dict)]
    if (
        len(source_dlc_ids) != len(durable_source)
        or len(output_dlc_ids) != len(dlc_rows)
        or len(source_dlc_ids) != len(set(source_dlc_ids))
        or set(source_dlc_ids) != set(output_dlc_ids)
    ):
        raise RuntimeError("Microsoft Durable product IDs do not reconcile with the DLC feed.")
    raw_membership = {
        str(product_id).strip().upper(): plans
        for product_id, plans in (snapshot.get("raw_membership") or {}).items()
    }
    for item in dlc_rows:
        name = str(item.get("name") or item.get("product_id") or "unknown DLC")
        pid = str(item.get("product_id") or "").strip().upper()
        plans = item.get("plans")
        if item.get("product_type") != "Durable" or item.get("is_game") is not False or item.get("is_dlc") is not True:
            raise RuntimeError(f"Microsoft DLC classification is invalid for {name}.")
        if (
            not isinstance(plans, list)
            or not plans
            or not set(plans).issubset({"essential", "pc", "premium", "ultimate"})
        ):
            raise RuntimeError(f"Microsoft Durable product is not in an active Game Pass plan: {name}.")
        if not set(plans).issubset(set(raw_membership.get(pid, []))):
            raise RuntimeError(f"Microsoft Durable product plan membership does not reconcile for {name}.")
        parsed_dlc_url = urlparse(str(item.get("url") or ""))
        if parsed_dlc_url.scheme != "https" or parsed_dlc_url.hostname != "www.xbox.com":
            raise RuntimeError(f"Microsoft Durable product has a non-Microsoft Store URL: {name}.")
        parent_id = item.get("base_game_product_id")
        if parent_id:
            parent = (snapshot.get("raw_products") or {}).get(str(parent_id).upper())
            parent_url = urlparse(str(item.get("base_game_url") or ""))
            if (
                not isinstance(parent, dict)
                or str(parent.get("ProductType") or "").strip().casefold() != "game"
                or str(parent_id).upper() == pid
                or item.get("base_game_link_status") != "resolved"
                or not item.get("base_game_name")
                or parent_url.scheme != "https"
                or parent_url.hostname != "www.xbox.com"
            ):
                raise RuntimeError(f"Microsoft DLC parent relationship is not validated for {name}.")
        elif (
            item.get("base_game_link_status") != "unresolved"
            or item.get("base_game_name") is not None
            or item.get("base_game_url") is not None
        ):
            raise RuntimeError(f"Unverified DLC parent relationship was unexpectedly populated for {name}.")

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
        for field in (
            "description", "cover_url", "screenshot_urls", "genres",
            "hero_url", "titled_hero_url", "trailer_urls", "size_bytes", "content_rating",
        )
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
        "durable_dlc_count": len(dlc_rows),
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

    previous_catalog = load_previous_catalog()
    snapshot = MicrosoftCatalog(args.market, args.language).snapshot()
    upcoming = build_upcoming_feed(snapshot, previous_catalog)
    source_catalog = build_catalog(snapshot, previous_catalog, upcoming)
    source_dlc_feed = build_dlc_feed(snapshot)

    # First validate the complete upstream snapshot before any local mutation.
    # This still checks the exact Microsoft plan counts and source consistency.
    summary = validate_outputs(snapshot, source_catalog, upcoming, source_dlc_feed)

    # The persistent local database is the source of truth for all data that
    # Microsoft does not own. Sync updates only explicit Microsoft fields;
    # previously known games are retained as unavailable records, never deleted.
    catalog, local_db = merge_local_catalogue(
        source_catalog,
        previous_catalog,
        non_game_products=snapshot.get("product_type_excluded_sample"),
        excluded_count=snapshot.get("product_type_excluded_count"),
        persist=False,
        fresh_dlc_products=source_dlc_feed.get("products", []),
    )
    manual_summary = apply_manual_enrichment(catalog, local_db)
    manual_editorial_outputs = build_manual_editorial_outputs(local_db)
    upcoming = filter_dlc_from_upcoming(upcoming, local_db)
    dlc_catalogue = build_active_dlc_catalogue(local_db, snapshot.get("updated_at"))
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
    summary["dlc_catalogue"] = validate_dlc_catalogue(dlc_catalogue, local_db)
    summary["manual_enrichment"] = manual_summary
    summary["local_database"] = validate_local_database(local_db)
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
        (DLC_CATALOG_PATH, _json_text(dlc_catalogue)),
        (UPCOMING_HTML_PATH, render_upcoming_html(upcoming)),
        *manual_editorial_outputs.items(),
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
