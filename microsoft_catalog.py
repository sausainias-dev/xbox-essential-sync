"""Read the public Microsoft Xbox Game Pass catalog without scraping HTML.

The plan/platform SIGL mapping follows xbox.com's catalog client as mirrored
and documented by DarthSonic/ha-game-pass. Responses are validated strictly.
This module is read-only: it does not write or publish site data.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
import re
import time
import unicodedata

import requests

SIGL_URL = "https://catalog.gamepass.com/sigls/v3"
PRODUCTS_URL = "https://catalog.gamepass.com/products"
DISPLAY_CATALOG_URL = "https://displaycatalog.mp.microsoft.com/v7.0/products"
HYDRATION_REMOTE = "RemoteHighSapphire0"
HYDRATION_MOBILE = "MobileDetailsForConsole"
BATCH_SIZE = 40
TIMEOUT = (10, 45)
MAX_HTTP_ATTEMPTS = 3
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
RETRY_BACKOFF_SECONDS = 0.75
HEADERS = {"User-Agent": "Subli.one-XboxCatalog/1.0", "Accept": "application/json"}

PASS_IDS = {
    "ultimate": "CFQ7TTC0KHS0",
    "pc": "CFQ7TTC0KGQ8",
    "premium": "CFQ7TTC0P85B",
    "essential": "CFQ7TTC0K5DJ",
    "ea_play": "CFQ7TTC0K5DH",
    "ubisoft_classics": "CFQ7TTBZT8K1",
}
PASS_CONSOLE = "CFQ7TTC0K6L8"
PASS_UBISOFT_PC = "CFQ7TTBZT8LN"
PLATFORM_CONTEXT = {"console": "ConsoleGen8;ConsoleGen9", "pc": "pc"}

_ALL_GAMES = "97c6c862-d28a-4907-a3d5-c401f2296a53"
_ALL_GAMES_PC = "609d944c-d395-4c0a-9ea4-e9f39b52c1ad"
_ALL_GAMES_PREMIUM = "09a72c0d-c466-426a-9580-b78955d8173a"
_ALL_GAMES_ESSENTIAL = "34031711-5a70-4196-bab7-45757dc2294e"
_RECENTLY_ADDED = "06323672-b8c8-43cc-b0de-32d5a9834749"
_COMING_CONSOLE = "095bda36-f5cd-43f2-9ee1-0a72f371fb96"
_COMING_PC = "4165f752-d702-49c8-886b-fb57936f6bae"
_COMING_PREMIUM = "f7534504-9c98-45aa-b8e9-95670783bc03"
_LEAVING_CONSOLE = "393f05bf-e596-4ef6-9487-6d4fa0eab987"
_LEAVING_PC = "cc7fc951-d00f-410e-9e02-5e4628e04163"
_POPULAR_CONSOLE = "eab7757c-ff70-45af-bfa6-79d3cfb2bf81"
_POPULAR_PC = "a884932a-f02b-40c8-a903-a008c23b1df1"
_EA_PLAY_CONSOLE = "b8900d09-a491-44cc-916e-32b5acae621b"
_EA_PLAY_PC = "1d33fbb9-b895-4732-a8ca-a55c8b99fa2c"
_UBISOFT = "66ec875c-a391-44f5-9a54-a28bd6f976ce"

# For each subscription and platform, the list context is explicitly recorded.
# A value is (SIGL id, platformContext key, subscription context).
PLAN_LISTS = {
    "ultimate": {
        "console": {
            "catalog": (_ALL_GAMES, "console", "ultimate"),
            "new": (_RECENTLY_ADDED, "console", "ultimate"),
            "coming": (_COMING_CONSOLE, "console", "ultimate"),
            "leaving": (_LEAVING_CONSOLE, "console", "ultimate"),
            "popular": (_POPULAR_CONSOLE, "console", "ultimate"),
        },
        "pc": {
            "catalog": (_ALL_GAMES, "pc", "ultimate"),
            "new": (_RECENTLY_ADDED, "pc", "ultimate"),
            "coming": (_COMING_PC, "pc", "ultimate"),
            "leaving": (_LEAVING_PC, "pc", "pc"),
            "popular": (_POPULAR_PC, "pc", "ultimate"),
        },
    },
    "pc": {
        "pc": {
            "catalog": (_ALL_GAMES_PC, "pc", "pc"),
            "new": (_RECENTLY_ADDED, "pc", "pc"),
            "coming": (_COMING_PC, "pc", "pc"),
            "leaving": (_LEAVING_PC, "pc", "pc"),
            "popular": (_POPULAR_PC, "pc", "pc"),
        },
    },
    "premium": {},
    "essential": {},
}

for _plan, _catalog in (
    ("premium", _ALL_GAMES_PREMIUM),
    ("essential", _ALL_GAMES_ESSENTIAL),
):
    PLAN_LISTS[_plan] = {}
    for _platform, _leaving, _popular in (
        ("console", (_LEAVING_CONSOLE, "console", "ultimate"), (_POPULAR_CONSOLE, "console", "ultimate")),
        ("pc", (_LEAVING_PC, "pc", "pc"), (_POPULAR_PC, "pc", "ultimate")),
    ):
        PLAN_LISTS[_plan][_platform] = {
            "catalog": (_catalog, _platform, _plan),
            "new": (_RECENTLY_ADDED, _platform, _plan),
            "coming": (_COMING_PREMIUM, _platform, _plan),
            "leaving": _leaving,
            "popular": _popular,
        }

SIDE_LISTS = {
    # These are Xbox service filters on Subli.one (README.md). Do not union
    # the PC-side lists here: PC support is game metadata, not Xbox membership.
    "ea_play": {
        "ultimate": (_EA_PLAY_CONSOLE, "console", "ultimate"),
    },
    "ubisoft_classics": {
        "ultimate": (_UBISOFT, "console", "ultimate"),
    },
}
PLAN_ORDER = ("essential", "pc", "premium", "ultimate", "ea_play", "ubisoft_classics")
GAME_PASS_PLANS = ("essential", "pc", "premium", "ultimate")


def filter_game_products(
    products: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Exclude products Microsoft explicitly marks as non-game; retain unknown types."""
    excluded = {
        product_id: str(product["ProductType"])
        for product_id, product in products.items()
        if isinstance(product.get("ProductType"), str)
        and product["ProductType"].strip()
        and product["ProductType"] != "Game"
    }
    included = {
        product_id: product
        for product_id, product in products.items()
        if product_id not in excluded
    }
    return included, excluded


