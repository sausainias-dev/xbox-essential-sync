"""Microsoft-authoritative Game Pass Durable/DLC discovery.

Only Durable products present in Microsoft's active Game Pass plan lists are
eligible for the DLC catalogue. Local editorial indexes enrich an eligible
product; they never make a product eligible.
"""
from __future__ import annotations

import copy
import re
from typing import Any

GAME_PASS_PLANS = ("essential", "pc", "premium", "ultimate")
_PRODUCT_ID_RE = re.compile(r"^[A-Za-z0-9]{8,32}$")
_DIRECT_PARENT_KEYS = (
    "ParentProductId",
    "ParentProductID",
    "parentProductId",
    "parent_product_id",
)
_RELATION_COLLECTION_KEYS = ("ProductRelationships", "Relationships", "RelatedProducts")
_RELATION_KIND_KEYS = ("RelationshipType", "relationshipType", "RelationType", "relationType", "Type", "type")
_RELATION_TARGET_KEYS = ("ProductId", "productId", "TargetProductId", "targetProductId", "RelatedProductId", "relatedProductId", "StoreId", "storeId")
_PARENT_RELATION_KINDS = {
    "parent", "parentproduct", "basegame", "requiresbasegame", "requiredbasegame"
}


def _normalise_relation_kind(value: object) -> str:
    return re.sub(r"[^a-z]", "", str(value or "").casefold())


def _product_id(value: object) -> str | None:
    if isinstance(value, str):
        candidate = value.strip().upper()
        return candidate if _PRODUCT_ID_RE.fullmatch(candidate) else None
    if isinstance(value, dict):
        for key in ("ProductId", "productId", "Id", "id", "StoreId", "storeId"):
            found = _product_id(value.get(key))
            if found:
                return found
    return None


def _explicit_parent(product: dict[str, Any]) -> tuple[str | None, str | None]:
    """Read only explicitly named parent/base-game relationships; never infer by title."""
    for key in _DIRECT_PARENT_KEYS:
        value = product.get(key)
        candidate = _product_id(value)
        if candidate:
            return candidate, key
    for collection_key in _RELATION_COLLECTION_KEYS:
        collection = product.get(collection_key)
        if isinstance(collection, dict):
            rows = list(collection.values())
        elif isinstance(collection, list):
            rows = collection
        else:
            continue
        candidates: list[tuple[str, str]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            relation_kind = next(
                (row.get(key) for key in _RELATION_KIND_KEYS if row.get(key) is not None),
                None,
            )
            if _normalise_relation_kind(relation_kind) not in _PARENT_RELATION_KINDS:
                continue
            target = next(
                (row.get(key) for key in _RELATION_TARGET_KEYS if row.get(key) is not None),
                None,
            )
            product_id = _product_id(target)
            if product_id:
                candidates.append((product_id, collection_key))
        unique = list(dict.fromkeys(candidates))
        if len({item[0] for item in unique}) == 1 and unique:
            return unique[0]
    return None, None



def referenced_parent_product_ids(products: dict[str, dict[str, Any]]) -> list[str]:
    """Collect explicit relationship targets for optional verification hydration."""
    values = []
    for product in products.values():
        if not isinstance(product, dict) or str(product.get("ProductType") or "").strip().casefold() != "durable":
            continue
        direct, _ = _explicit_parent(product)
        if direct:
            values.append(direct)
    return list(dict.fromkeys(values))


def build_gamepass_dlc(
    products: dict[str, dict[str, Any]],
    memberships: dict[str, list[str]],
) -> list[dict[str, Any]]:
    """Return unique, explicitly typed Durable products in active Game Pass plans.

    Game Pass inclusion is proven by membership in Microsoft's plan-scoped SIGL
    product lists. ProductType=Durable alone is not sufficient. Parent links are
    accepted only from explicit Microsoft relationship fields and only when the
    target is a hydrated Game product.
    """
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_id, product in products.items():
        if not isinstance(product, dict):
            continue
        if str(product.get("ProductType") or "").strip().casefold() != "durable":
            continue
        product_id = str(raw_id or "").strip().upper()
        if not _PRODUCT_ID_RE.fullmatch(product_id):
            raise RuntimeError(f"Microsoft Durable product has an invalid Store ID: {raw_id!r}")
        plans = [
            plan for plan in GAME_PASS_PLANS
            if plan in (memberships.get(product_id) or memberships.get(raw_id) or [])
        ]
        if not plans:
            continue
        if product_id in seen:
            raise RuntimeError(f"Microsoft Game Pass DLC contains duplicate product ID: {product_id}")
        name = product.get("ProductTitle") or product.get("StoreTitle")
        if not isinstance(name, str) or not name.strip():
            raise RuntimeError(f"Microsoft Durable product {product_id} has no title.")
        parent_id, relationship_source = _explicit_parent(product)
        verified_parent_id = None
        parent_name = None
        if parent_id:
            parent = products.get(parent_id) or products.get(parent_id.lower())
            if isinstance(parent, dict) and str(parent.get("ProductType") or "").strip().casefold() == "game":
                verified_parent_id = parent_id
                parent_title = parent.get("ProductTitle") or parent.get("StoreTitle")
                parent_name = parent_title.strip() if isinstance(parent_title, str) and parent_title.strip() else None
        result.append({
            "product_id": product_id,
            "source_product_ids": [product_id],
            "name": name.strip(),
            "product_type": "Durable",
            "plans": plans,
            "base_game_product_id": verified_parent_id,
            "base_game_name": parent_name,
            "microsoft_parent_product_id": parent_id,
            "relationship_source": relationship_source if verified_parent_id else None,
            "_microsoft_product": copy.deepcopy(product),
        })
        seen.add(product_id)
    return sorted(result, key=lambda row: (row["name"].casefold(), row["product_id"]))
