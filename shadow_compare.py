#!/usr/bin/env python3
"""Generate a read-only shadow Microsoft catalog and compare it to the last site snapshot."""
from __future__ import annotations

import json
import re
from pathlib import Path

from microsoft_catalog import MicrosoftCatalog
from microsoft_compat import (
    build_legacy_catalog, build_upcoming_feed, compare_catalogs, render_report, title_key,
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
    """Report SKU relationships, raw list membership and pass-date membership evidence."""
    from microsoft_catalog import derive_pass_memberships

    raw_products = snapshot.get("raw_products", snapshot.get("products", {}))
    raw_membership = snapshot.get("raw_membership", {})
    product_to_canonical = snapshot.get("product_to_canonical", {})
    identity_groups = snapshot.get("identity_groups", [])
    products = snapshot.get("products", {})
    game_by_id = {game["product_id"]: game for game in snapshot.get("games", [])}

    def duplicate_groups(key_fn):
        groups = {}
        for product_id, product in raw_products.items():
            key = key_fn(product_id, product)
            if not key:
                continue
            groups.setdefault(key, []).append(product_id)
        return [
            {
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
            }
            for key, ids in groups.items() if len(ids) > 1
        ]

    list_membership = {}
    for canonical_id, product in products.items():
        list_membership[canonical_id] = sorted({
            plan
            for product_id, mapped_id in product_to_canonical.items()
            if mapped_id == canonical_id
            for plan in raw_membership.get(product_id, [])
        })

    product_records = []
    derived_counts = {
        "essential": 0, "pc": 0, "premium": 0, "ea_play": 0, "ubisoft_classics": 0
    }
    source_list_counts = dict(snapshot.get("service_counts", {}))
    pass_vs_list_mismatches = {
        plan: {"list_only": 0, "pass_only": 0, "samples": []}
        for plan in derived_counts
    }

    for product_id, product in products.items():
        derived = derive_pass_memberships(product)
        list_plans = set(list_membership.get(product_id, []))
        pass_plans = set(derived["plans"])
        if derived["ea_play"]:
            pass_plans.add("ea_play")
        if derived["ubisoft_classics"]:
            pass_plans.add("ubisoft_classics")
        for plan in derived_counts:
            if plan in pass_plans:
                derived_counts[plan] += 1
            if (plan in list_plans) != (plan in pass_plans):
                kind = "list_only" if plan in list_plans else "pass_only"
                pass_vs_list_mismatches[plan][kind] += 1
                if len(pass_vs_list_mismatches[plan]["samples"]) < 40:
                    pass_vs_list_mismatches[plan]["samples"].append({
                        "name": _normalised_title_for_audit(
                            product.get("ProductTitle") or product.get("StoreTitle")
                        ),
                        "product_id": product_id,
                        "list_plans": sorted(list_plans),
                        "pass_plans": sorted(pass_plans),
                        "platforms": product.get("AvailablePlatforms", []),
                        "product_type": product.get("ProductType"),
                        "is_ea_play": bool(product.get("IsEAPlay")),
                        "pass_ids": derived["pass_ids"],
                    })
        game = game_by_id.get(product_id, {})
        pass_metadata = product.get("PassMetadataByPassProductId") or {}
        pass_dates = {}
        for pass_id, dates in pass_metadata.items():
            if isinstance(dates, dict):
                pass_dates[pass_id] = {
                    "entry": dates.get("EntryDateUTC"),
                    "exit": dates.get("ExitDateUTC"),
                }
        product_records.append({
            "product_id": product_id,
            "canonical_name": game.get("name") or product.get("ProductTitle") or product.get("StoreTitle"),
            "source_titles": product.get("SourceProductIds", [product_id]),
            "product_type": product.get("ProductType"),
            "is_ea_play": bool(product.get("IsEAPlay")),
            "platforms": product.get("AvailablePlatforms", []),
            "xbox_title_id": product.get("XboxTitleId"),
            "xcloud_title_id": product.get("XCloudTitleId"),
            "list_plans": sorted(list_plans),
            "pass_derived_plans": sorted(pass_plans),
            "pass_dates": pass_dates,
        })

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
        "product_type_excluded_count": snapshot.get("product_type_excluded_count", 0),
        "product_type_excluded_sample": snapshot.get("product_type_excluded_sample", {}),
        "canonical_game_count": len(snapshot.get("games", [])),
        "canonical_group_count": len(identity_groups),
        "raw_product_to_canonical_count": len(product_to_canonical),
        "source_list_plan_counts": source_list_counts,
        "pass_derived_plan_counts": derived_counts,
        "pass_vs_list_membership_mismatches": pass_vs_list_mismatches,
        "products": product_records,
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
    report["microsoft_canonical_plan_counts"] = identity_audit["source_list_plan_counts"]
    report["microsoft_multi_sku_group_count"] = identity_audit["multi_sku_group_count"]
    report["microsoft_product_type_excluded_count"] = identity_audit["product_type_excluded_count"]
    report["microsoft_pass_derived_plan_counts"] = identity_audit["pass_derived_plan_counts"]
    report["microsoft_pass_vs_list_membership_mismatches"] = {
        plan: {key: value for key, value in details.items() if key != "samples"}
        for plan, details in identity_audit["pass_vs_list_membership_mismatches"].items()
    }
    report["microsoft_xbox_title_id_duplicate_groups"] = len(identity_audit["duplicate_xbox_title_id_groups"])
    report["microsoft_title_duplicate_groups"] = len(identity_audit["duplicate_normalized_title_groups"])

    candidate_by_key = {
        title_key(game.get("name", "")): game
        for game in candidate.get("games", [])
    }
    product_audit_by_name = {
        title_key(item.get("canonical_name", "")): item
        for item in identity_audit["products"]
    }
    plan_mismatch_details = {plan: [] for plan in ("pc", "ea_play", "ubisoft_classics")}
    for old_game in baseline_catalog.get("games", []):
        key = title_key(old_game.get("name", ""))
        new_game = candidate_by_key.get(key)
        if not new_game:
            continue
        product_audit = product_audit_by_name.get(
            title_key(new_game.get("name", "")), {}
        )
        for plan in plan_mismatch_details:
            old_has = plan in old_game.get("plans", [])
            new_has = plan in new_game.get("plans", [])
            if old_has == new_has:
                continue
            plan_mismatch_details[plan].append({
                "baseline_name": old_game.get("name"),
                "microsoft_name": new_game.get("name"),
                "baseline_plans": old_game.get("plans", []),
                "microsoft_plans": new_game.get("plans", []),
                "product_id": new_game.get("product_id"),
                "platforms": product_audit.get("platforms", []),
                "product_type": product_audit.get("product_type"),
                "is_ea_play": product_audit.get("is_ea_play", False),
                "pass_derived_plans": product_audit.get("pass_derived_plans", []),
                "pass_dates": product_audit.get("pass_dates", {}),
            })
    report["plan_membership_mismatch_details"] = plan_mismatch_details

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
