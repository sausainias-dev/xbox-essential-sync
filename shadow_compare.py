#!/usr/bin/env python3
"""Generate a read-only shadow Microsoft catalog and compare it to the last site snapshot."""
from __future__ import annotations

import json
import re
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
    """Report raw Microsoft SKUs and the canonical groups used by the site."""
    raw_products = snapshot.get("raw_products", snapshot.get("products", {}))
    raw_membership = snapshot.get("raw_membership", {})
    product_to_canonical = snapshot.get("product_to_canonical", {})
    identity_groups = snapshot.get("identity_groups", [])

    def duplicate_groups(key_fn):
        groups = {}
        for product_id, product in raw_products.items():
            key = key_fn(product_id, product)
            if not key:
                continue
            groups.setdefault(key, []).append(product_id)
        result = []
        for key, ids in groups.items():
            if len(ids) < 2:
                continue
            result.append({
                "key": key,
                "titles": [
                    raw_products[pid].get("ProductTitle") or raw_products[pid].get("StoreTitle")
                    for pid in ids
                ],
                "product_ids": ids,
                "platforms": [raw_products[pid].get("AvailablePlatforms", []) for pid in ids],
                "plans": [raw_membership.get(pid, []) for pid in ids],
                "xbox_title_ids": [raw_products[pid].get("XboxTitleId") for pid in ids],
                "xcloud_title_ids": [raw_products[pid].get("XCloudTitleId") for pid in ids],
            })
        return result

    canonical_counts = {
        plan: sum(
            plan in game.get("plans", [])
            for game in snapshot.get("games", [])
        )
        for plan in ("essential", "pc", "premium", "ultimate", "ea_play", "ubisoft_classics")
    }
    canonical_groups = [
        {
            "canonical_product_id": next(
                (pid for pid, canonical in product_to_canonical.items() if canonical == group[0]),
                group[0],
            ),
            "product_ids": group,
            "titles": [
                raw_products[pid].get("ProductTitle") or raw_products[pid].get("StoreTitle")
                for pid in group if pid in raw_products
            ],
            "platforms": [
                raw_products[pid].get("AvailablePlatforms", [])
                for pid in group if pid in raw_products
            ],
            "plans": sorted({
                plan for pid in group for plan in raw_membership.get(pid, [])
            }),
        }
        for group in identity_groups if len(group) > 1
    ]
    return {
        "raw_product_count": len(raw_products),
        "canonical_game_count": len(snapshot.get("games", [])),
        "canonical_group_count": len(identity_groups),
        "raw_product_to_canonical_count": len(product_to_canonical),
        "plan_counts_after_canonicalization": canonical_counts,
        "multi_sku_group_count": len(canonical_groups),
        "multi_sku_groups": canonical_groups,
        "duplicate_normalized_title_groups": duplicate_groups(
            lambda product_id, product: _normalised_title_for_audit(
                product.get("ProductTitle") or product.get("StoreTitle")
            )
        ),
        "duplicate_xbox_title_id_groups": duplicate_groups(
            lambda product_id, product: str(product.get("XboxTitleId") or "")
        ),
        "duplicate_xcloud_title_id_groups": duplicate_groups(
            lambda product_id, product: str(product.get("XCloudTitleId") or "")
        ),
    }


def _normalised_title_for_audit(value):
    import unicodedata
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[™®©]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())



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
    report["microsoft_product_count"] = len(snapshot.get("raw_products", snapshot["products"]))
    report["microsoft_upcoming_product_count"] = len(snapshot["upcoming_games"])
    report["market"] = market
    report["language"] = language
    identity_audit = build_product_identity_audit(snapshot)
    report["microsoft_canonical_plan_counts"] = identity_audit["plan_counts_after_canonicalization"]
    report["microsoft_multi_sku_group_count"] = identity_audit["multi_sku_group_count"]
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