def active_game_pass_durable_products(
    raw_products: dict[str, dict[str, Any]],
    raw_membership: dict[str, list[str]],
    new_ids: dict[str, set[str]] | None = None,
    leaving_ids: dict[str, set[str]] | None = None,
    new_order: dict[str, dict[str, int]] | None = None,
    leaving_order: dict[str, dict[str, int]] | None = None,
) -> list[dict[str, Any]]:
    """Select only Microsoft Durable products currently listed in a Game Pass plan."""
    new_ids = new_ids or {}
    leaving_ids = leaving_ids or {}
    new_order = new_order or {}
    leaving_order = leaving_order or {}
    result = []
    for product_id, product in raw_products.items():
        if not isinstance(product, dict) or str(product.get("ProductType") or "").strip().casefold() != "durable":
            continue
        plans = [
            plan for plan in GAME_PASS_PLANS
            if plan in raw_membership.get(product_id, [])
        ]
        if not plans:
            continue
        result.append({
            "product_id": product_id,
            "name": _product_title(product),
            "plans": plans,
            "new_plans": [plan for plan in plans if product_id in new_ids.get(plan, set())],
            "leaving_plans": [plan for plan in plans if product_id in leaving_ids.get(plan, set())],
            "new_plan_order": {
                plan: new_order[plan][product_id]
                for plan in plans if product_id in new_order.get(plan, {})
            },
            "leaving_plan_order": {
                plan: leaving_order[plan][product_id]
                for plan in plans if product_id in leaving_order.get(plan, {})
            },
        })
    result.sort(key=lambda item: (item["name"].casefold(), item["product_id"]))
    return result


