"""Read the public Microsoft Xbox Game Pass catalog without scraping HTML.

The plan/platform SIGL mapping follows xbox.com's catalog client as mirrored
and documented by DarthSonic/ha-game-pass. Responses are validated strictly.
This module is read-only: it does not write or publish site data.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

import requests

SIGL_URL = "https://catalog.gamepass.com/sigls/v3"
PRODUCTS_URL = "https://catalog.gamepass.com/products"
HYDRATION = "RemoteHighSapphire0"
BATCH_SIZE = 40
TIMEOUT = (10, 45)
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
    "ea_play": {
        "ultimate": (_EA_PLAY_CONSOLE, "console", "ultimate"),
        "pc": (_EA_PLAY_PC, "pc", "pc"),
    },
    "ubisoft_classics": {
        "ultimate": (_UBISOFT, "console", "ultimate"),
    },
}
PLAN_ORDER = ("essential", "pc", "premium", "ultimate", "ea_play", "ubisoft_classics")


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

    def get_list(
        self, sigl_id: str, platform: str, plan: str, *, allow_empty: bool = False
    ) -> list[str]:
        if platform not in PLATFORM_CONTEXT or plan not in PASS_IDS:
            raise MicrosoftCatalogError(f"Unsupported list context: {platform}/{plan}")
        response = self.session.get(SIGL_URL, params={
            "id": sigl_id,
            "market": self.market,
            "language": self.language.lower(),
            "platformContext": PLATFORM_CONTEXT[platform],
            "subscriptionContext": PASS_IDS[plan].lower(),
        }, timeout=TIMEOUT)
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

    def get_products(self, product_ids: list[str]) -> dict[str, dict[str, Any]]:
        ids = list(dict.fromkeys(product_ids))
        products: dict[str, dict[str, Any]] = {}
        for offset in range(0, len(ids), BATCH_SIZE):
            batch = ids[offset:offset + BATCH_SIZE]
            response = self.session.post(PRODUCTS_URL, params={
                "market": self.market,
                "language": self.language,
                "hydration": HYDRATION,
            }, json={"Products": batch}, timeout=TIMEOUT)
            data = _json_response(response, f"product batch {offset // BATCH_SIZE + 1}")
            batch_products = data.get("Products") if isinstance(data, dict) else None
            if not isinstance(batch_products, dict):
                raise MicrosoftCatalogError("Microsoft products response has no Products object")
            for product_id, product in batch_products.items():
                if product_id in batch and isinstance(product, dict):
                    products[product_id] = product
        missing = sorted(set(ids) - set(products))
        if missing:
            raise MicrosoftCatalogError(
                f"Microsoft product lookup omitted {len(missing)} of {len(ids)} IDs "
                f"(first missing: {missing[0]})"
            )
        return products

    def snapshot(self) -> dict[str, Any]:
        """Build an in-memory source snapshot; no output files are changed."""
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

        service_ids = {
            key: list(dict.fromkeys(value)) for key, value in service_ids.items()
        }
        membership = {plan: set(ids) for plan, ids in service_ids.items()}
        for plan in PLAN_ORDER:
            new_ids[plan] &= membership.get(plan, set())
            leaving_ids[plan] &= membership.get(plan, set())

        all_ids.extend(product_id for values in coming_ids.values() for product_id in values)
        products = self.get_products(all_ids)

        services = {
            plan: {"count": len(service_ids.get(plan, [])), "product_ids": service_ids.get(plan, [])}
            for plan in PLAN_ORDER
        }
        games: dict[str, dict[str, Any]] = {}
        for plan in PLAN_ORDER:
            for product_id in services[plan]["product_ids"]:
                product = products[product_id]
                game = games.setdefault(product_id, {
                    "product_id": product_id,
                    "name": _product_title(product),
                    "plans": [],
                    "new_plans": [],
                    "leaving_plans": [],
                    "new_plan_order": {},
                    "leaving_plan_order": {},
                })
                game["plans"].append(plan)
                if product_id in new_ids.get(plan, set()):
                    game["new_plans"].append(plan)
                    game["new_plan_order"][plan] = new_order[plan].get(product_id, 0)
                if product_id in leaving_ids.get(plan, set()):
                    game["leaving_plans"].append(plan)
                    game["leaving_plan_order"][plan] = leaving_order[plan].get(product_id, 0)
        for game in games.values():
            for key in ("plans", "new_plans", "leaving_plans"):
                game[key] = [plan for plan in PLAN_ORDER if plan in set(game[key])]

        upcoming: dict[str, dict[str, Any]] = {}
        for plan, ids in coming_ids.items():
            for product_id in ids:
                product = products[product_id]
                date = _entry_date(product, plan)
                item = upcoming.setdefault(product_id, {
                    "product_id": product_id,
                    "name": _product_title(product),
                    "plans": [],
                    "availability_date": date,
                    "availability_date_type": "arrives" if date else "tbd",
                })
                item["plans"].append(plan)
                if not item["availability_date"] and date:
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
            "products": products,
            "lists_audit": lists_audit,
        }


def _product_title(product: dict[str, Any]) -> str:
    value = product.get("ProductTitle") or product.get("StoreTitle") or ""
    if not isinstance(value, str) or not value.strip():
        raise MicrosoftCatalogError("Microsoft product has no localized title")
    return value.strip()


def _entry_date(product: dict[str, Any], plan: str) -> str | None:
    pass_id = PASS_IDS.get(plan)
    metadata = product.get("PassMetadataByPassProductId") or {}
    dates = metadata.get(pass_id, {}) if isinstance(metadata, dict) and pass_id else {}
    entry = dates.get("EntryDateUTC") if isinstance(dates, dict) else None
    if not isinstance(entry, str) or not entry.strip():
        if plan == "ultimate":
            console = metadata.get(PASS_CONSOLE, {}) if isinstance(metadata, dict) else {}
            entry = console.get("EntryDateUTC") if isinstance(console, dict) else None
    if not isinstance(entry, str) or not entry.strip():
        return None
    try:
        return datetime.fromisoformat(entry.replace("Z", "+00:00")).astimezone(timezone.utc).date().isoformat()
    except ValueError:
        return None
