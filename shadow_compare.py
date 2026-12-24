#!/usr/bin/env python3
"""Generate a read-only shadow Microsoft catalog and compare it to the last site snapshot."""
from __future__ import annotations

import json
from pathlib import Path

from microsoft_catalog import MicrosoftCatalog
from microsoft_compat import (
    build_legacy_catalog, build_upcoming_feed, compare_catalogs, render_report,
)
from sync import render_upcoming_html

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "shadow-preview"


def validate_candidate(candidate, upcoming, baseline):
    required = {
        "source", "source_pages", "updated_at", "service_counts", "genre_counts",
        "service_pages", "game_count_unique", "games", "addition_date_coverage",
    }
    if set(candidate) != required:
        raise RuntimeError(f"Candidate top-level schema changed: {sorted(set(candidate) ^ required)}")
    if set(candidate) != set(baseline):
        raise RuntimeError("Candidate top-level keys do not match the current production JSON contract")
    if candidate["game_count_unique"] != len(candidate["games"]):
        raise RuntimeError("game_count_unique does not match games array length")
    if upcoming["count"] != len(upcoming["games"]):
        raise RuntimeError("Upcoming feed count does not match its games array")
    for plan, expected in candidate["service_counts"].items():
        actual = sum(plan in game.get("plans", []) for game in candidate["games"])
        if actual != expected:
            raise RuntimeError(f"{plan}: schema-converted count {actual} != source count {expected}")
    for game in candidate["games"]:
        plans = set(game.get("plans", []))
        if not set(game.get("new_plans", [])) <= plans:
            raise RuntimeError(f"{game['name']}: new_plans contains a plan outside plans")
        if not set(game.get("leaving_plans", [])) <= plans:
            raise RuntimeError(f"{game['name']}: leaving_plans contains a plan outside plans")
        if bool(game.get("new")) != bool(game.get("new_plans")):
            raise RuntimeError(f"{game['name']}: new flag is inconsistent")
        if bool(game.get("leaving")) != bool(game.get("leaving_plans")):
            raise RuntimeError(f"{game['name']}: leaving flag is inconsistent")
        if not str(game.get("url", "")).startswith("https://"):
            raise RuntimeError(f"{game['name']}: no valid HTTPS url")
    ultimate = candidate.get("service_pages", {}).get("ultimate", {})
    if ultimate.get("available_count") != candidate["service_counts"].get("ultimate"):
        raise RuntimeError("service_pages.ultimate.available_count is inconsistent")
    if len(ultimate.get("available_games", [])) != candidate["service_counts"].get("ultimate"):
        raise RuntimeError("service_pages.ultimate.available_games length is inconsistent")



