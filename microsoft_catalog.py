"""Read the public Microsoft Xbox Game Pass catalog without scraping HTML.

List IDs and request contexts follow xbox.com's plan-scoped catalog client,
as documented by DarthSonic/ha-game-pass. Responses are validated strictly;
this module never writes or publishes site data.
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
    "ultimate": "CFQ7TTC0KHS0", "pc": "CFQ7TTC0KGQ8",
    "premium": "CFQ7TTC0P85B", "essential": "CFQ7TTC0K5DJ",
}
PLATFORM_CONTEXT = {"console": "ConsoleGen8;ConsoleGen9", "pc": "pc"}
LISTS = {
    "ultimate": {
        "console": {"catalog": "97c6c862-d28a-4907-a3d5-c401f2296a53", "coming": "095bda36-f5cd-43f2-9ee1-0a72f371fb96"},
        "pc": {"catalog": "97c6c862-d28a-4907-a3d5-c401f2296a53", "coming": "4165f752-d702-49c8-886b-fb57936f6bae"},
        "ea_play": {"catalog": "b8900d09-a491-44cc-916e-32b5acae621b", "context": "console"},
        "ubisoft_classics": {"catalog": "66ec875c-a391-44f5-9a54-a28bd6f976ce", "context": "console"},
    },
    "pc": {
        "pc": {"catalog": "609d944c-d395-4c0a-9ea4-e9f39b52c1ad", "coming": "4165f752-d702-49c8-886b-fb57936f6bae"},
        "ea_play": {"catalog": "1d33fbb9-b895-4732-a8ca-a55c8b99fa2c", "context": "pc"},
    },
    "premium": {
        "console": {"catalog": "09a72c0d-c466-426a-9580-b78955d8173a", "coming": "f7534504-9c98-45aa-b8e9-95670783bc03"},
        "pc": {"catalog": "09a72c0d-c466-426a-9580-b78955d8173a", "coming": "f7534504-9c98-45aa-b8e9-95670783bc03"},
    },
    "essential": {
        "console": {"catalog": "34031711-5a70-4196-bab7-45757dc2294e"},
        "pc": {"catalog": "34031711-5a70-4196-bab7-45757dc2294e"},
    },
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
    """Fetch plan-scoped lists and Microsoft product metadata."""

    def __init__(self, market: str = "US", language: str = "en-US",
                 session: requests.Session | None = None) -> None:
        self.market = market.upper()
        self.language = language.replace("_", "-")
        self.session = session or requests.Session()
        self.session.headers.update(HEADERS)

    def get_list(self, sigl_id: str, platform: str, plan: str) -> list[str]:
        if platform not in PLATFORM_CONTEXT or plan not in PASS_IDS:
            raise MicrosoftCatalogError(f"Unsupported list context: {platform}/{plan}")
        response = self.session.get(SIGL_URL, params={
            "id": sigl_id, "market": self.market,
            "language": self.language.lower(),
            "platformContext": PLATFORM_CONTEXT[platform],
            "subscriptionContext": PASS_IDS[plan].lower(),
        }, timeout=TIMEOUT)
        data = _json_response(response, f"SIGL {sigl_id}/{platform}/{plan}")
        if not isinstance(data, list):
            raise MicrosoftCatalogError(f"SIGL {sigl_id}: expected a JSON array")
        ids = list(dict.fromkeys(
            entry["id"].strip() for entry in data
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"].strip()
        ))
        if not ids:
            raise MicrosoftCatalogError(f"SIGL {sigl_id}/{platform}/{plan} returned no product IDs")
        return ids

    def get_products(self, product_ids: list[str]) -> dict[str, dict[str, Any]]:
        ids = list(dict.fromkeys(product_ids))
        products: dict[str, dict[str, Any]] = {}
        for offset in range(0, len(ids), BATCH_SIZE):
            batch = ids[offset:offset + BATCH_SIZE]
            response = self.session.post(PRODUCTS_URL, params={
                "market": self.market, "language": self.language, "hydration": HYDRATION,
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
                f"Microsoft product lookup omitted {len(missing)} of {len(ids)} IDs (first: {missing[0]})"
            )
        return products

    def snapshot(self) -> dict[str, Any]:
        """Build an in-memory source snapshot; no output files are changed."""
        service_ids: dict[str, list[str]] = {}
        coming_ids: dict[str, set[str]] = defaultdict(set)
        all_ids: list[str] = []
        for plan, sections in LISTS.items():
            for section, config in sections.items():
                if section in {"ea_play", "ubisoft_classics"}:
                    ids = self.get_list(config["catalog"], config["context"], plan)
                    service_ids[section] = list(dict.fromkeys(service_ids.get(section, []) + ids))
                    all_ids.extend(ids)
                    continue
                platform = section
                ids = self.get_list(config["catalog"], platform, plan)
                service_ids.setdefault(plan, []).extend(ids)
                all_ids.extend(ids)
                if config.get("coming"):
                    future_ids = self.get_list(config["coming"], platform, plan)
                    coming_ids[plan].update(future_ids)
                    all_ids.extend(future_ids)

        products = self.get_products(all_ids)
        services = {}
        for plan in ("essential", "pc", "premium", "ultimate", "ea_play", "ubisoft_classics"):
            ids = list(dict.fromkeys(service_ids.get(plan, [])))
            services[plan] = {"count": len(ids), "product_ids": ids}

        games: dict[str, dict[str, Any]] = {}
        for plan, service in services.items():
            for product_id in service["product_ids"]:
                game = games.setdefault(product_id, {
                    "product_id": product_id, "plans": [], "name": _product_title(products[product_id]),
                })
                game["plans"].append(plan)
        for game in games.values():
            game["plans"] = sorted(set(game["plans"]))

        upcoming: dict[str, dict[str, Any]] = {}
        for plan, ids in coming_ids.items():
            for product_id in ids:
                product = products[product_id]
                date = _entry_date(product, PASS_IDS[plan])
                item = upcoming.setdefault(product_id, {
                    "product_id": product_id, "name": _product_title(product),
                    "plans": [], "availability_date": date,
                    "availability_date_type": "arrives" if date else "tbd",
                })
                item["plans"].append(plan)
                if not item["availability_date"] and date:
                    item["availability_date"] = date
                    item["availability_date_type"] = "arrives"
        return {
            "source": "Microsoft Xbox Game Pass public catalog", "market": self.market,
            "language": self.language, "updated_at": datetime.now(timezone.utc).isoformat(),
            "service_counts": {key: value["count"] for key, value in services.items()},
            "services": services, "games": list(games.values()),
            "upcoming_games": list(upcoming.values()), "products": products,
        }


def _product_title(product: dict[str, Any]) -> str:
    value = product.get("ProductTitle") or product.get("StoreTitle") or ""
    if not isinstance(value, str) or not value.strip():
        raise MicrosoftCatalogError("Microsoft product has no localized title")
    return value.strip()


def _entry_date(product: dict[str, Any], pass_id: str) -> str | None:
    metadata = product.get("PassMetadataByPassProductId") or {}
    entry = metadata.get(pass_id, {}).get("EntryDateUTC") if isinstance(metadata, dict) else None
    if not isinstance(entry, str) or not entry.strip():
        return None
    try:
        return datetime.fromisoformat(entry.replace("Z", "+00:00")).astimezone(timezone.utc).date().isoformat()
    except ValueError:
        return None