def _normalised_title(value: Any) -> str:
    """Normalize store titles without retaining decomposed trademark suffixes."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"[™®©]", "", value)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _platform_set(product: dict[str, Any]) -> set[str]:
    value = product.get("AvailablePlatforms")
    return {item for item in value if isinstance(item, str)} if isinstance(value, list) else set()


def _safe_title_sku_group(items: list[tuple[str, dict[str, Any]]]) -> bool:
    """Only join same-title SKUs when every product has disjoint platform coverage."""
    platform_sets = [_platform_set(product) for _, product in items]
    if any(not platforms for platforms in platform_sets):
        return False
    for index, platforms in enumerate(platform_sets):
        for other in platform_sets[index + 1:]:
            if platforms & other:
                return False
    return True


def _best_product_record(items: list[tuple[str, dict[str, Any]]]) -> tuple[str, dict[str, Any]]:
    def score(entry):
        product_id, product = entry
        title = _product_title(product)
        suffix = bool(re.search(
            r"(?:\s*\(\s*pc\s*\)|\s+(?:pc|windows(?:\s+\d+)?|xbox one version|xbox series x\|s))$",
            title, re.I,
        ))
        metadata = sum(bool(product.get(key)) for key in (
            "ProductDescriptionShort", "ProductDescription", "DeveloperName",
            "PublisherName", "Image_Poster", "Image_Tile", "Screenshots",
            "LocalizedCategories", "Categories",
        ))
        platform = _platform_set(product)
        console_preference = 0 if platform & {"XboxOne", "XboxSeriesX", "XboxSeriesS"} else 1
        return (int(suffix), -metadata, len(title), console_preference, product_id)
    return min(items, key=score)


def _merge_products(items: list[tuple[str, dict[str, Any]]]) -> tuple[str, dict[str, Any]]:
    """Fuse platform SKUs for one game while retaining original Store IDs."""
    representative_id, representative = _best_product_record(items)
    merged = dict(representative)
    merged["SourceProductIds"] = [product_id for product_id, _ in items]

    # Aggregate platform coverage and categories without introducing duplicates.
    for field in ("AvailablePlatforms", "Categories", "LocalizedCategories"):
        values = []
        for _, product in items:
            for value in product.get(field) or []:
                if isinstance(value, str) and value and value not in values:
                    values.append(value)
        if values:
            merged[field] = values

    # Preserve the richest metadata from any edition/SKU.
    for field in (
        "ProductDescriptionShort", "ProductDescription", "DeveloperName",
        "PublisherName", "Image_Tile", "Image_Poster", "Image_Hero",
        "Image_TitledHero", "ImageTile", "ImagePoster", "ImageHero",
        "ImageTitledHero", "XboxTitleId", "XCloudTitleId",
        "ProductType", "IsEAPlay", "ReviewScore", "ReviewCount",
        "ContentRating", "ApproximateSizeInBytes", "ConsoleComingSoonDate",
        "AllowedPlatforms", "XboxConsoleGenCompatible", "OriginalReleaseDate",
    ):
        candidates = [product.get(field) for _, product in items if product.get(field)]
        if candidates:
            if field == "OriginalReleaseDate":
                parsed = []
                for value in candidates:
                    if not isinstance(value, str):
                        continue
                    try:
                        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                    except ValueError:
                        continue
                    if dt.year < 9990:
                        parsed.append((dt, value))
                if parsed:
                    merged[field] = min(parsed, key=lambda pair: pair[0])[1]
                else:
                    merged[field] = candidates[0]
            elif field in {"ProductDescriptionShort", "ProductDescription"}:
                merged[field] = max(candidates, key=lambda value: len(str(value)))
            else:
                merged[field] = candidates[0]

    screenshots = []
    trailers = []
    videos = []
    for _, product in items:
        for field, target in (
            ("Screenshots", screenshots), ("Trailers", trailers), ("Videos", videos)
        ):
            for entry in product.get(field) or []:
                if isinstance(entry, dict) and entry not in target:
                    target.append(entry)
    if screenshots:
        merged["Screenshots"] = screenshots
    if trailers:
        merged["Trailers"] = trailers
    if videos:
        merged["Videos"] = videos

    # An aggregated game is available for a pass until its latest platform SKU exit.
    pass_metadata: dict[str, dict[str, str]] = {}
    pass_ids = set()
    for _, product in items:
        metadata = product.get("PassMetadataByPassProductId") or {}
        if isinstance(metadata, dict):
            pass_ids.update(metadata.keys())
    for pass_id in pass_ids:
        entry_dates, entry_tba_values, exit_dates = [], [], []
        for _, product in items:
            metadata = product.get("PassMetadataByPassProductId") or {}
            dates = metadata.get(pass_id, {}) if isinstance(metadata, dict) else {}
            if not isinstance(dates, dict):
                continue
            for field, target in (
                ("EntryDateUTC", entry_dates),
                ("ExitDateUTC", exit_dates),
            ):
                value = dates.get(field)
                if not isinstance(value, str):
                    continue
                try:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError:
                    continue
                if parsed.year >= 9990 and field == "EntryDateUTC":
                    entry_tba_values.append(value)
                elif parsed.year < 9990:
                    target.append((parsed, value))
        result = {}
        if entry_dates:
            result["EntryDateUTC"] = min(entry_dates, key=lambda pair: pair[0])[1]
        elif entry_tba_values:
            result["EntryDateUTC"] = entry_tba_values[0]
        if exit_dates:
            result["ExitDateUTC"] = max(exit_dates, key=lambda pair: pair[0])[1]
        if result:
            pass_metadata[pass_id] = result
    if pass_metadata:
        merged["PassMetadataByPassProductId"] = pass_metadata

    # ProductType is the safety boundary between games and non-game store SKUs.
    # If any SKU in a canonical group is a real game, keep the group as a game;
    # if every SKU is known to be a non-game, retain that type so snapshot() filters it.
    product_types = [
        product.get("ProductType")
        for _, product in items
        if isinstance(product.get("ProductType"), str) and product.get("ProductType").strip()
    ]
    if "Game" in product_types:
        merged["ProductType"] = "Game"
    elif product_types:
        merged["ProductType"] = product_types[0]

    merged["IsEAPlay"] = any(bool(product.get("IsEAPlay")) for _, product in items)
    for field in ("AllowedPlatforms", "XboxConsoleGenCompatible"):
        values = []
        for _, product in items:
            for value in product.get(field) or []:
                if isinstance(value, str) and value and value not in values:
                    values.append(value)
        if values:
            merged[field] = values

    return representative_id, merged


def canonicalize_products(products: dict[str, dict[str, Any]]) -> tuple[
    dict[str, dict[str, Any]], dict[str, str], list[list[str]]
]:
    """Group platform SKUs by XboxTitleId or exact title with non-overlapping platforms.

    XCloudTitleId is deliberately not used as an identity key: Microsoft's own
    catalog reuses some XCloud IDs for a base game and its DLC/expansions.
    """
    ids = list(products)
    parent = list(range(len(ids)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first: int, second: int) -> None:
        first_root, second_root = find(first), find(second)
        if first_root != second_root:
            parent[second_root] = first_root

    xbox_groups: dict[str, list[int]] = defaultdict(list)
    title_groups: dict[str, list[int]] = defaultdict(list)
    for index, product_id in enumerate(ids):
        product = products[product_id]
        xbox_title_id = product.get("XboxTitleId")
        if xbox_title_id:
            xbox_groups[str(xbox_title_id)].append(index)
        title = _normalised_title(product.get("ProductTitle") or product.get("StoreTitle"))
        if title:
            title_groups[title].append(index)

    for indices in xbox_groups.values():
        for index in indices[1:]:
            union(indices[0], index)

    safe_title_merges = 0
    for indices in title_groups.values():
        if len(indices) < 2:
            continue
        entries = [(ids[index], products[ids[index]]) for index in indices]
        if _safe_title_sku_group(entries):
            for index in indices[1:]:
                union(indices[0], index)
            safe_title_merges += 1

    groups: dict[int, list[str]] = defaultdict(list)
    for index, product_id in enumerate(ids):
        groups[find(index)].append(product_id)

    canonical_products: dict[str, dict[str, Any]] = {}
    product_to_canonical: dict[str, str] = {}
    identity_groups: list[list[str]] = []
    for product_ids in groups.values():
        entries = [(product_id, products[product_id]) for product_id in product_ids]
        canonical_id, merged = _merge_products(entries)
        canonical_products[canonical_id] = merged
        identity_groups.append(sorted(product_ids))
        for product_id in product_ids:
            product_to_canonical[product_id] = canonical_id

    # Keep a canonical ID stable where possible and make the operation auditable.
    return canonical_products, product_to_canonical, identity_groups




ULTIMATE_EXIT_PASSES = (
    PASS_CONSOLE,
    PASS_IDS["pc"],
    PASS_IDS["ultimate"],
    PASS_IDS["ea_play"],
    PASS_IDS["ubisoft_classics"],
    PASS_UBISOFT_PC,
)


def _parsed_pass_date(value: Any) -> tuple[datetime | None, bool]:
    """Return a real date and whether Microsoft's sentinel means date TBA."""
    if not isinstance(value, str) or not value.strip():
        return None, False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None, False
    if parsed.year >= 9990:
        return None, True
    return parsed, False