def build_product_identity_audit(snapshot):
    """Report SKU relationships using Microsoft's product identity fields."""
    from collections import defaultdict
    from sync import normalize_history_title

    memberships = {
        game["product_id"]: set(game.get("plans", []))
        for game in snapshot.get("games", [])
    }
    by_title = defaultdict(list)
    by_xbox_id = defaultdict(list)
    by_xcloud_id = defaultdict(list)
    by_identity = defaultdict(list)
    products = snapshot.get("products", {})

    for product_id, product in products.items():
        title = product.get("ProductTitle") or product.get("StoreTitle") or ""
        title_key = normalize_history_title(title)
        xbox_id = product.get("XboxTitleId")
        xcloud_id = product.get("XCloudTitleId")
        record = {
            "product_id": product_id,
            "title": title,
            "title_key": title_key,
            "xbox_title_id": xbox_id,
            "xcloud_title_id": xcloud_id,
            "platforms": product.get("AvailablePlatforms", []),
            "product_type": product.get("ProductType"),
            "plans": sorted(memberships.get(product_id, set())),
            "pass_metadata": product.get("PassMetadataByPassProductId", {}),
        }
        if title_key:
            by_title[title_key].append(record)
        if xbox_id:
            by_xbox_id[str(xbox_id)].append(record)
        if xcloud_id:
            by_xcloud_id[str(xcloud_id)].append(record)
        identity = (
            "xbox:" + str(xbox_id) if xbox_id
            else "xcloud:" + str(xcloud_id) if xcloud_id
            else "name:" + title_key
        )
        by_identity[identity].append(record)

    grouped_counts = {
        plan: sum(
            any(plan in record["plans"] for record in group)
            for group in by_identity.values()
        )
        for plan in ("essential", "pc", "premium", "ultimate", "ea_play", "ubisoft_classics")
    }

    def duplicate_groups(mapping):
        return [
            {
                "key": key,
                "titles": [record["title"] for record in values],
                "product_ids": [record["product_id"] for record in values],
                "platforms": [record["platforms"] for record in values],
                "plans": [record["plans"] for record in values],
                "xbox_title_ids": [record["xbox_title_id"] for record in values],
                "xcloud_title_ids": [record["xcloud_title_id"] for record in values],
            }
            for key, values in mapping.items() if len(values) > 1
        ]

    return {
        "product_count": len(products),
        "title_group_count": len(by_title),
        "xbox_title_id_group_count": len(by_xbox_id),
        "xcloud_title_id_group_count": len(by_xcloud_id),
        "identity_group_count": len(by_identity),
        "plan_counts_after_identity_grouping": grouped_counts,
        "duplicate_normalized_title_groups": duplicate_groups(by_title),
        "duplicate_xbox_title_id_groups": duplicate_groups(by_xbox_id),
        "duplicate_xcloud_title_id_groups": duplicate_groups(by_xcloud_id),
        "products": [
            {
                "product_id": product_id,
                "title": product.get("ProductTitle") or product.get("StoreTitle"),
                "xbox_title_id": product.get("XboxTitleId"),
                "xcloud_title_id": product.get("XCloudTitleId"),
                "platforms": product.get("AvailablePlatforms", []),
                "plans": sorted(memberships.get(product_id, set())),
            }
            for product_id, product in products.items()
        ],
    }


def main():
    market = "US"
    language = "en-US"
    baseline_catalog = json.loads((ROOT / "xbox-essential.json").read_text(encoding="utf-8"))
    baseline_upcoming = json.loads((ROOT / "upcoming-game-pass-games.json").read_text(encoding="utf-8"))

    print(f"Fetching Microsoft Game Pass catalog for {market}/{language}")
    snapshot = MicrosoftCatalog(market, language).snapshot()
    upcoming = build_upcoming_feed(snapshot, baseline_upcoming, baseline_catalog)
    candidate = build_legacy_catalog(snapshot, baseline_catalog, upcoming)
    validate_candidate(candidate, upcoming, baseline_catalog)

    report = compare_catalogs(baseline_catalog, candidate, baseline_upcoming, upcoming)
    report["microsoft_lists_audit"] = snapshot["lists_audit"]
    report["microsoft_product_count"] = len(snapshot["products"])
    report["microsoft_upcoming_product_count"] = len(snapshot["upcoming_games"])
    report["market"] = market
    report["language"] = language
    identity_audit = build_product_identity_audit(snapshot)
    report["microsoft_identity_group_counts"] = identity_audit["plan_counts_after_identity_grouping"]
    report["microsoft_xbox_title_id_duplicate_groups"] = len(identity_audit["duplicate_xbox_title_id_groups"])
    report["microsoft_title_duplicate_groups"] = len(identity_audit["duplicate_normalized_title_groups"])

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "xbox-essential.shadow.json").write_text(
        json.dumps(candidate, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT / "upcoming-game-pass-games.shadow.json").write_text(
        json.dumps(upcoming, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT / "upcoming-game-pass-games.shadow.html").write_text(
        render_upcoming_html(upcoming), encoding="utf-8"
    )
    (OUT / "microsoft-product-identity-audit.json").write_text(
        json.dumps(identity_audit, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT / "shadow-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT / "REPORT.md").write_text(render_report(report), encoding="utf-8")

    print("SHADOW COMPARISON SUMMARY")
    print(f"Games: {report['baseline_game_count_unique']} -> {report['candidate_game_count_unique']}")
    print(f"Matched titles: {report['unique_title_match_count']}")
    print(f"Upcoming: {report['baseline_upcoming_count']} -> {report['candidate_upcoming_count']}")
    print(f"Service count deltas: {report['service_count_deltas']}")
    print(f"Plan membership mismatches: {report['plan_membership_mismatch_counts']}")
    print(f"Shadow outputs written to {OUT}; production files were not touched.")


if __name__ == "__main__":
    main()