def derive_pass_memberships(
    product: dict[str, Any], now: datetime | None = None
) -> dict[str, Any]:
    """Mirror Microsoft's pass-date membership rules used by the HA Game Pass model.

    This deliberately keeps store-list membership separate from plan eligibility:
    PC Game Pass requires both an active/announced PC pass and PC platform support.
    """
    now = now or datetime.now(timezone.utc)
    metadata = product.get("PassMetadataByPassProductId") or {}
    if not isinstance(metadata, dict):
        metadata = {}

    parsed: dict[str, tuple[datetime | None, bool, datetime | None]] = {}
    for pass_id, dates in metadata.items():
        if not isinstance(dates, dict):
            continue
        entry, entry_tba = _parsed_pass_date(dates.get("EntryDateUTC"))
        exit_date, _ = _parsed_pass_date(dates.get("ExitDateUTC"))
        parsed[str(pass_id)] = (entry, entry_tba, exit_date)

    own_passes = [parsed[pid] for pid in ULTIMATE_EXIT_PASSES if pid in parsed]
    coming = bool(own_passes) and not any(
        entry is not None and entry <= now
        for entry, _entry_tba, _exit_date in own_passes
    )
    platform_values = product.get("AvailablePlatforms") or []
    has_platform_data = isinstance(platform_values, list) and bool(platform_values)
    has_pc = not has_platform_data or "PC" in platform_values

    plans = []
    for plan in ("essential", "pc", "premium"):
        pass_id = PASS_IDS[plan]
        dates = parsed.get(pass_id)
        if dates is None or (plan == "pc" and not has_pc):
            continue
        entry, entry_tba, exit_date = dates
        if exit_date is not None and exit_date <= now:
            continue
        started = entry is not None and entry <= now
        announced = not started and (entry is not None or entry_tba)
        if started or (coming and announced):
            plans.append(plan)

    ea_play = bool(product.get("IsEAPlay")) or PASS_IDS["ea_play"] in parsed
    ubisoft_pass_ids = (PASS_IDS["ubisoft_classics"], PASS_UBISOFT_PC)
    ubisoft_classics = any(pass_id in parsed for pass_id in ubisoft_pass_ids)

    return {
        "plans": plans,
        "ea_play": ea_play,
        "ubisoft_classics": ubisoft_classics,
        "coming": coming,
        "has_pc_platform": has_pc,
        "pass_ids": sorted(parsed),
    }




class MicrosoftCatalogError(RuntimeError):
    """The Microsoft catalogue response is incomplete or has an unexpected shape."""


def _json_response(response: Any, label: str) -> Any:
    if response.status_code == 404:
        raise MicrosoftCatalogError(f"{label}: Microsoft returned 404")
    response.raise_for_status()
    try:
        return response.json()
    except (ValueError, TypeError) as exc:
        raise MicrosoftCatalogError(f"{label}: response was not valid JSON") from exc


class MicrosoftCatalog:
    """Fetch plan-scoped Microsoft catalog lists and product metadata."""

    def __init__(self, market: str = "US", language: str = "en-US",
                 session: requests.Session | None = None) -> None:
        self.market = market.upper()
        self.language = language.replace("_", "-")
        self.session = session or requests.Session()
        self.session.headers.update(HEADERS)

    def _request_with_retry(self, method: str, url: str, **kwargs):
        """Retry transient Microsoft gateway/rate-limit failures, never accept partial JSON."""
        requester = getattr(self.session, method)
        for attempt in range(1, MAX_HTTP_ATTEMPTS + 1):
            try:
                response = requester(url, timeout=TIMEOUT, **kwargs)
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                if attempt >= MAX_HTTP_ATTEMPTS:
                    raise
                time.sleep(RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1)))
                continue

            if response.status_code in RETRYABLE_STATUSES and attempt < MAX_HTTP_ATTEMPTS:
                retry_after = None
                try:
                    retry_after = float(response.headers.get("Retry-After", ""))
                except (AttributeError, TypeError, ValueError):
                    retry_after = None
                delay = retry_after if retry_after is not None else (
                    RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))
                )
                time.sleep(min(max(delay, 0), 5))
                continue
            return response

        raise RuntimeError("HTTP retry loop exited without a response")

    def get_list(
        self, sigl_id: str, platform: str, plan: str, *, allow_empty: bool = False
    ) -> list[str]:
        if platform not in PLATFORM_CONTEXT or plan not in PASS_IDS:
            raise MicrosoftCatalogError(f"Unsupported list context: {platform}/{plan}")
        response = self._request_with_retry("get", SIGL_URL, params={
            "id": sigl_id,
            "market": self.market,
            "language": self.language.lower(),
            "platformContext": PLATFORM_CONTEXT[platform],
            "subscriptionContext": PASS_IDS[plan].lower(),
        })
        data = _json_response(response, f"SIGL {sigl_id}/{platform}/{plan}")
        if not isinstance(data, list):
            raise MicrosoftCatalogError(f"SIGL {sigl_id}: expected a JSON array")
        ids = list(dict.fromkeys(
            entry["id"].strip() for entry in data
            if isinstance(entry, dict)
            and isinstance(entry.get("id"), str)
            and entry["id"].strip()
        ))
        if not ids and not allow_empty:
            raise MicrosoftCatalogError(f"SIGL {sigl_id}/{platform}/{plan} returned no product IDs")
        return ids

    def _get_products_hydration(
        self, product_ids: list[str], hydration: str
    ) -> dict[str, dict[str, Any]]:
        ids = list(dict.fromkeys(product_ids))
        products: dict[str, dict[str, Any]] = {}
        for offset in range(0, len(ids), BATCH_SIZE):
            batch = ids[offset:offset + BATCH_SIZE]
            response = self._request_with_retry("post", PRODUCTS_URL, params={
                "market": self.market,
                "language": self.language,
                "hydration": hydration,
            }, json={"Products": batch})
            data = _json_response(
                response, f"{hydration} product batch {offset // BATCH_SIZE + 1}"
            )
            batch_products = data.get("Products") if isinstance(data, dict) else None
            if not isinstance(batch_products, dict):
                raise MicrosoftCatalogError(
                    f"{hydration} response has no Products object"
                )
            for product_id, product in batch_products.items():
                if product_id in batch and isinstance(product, dict):
                    products[product_id] = product
        missing = sorted(set(ids) - set(products))
        if missing:
            raise MicrosoftCatalogError(
                f"{hydration} lookup omitted {len(missing)} of {len(ids)} IDs "
                f"(first missing: {missing[0]})"
            )
        return products

    def _get_display_catalog_videos(
        self, product_ids: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        """Read localized video assets from Microsoft's public Display Catalog.

        Game Pass hydration does not consistently return store listing videos.
        Display Catalog exposes them under Product.LocalizedProperties[].Videos.
        """
        ids = list(dict.fromkeys(product_ids))
        by_id: dict[str, list[dict[str, Any]]] = {}
        for offset in range(0, len(ids), BATCH_SIZE):
            batch = ids[offset:offset + BATCH_SIZE]
            response = self._request_with_retry("get", DISPLAY_CATALOG_URL, params={
                "market": self.market,
                "languages": self.language,
                "bigIds": ",".join(batch),
                "fieldsTemplate": "Details",
            })
            data = _json_response(
                response, f"Display Catalog product batch {offset // BATCH_SIZE + 1}"
            )
            entries = data.get("Products") if isinstance(data, dict) else None
            if isinstance(entries, dict):
                iterable = list(entries.values())
            elif isinstance(entries, list):
                iterable = entries
            else:
                raise MicrosoftCatalogError("Display Catalog response has no Products collection")

            batch_lookup = {product_id.casefold(): product_id for product_id in batch}
            for entry in iterable:
                if not isinstance(entry, dict):
                    continue
                product_id = entry.get("ProductId") or entry.get("productId") or entry.get("ProductID")
                if not isinstance(product_id, str):
                    continue
                requested_id = batch_lookup.get(product_id.casefold())
                if not requested_id:
                    continue

                videos: list[dict[str, Any]] = []
                top_level = entry.get("Videos")
                if isinstance(top_level, list):
                    videos.extend(video for video in top_level if isinstance(video, dict))
                localized = entry.get("LocalizedProperties")
                if isinstance(localized, list):
                    for localized_entry in localized:
                        if not isinstance(localized_entry, dict):
                            continue
                        values = localized_entry.get("Videos")
                        if isinstance(values, list):
                            for video in values:
                                if isinstance(video, dict) and video not in videos:
                                    videos.append(video)
                by_id[requested_id] = videos

        return by_id

    @staticmethod
    def _apply_mobile_platform_fallback(product: dict[str, Any]) -> None:
        """Use mobile hydration platform flags when remote hydration lacks them."""
        existing = product.get("AvailablePlatforms")
        if isinstance(existing, list) and existing:
            return

        allowed = product.get("AllowedPlatforms") or []
        generations = product.get("XboxConsoleGenCompatible") or []
        if not isinstance(allowed, list) or not isinstance(generations, list):
            return

        fallback: list[str] = []
        if "Windows.Xbox" in allowed:
            if "ConsoleGen9" in generations:
                fallback.append("XboxSeriesX")
            if "ConsoleGen8" in generations:
                fallback.append("XboxOne")
        if "Windows.Desktop" in allowed:
            fallback.append("PC")
        if fallback:
            product["AvailablePlatforms"] = list(dict.fromkeys(fallback))

    def get_products(self, product_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Fetch both Microsoft product hydrations and merge their complementary fields.

        Remote hydration contains plan metadata and most store fields. MobileDetailsForConsole
        supplies ProductType, platform compatibility, EA Play flags, reviews, age ratings
        and fallback image metadata. Both are required for an accurate website catalog.
        """
        ids = list(dict.fromkeys(product_ids))
        remote = self._get_products_hydration(ids, HYDRATION_REMOTE)
        mobile = self._get_products_hydration(ids, HYDRATION_MOBILE)

        mobile_fields = (
            "ProductType", "IsEAPlay", "ReviewScore", "ReviewCount",
            "ContentRating", "ApproximateSizeInBytes", "ConsoleComingSoonDate",
            "AllowedPlatforms", "XboxConsoleGenCompatible", "XboxTitleId",
            "Image_Tile", "Image_Poster", "Image_Hero", "Image_TitledHero",
            "ImageTile", "ImagePoster", "ImageHero", "ImageTitledHero",
        )
        merged: dict[str, dict[str, Any]] = {}
        display_videos = self._get_display_catalog_videos(ids)
        for product_id in ids:
            product = dict(remote[product_id])
            mobile_product = mobile[product_id]
            # Only an actual Display Catalog response owns the trailer field.
            # Missing optional product details must not erase a previously valid URL.
            if product_id in display_videos:
                product["Videos"] = display_videos[product_id]

            # Keep the original remote value where populated; use mobile hydration
            # as a fallback for overlapping fields and as the source for mobile-only
            # fields (especially ProductType).
            for field in mobile_fields:
                value = mobile_product.get(field)
                if value is not None and value != "" and (
                    field not in product or product[field] in (None, "", [], {})
                ):
                    product[field] = value

            # Merge categories and media rather than allowing either hydration
            # to erase content supplied by the other response.
            for field in ("Categories", "LocalizedCategories"):
                values = []
                for source in (remote[product_id], mobile_product):
                    candidate = source.get(field)
                    if isinstance(candidate, list):
                        for item in candidate:
                            if isinstance(item, str) and item and item not in values:
                                values.append(item)
                if values:
                    product[field] = values

            for field in ("Screenshots", "Trailers"):
                values = []
                for source in (remote[product_id], mobile_product):
                    candidate = source.get(field)
                    if isinstance(candidate, list):
                        for item in candidate:
                            if isinstance(item, (dict, str)) and item not in values:
                                values.append(item)
                if values:
                    product[field] = values

            videos = []
            for source in (remote[product_id], mobile_product):
                candidate = source.get("Videos")
                if isinstance(candidate, list):
                    for item in candidate:
                        if isinstance(item, dict) and item not in videos:
                            videos.append(item)
            if product_id in display_videos:
                for item in display_videos[product_id]:
                    if item not in videos:
                        videos.append(item)
                product["Videos"] = videos
            elif videos:
                product["Videos"] = videos

            # Preserve the raw mobile response for auditability and future schema additions.
            product["_MobileDetailsForConsole"] = mobile_product
            self._apply_mobile_platform_fallback(product)
            merged[product_id] = product

        return merged


    def snapshot(self) -> dict[str, Any]:
        """Build a canonical in-memory snapshot; no output files are changed."""
        service_ids: dict[str, list[str]] = defaultdict(list)
        new_ids: dict[str, set[str]] = defaultdict(set)
        leaving_ids: dict[str, set[str]] = defaultdict(set)
        coming_ids: dict[str, set[str]] = defaultdict(set)
        new_order: dict[str, dict[str, int]] = defaultdict(dict)
        leaving_order: dict[str, dict[str, int]] = defaultdict(dict)
        lists_audit: dict[str, dict[str, Any]] = {}
        all_ids: list[str] = []

        for plan, platforms in PLAN_LISTS.items():
            for platform, kinds in platforms.items():
                for kind, (sigl_id, context, subscription) in kinds.items():
                    allow_empty = kind != "catalog"
                    ids = self.get_list(sigl_id, context, subscription, allow_empty=allow_empty)
                    lists_audit[f"{plan}.{platform}.{kind}"] = {
                        "sigl": sigl_id, "context": context, "subscription": subscription,
                        "count": len(ids),
                    }
                    if kind == "catalog":
                        service_ids[plan].extend(ids)
                    elif kind == "new":
                        new_ids[plan].update(ids)
                        for position, product_id in enumerate(ids):
                            new_order[plan][product_id] = min(
                                position, new_order[plan].get(product_id, position)
                            )
                    elif kind == "coming":
                        coming_ids[plan].update(ids)
                    elif kind == "leaving":
                        leaving_ids[plan].update(ids)
                        for position, product_id in enumerate(ids):
                            leaving_order[plan][product_id] = min(
                                position, leaving_order[plan].get(product_id, position)
                            )
                    all_ids.extend(ids)

        for service, plans in SIDE_LISTS.items():
            for plan, (sigl_id, platform, subscription) in plans.items():
                ids = self.get_list(sigl_id, platform, subscription, allow_empty=False)
                service_ids[service].extend(ids)
                all_ids.extend(ids)
                lists_audit[f"{service}.{plan}"] = {
                    "sigl": sigl_id, "context": platform, "subscription": subscription,
                    "count": len(ids),
                }

        raw_service_ids = {
            key: list(dict.fromkeys(value)) for key, value in service_ids.items()
        }
        raw_membership: dict[str, list[str]] = defaultdict(list)
        for plan, product_ids in raw_service_ids.items():
            for product_id in product_ids:
                raw_membership[product_id].append(plan)

        all_ids.extend(product_id for values in coming_ids.values() for product_id in values)
        raw_products = self.get_products(all_ids)

        game_raw_products, non_game_products = filter_game_products(raw_products)
        products, product_to_canonical, identity_groups = canonicalize_products(game_raw_products)

        # Only Microsoft Durable products present in a current Game Pass plan
        # are DLC catalogue candidates. Coming-soon and EA Play / Ubisoft side
        # lists do not qualify as active Game Pass DLC.
        durable_products = active_game_pass_durable_products(
            raw_products, raw_membership, new_ids, leaving_ids, new_order, leaving_order
        )

        def remap_ids(values):
            return list(dict.fromkeys(
                product_to_canonical[value]
                for value in values if value in product_to_canonical
            ))

        def remap_set(values):
            return {
                product_to_canonical[value]
                for value in values if value in product_to_canonical
            }

        canonical_services = {
            plan: remap_ids(values) for plan, values in raw_service_ids.items()
        }
        canonical_new = {plan: remap_set(values) for plan, values in new_ids.items()}
        canonical_leaving = {plan: remap_set(values) for plan, values in leaving_ids.items()}
        canonical_coming = {plan: remap_set(values) for plan, values in coming_ids.items()}

        canonical_new_order: dict[str, dict[str, int]] = defaultdict(dict)
        canonical_leaving_order: dict[str, dict[str, int]] = defaultdict(dict)
        for plan, order in new_order.items():
            for product_id, position in order.items():
                canonical_id = product_to_canonical.get(product_id)
                if canonical_id is not None:
                    canonical_new_order[plan][canonical_id] = min(
                        position, canonical_new_order[plan].get(canonical_id, position)
                    )
        for plan, order in leaving_order.items():
            for product_id, position in order.items():
                canonical_id = product_to_canonical.get(product_id)
                if canonical_id is not None:
                    canonical_leaving_order[plan][canonical_id] = min(
                        position, canonical_leaving_order[plan].get(canonical_id, position)
                    )

        for plan in PLAN_ORDER:
            active_ids = set(canonical_services.get(plan, []))
            canonical_new[plan] = canonical_new.get(plan, set()) & active_ids
            canonical_leaving[plan] = canonical_leaving.get(plan, set()) & active_ids

        services = {
            plan: {"count": len(canonical_services.get(plan, [])), "product_ids": canonical_services.get(plan, [])}
            for plan in PLAN_ORDER
        }
        games: dict[str, dict[str, Any]] = {}
        for plan in PLAN_ORDER:
            for product_id in services[plan]["product_ids"]:
                product = products[product_id]
                game = games.setdefault(product_id, {
                    "product_id": product_id,
                    "product_ids": product.get("SourceProductIds", [product_id]),
                    "name": _product_title(product),
                    "plans": [],
                    "new_plans": [],
                    "leaving_plans": [],
                    "new_plan_order": {},
                    "leaving_plan_order": {},
                })
                game["plans"].append(plan)
                if product_id in canonical_new.get(plan, set()):
                    game["new_plans"].append(plan)
                    game["new_plan_order"][plan] = canonical_new_order[plan].get(product_id, 0)
                if product_id in canonical_leaving.get(plan, set()):
                    game["leaving_plans"].append(plan)
                    game["leaving_plan_order"][plan] = canonical_leaving_order[plan].get(product_id, 0)
        for game in games.values():
            for key in ("plans", "new_plans", "leaving_plans"):
                game[key] = [plan for plan in PLAN_ORDER if plan in set(game[key])]

        upcoming: dict[str, dict[str, Any]] = {}
        for plan, ids in canonical_coming.items():
            for product_id in ids:
                product = products[product_id]
                date = _entry_date(product, plan)
                item = upcoming.setdefault(product_id, {
                    "product_id": product_id,
                    "product_ids": product.get("SourceProductIds", [product_id]),
                    "name": _product_title(product),
                    "plans": [],
                    "availability_date": date,
                    "availability_date_type": "arrives" if date else "tbd",
                })
                item["plans"].append(plan)
                if date and (not item["availability_date"] or date < item["availability_date"]):
                    item["availability_date"] = date
                    item["availability_date_type"] = "arrives"
        for item in upcoming.values():
            item["plans"] = [plan for plan in PLAN_ORDER if plan in set(item["plans"])]

        return {
            "source": "Microsoft Xbox Game Pass public catalog",
            "market": self.market,
            "language": self.language,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "service_counts": {key: value["count"] for key, value in services.items()},
            "services": services,
            "games": list(games.values()),
            "upcoming_games": list(upcoming.values()),
            "durable_products": durable_products,
            "durable_product_count": len(durable_products),
            "products": products,
            "raw_products": raw_products,
            "raw_membership": dict(raw_membership),
            "product_to_canonical": product_to_canonical,
            "identity_groups": identity_groups,
            "product_type_excluded_count": len(non_game_products),
            "product_type_excluded_sample": dict(list(non_game_products.items())[:50]),
            "lists_audit": lists_audit,
        }


def _product_title(product: dict[str, Any]) -> str:
    value = product.get("ProductTitle") or product.get("StoreTitle") or ""
    if not isinstance(value, str) or not value.strip():
        raise MicrosoftCatalogError("Microsoft product has no localized title")
    return value.strip()


def _entry_date(product: dict[str, Any], plan: str) -> str | None:
    metadata = product.get("PassMetadataByPassProductId") or {}
    if not isinstance(metadata, dict):
        return None
    relevant_passes = (
        (PASS_CONSOLE, PASS_IDS["pc"], PASS_IDS["ultimate"])
        if plan == "ultimate"
        else (PASS_IDS[plan],) if plan in PASS_IDS
        else ()
    )
    dates = []
    for pass_id in relevant_passes:
        info = metadata.get(pass_id, {})
        value = info.get("EntryDateUTC") if isinstance(info, dict) else None
        if not isinstance(value, str) or not value.strip():
            continue
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.year < 9990:
            dates.append(parsed.astimezone(timezone.utc))
    return min(dates).date().isoformat() if dates else None
