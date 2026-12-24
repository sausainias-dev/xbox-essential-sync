"""Convert Microsoft catalog responses to existing site contract."""
from __future__ import annotations
import copy
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import quote
import catalogue_helpers as helpers
from microsoft_catalog import PLAN_ORDER, PASS_IDS, PASS_CONSOLE, PASS_UBISOFT_PC

DATE_PASSES = {
    "essential": (PASS_IDS["essential"],), "pc": (PASS_IDS["pc"],),
    "premium": (PASS_IDS["premium"],),
    "ultimate": (PASS_CONSOLE, PASS_IDS["pc"], PASS_IDS["ultimate"]),
    "ea_play": (PASS_IDS["ea_play"],),
    "ubisoft_classics": (PASS_IDS["ubisoft_classics"], PASS_UBISOFT_PC),
}
PRESERVED_FIELDS = (
    "genres", "game_modes", "game_style", "cover_url", "screenshot_urls",
    "trailer_url", "gameplay_url", "playtime_category", "playtime_hours",
    "community_rating", "community_sentiment", "community_rating_count",
    "community_total", "community_status_counts", "release_date", "developer",
    "publisher", "description", "year", "plan_added_dates", "plan_added_date_sources",
    "plan_added_date_precision", "plan_added_date_platforms",
)

def title_key(value: str) -> str:
    return helpers.normalize_history_title(value)

def _index_previous(items):
    result = defaultdict(list)
    for item in items:
        if isinstance(item, dict) and item.get("name"):
            result[title_key(str(item["name"]))].append(item)
    return result

def _match_previous(item, index, used):
    candidates = [x for x in index.get(title_key(str(item.get("name", ""))), []) if id(x) not in used]
    if not candidates:
        return None
    selected = max(candidates, key=lambda x: len(set(item.get("plans", [])) & set(x.get("plans", []))))
    used.add(id(selected))
    return selected

def _display_date(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.year >= 9990:
        return None
    return parsed.astimezone(timezone.utc).strftime("%b %-d, %Y")

def _release_date(value):
    display = _display_date(value)
    if not display:
        return None, None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    day = parsed.day
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{parsed.strftime('%B')} {day}{suffix}, {parsed.year}", parsed.year

def _pass_date(product, pass_ids, field):
    metadata = product.get("PassMetadataByPassProductId") or {}
    dates = []
    if not isinstance(metadata, dict):
        return None
    for pass_id in pass_ids:
        value = (metadata.get(pass_id) or {}).get(field)
        if not isinstance(value, str):
            continue
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.year < 9990:
            dates.append(parsed.astimezone(timezone.utc))
    return min(dates).strftime("%b %-d, %Y") if dates else None

def _platforms(product):
    source = product.get("AvailablePlatforms")
    if not isinstance(source, list):
        return []
    mapping = {
        "XboxSeriesX": "Xbox Series X|S", "XboxSeriesS": "Xbox Series X|S",
        "XboxOne": "Xbox One", "PC": "PC (Microsoft Windows)",
        "XCloud": "Cloud Gaming", "Handheld": "Handheld",
    }
    return list(dict.fromkeys(mapping[v] for v in source if v in mapping))

def _image(product, *keys):
    aliases = {
        "Image_Tile": "ImageTile",
        "Image_Poster": "ImagePoster",
        "Image_Hero": "ImageHero",
        "Image_TitledHero": "ImageTitledHero",
    }
    for key in keys:
        for candidate in (key, aliases.get(key)):
            if not candidate:
                continue
            value = product.get(candidate)
            if isinstance(value, dict):
                url = value.get("URL") or value.get("URI")
                if isinstance(url, str) and url:
                    return "https:" + url if url.startswith("//") else url
    return None

def _screenshots(product):
    result = []
    for shot in product.get("Screenshots") or []:
        if not isinstance(shot, dict):
            continue
        url = shot.get("URL") or shot.get("URI")
        if isinstance(url, str) and url:
            url = "https:" + url if url.startswith("//") else url
            if url.startswith("https://") and url not in result:
                result.append(url)
    return result[:40]

def _store_url(name, product_id, language):
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "game"
    locale = language.replace("_", "-")
    return f"https://www.xbox.com/{quote(locale, safe='-')}/games/store/{slug}/{quote(product_id, safe='')}"


def _microsoft_item(source_game, product, old, language):
    item = {}
    if old:
        for field in PRESERVED_FIELDS:
            if field in old:
                item[field] = copy.deepcopy(old[field])
    name = str(source_game["name"]).strip()
    product_id = str(source_game["product_id"])
    item.update({
        "name": name,
        "url": _store_url(name, product_id, language),
        "plans": list(source_game.get("plans", [])),
        "new_plans": list(source_game.get("new_plans", [])),
        "leaving_plans": list(source_game.get("leaving_plans", [])),
        "new_plan_order": dict(source_game.get("new_plan_order", {})),
        "leaving_plan_order": dict(source_game.get("leaving_plan_order", {})),
        "plan_added_dates": dict(item.get("plan_added_dates", {})),
        "leaving_dates": copy.deepcopy((old or {}).get("leaving_dates", {})),
    })
    release, year = _release_date(product.get("OriginalReleaseDate"))
    if release and not item.get("release_date"):
        item["release_date"] = release
    if year and not item.get("year"):
        item["year"] = year
    if not item.get("description"):
        description = product.get("ProductDescriptionShort") or product.get("ProductDescription")
        if isinstance(description, str) and description.strip():
            item["description"] = helpers.short_description(description)
    if not item.get("developer") and isinstance(product.get("DeveloperName"), str):
        item["developer"] = product["DeveloperName"].strip() or None
    if not item.get("publisher") and isinstance(product.get("PublisherName"), str):
        item["publisher"] = product["PublisherName"].strip() or None
    if not item.get("cover_url"):
        item["cover_url"] = _image(product, "Image_Poster", "Image_Tile")
    if not item.get("screenshot_urls"):
        shots = _screenshots(product)
        if shots:
            item["screenshot_urls"] = shots
    if not item.get("genres"):
        categories = product.get("LocalizedCategories") or product.get("Categories") or []
        if isinstance(categories, list):
            item["genres"] = list(dict.fromkeys(v.strip() for v in categories if isinstance(v, str) and v.strip()))
    platforms = _platforms(product)
    if platforms:
        item["platforms"] = platforms
    sources = item.setdefault("plan_added_date_sources", {})
    precision = item.setdefault("plan_added_date_precision", {})
    date_platforms = item.setdefault("plan_added_date_platforms", {})
    for plan in item["plans"]:
        if not item["plan_added_dates"].get(plan):
            added = _pass_date(product, DATE_PASSES.get(plan, ()), "EntryDateUTC")
            if added:
                item["plan_added_dates"][plan] = added
                sources[plan] = "Microsoft PassMetadataByPassProductId"
                precision[plan] = "day"
        leaving = _pass_date(product, DATE_PASSES.get(plan, ()), "ExitDateUTC")
        if leaving and plan in item["leaving_plans"] and not item["leaving_dates"].get(plan):
            item["leaving_dates"][plan] = leaving
    item["plan_added_dates"] = {k:v for k,v in item["plan_added_dates"].items() if k in item["plans"] and v}
    item["leaving_dates"] = {k:v for k,v in item["leaving_dates"].items() if k in item["leaving_plans"] and v}
    item["plan_added_date_sources"] = {k:v for k,v in sources.items() if k in item["plan_added_dates"]}
    item["plan_added_date_precision"] = {k:v for k,v in precision.items() if k in item["plan_added_dates"]}
    item["plan_added_date_platforms"] = {k:v for k,v in date_platforms.items() if k in item["plan_added_dates"]}
    return helpers.normalise(item)

def build_upcoming_feed(snapshot, previous_catalog):
    """Build only Microsoft's official Coming Soon list; previous data is metadata cache only."""
    catalog_index = _index_previous(previous_catalog.get("games", []))
    used_catalog = set()
    products = snapshot["products"]
    games = []
    seen = set()

    for source_game in snapshot.get("upcoming_games", []):
        if "ultimate" not in source_game.get("plans", []):
            continue
        product_id = source_game.get("product_id")
        product = products.get(product_id)
        if not product:
            raise RuntimeError(f"Microsoft upcoming product {product_id!r} has no hydrated record.")
        old = _match_previous(source_game, catalog_index, used_catalog)
        converted = _microsoft_item(
            dict(source_game, new_plans=[], leaving_plans=[]),
            product, old, snapshot["language"],
        )
        converted["availability_date"] = _display_date(source_game.get("availability_date")) or "TBD"
        converted["availability_date_type"] = "arrives" if converted["availability_date"] != "TBD" else "tbd"
        for key in ("url", "plans", "new_plans", "leaving_plans", "new_plan_order", "leaving_plan_order"):
            converted.pop(key, None)
        key = title_key(converted.get("name", ""))
        if key and key not in seen:
            seen.add(key)
            games.append(converted)

    games.sort(key=lambda game: game.get("name", "").casefold())
    return {
        "source": "Microsoft Xbox Game Pass public catalog",
        "updated_at": snapshot["updated_at"],
        "count": len(games),
        "games": games,
    }



def build_catalog(snapshot, previous_catalog, upcoming_feed):
    old_index = _index_previous(previous_catalog.get("games", []))
    used, converted_games = set(), []
    products = snapshot["products"]
    for source_game in snapshot.get("games", []):
        old = _match_previous(source_game, old_index, used)
        converted_games.append(_microsoft_item(
            source_game, products[source_game["product_id"]], old, snapshot["language"]
        ))
    converted_games.sort(key=lambda g:g["name"].casefold())
    counts = {plan:sum(plan in g["plans"] for g in converted_games) for plan in PLAN_ORDER}
    if counts != snapshot["service_counts"]:
        raise RuntimeError(f"Converted plan counts differ from source counts: {counts} != {snapshot['service_counts']}")
    genre_counts = {}
    for plan in PLAN_ORDER:
        values = Counter(genre for game in converted_games if plan in game["plans"] for genre in game.get("genres", []))
        genre_counts[plan] = dict(sorted(values.items(), key=lambda p:(-p[1], p[0].casefold())))
    service_pages = copy.deepcopy(previous_catalog.get("service_pages", {}))
    ultimate = service_pages.setdefault("ultimate", {})
    ultimate_games = [g for g in converted_games if "ultimate" in g["plans"]]
    ultimate["available_count"] = counts["ultimate"]
    ultimate["genre_counts"] = genre_counts["ultimate"]
    ultimate["available_games"] = [
        {"name":g["name"], **({"year":g["year"]} if g.get("year") else {})} for g in ultimate_games
    ]
    ultimate["upcoming_games"] = copy.deepcopy(upcoming_feed["games"])
    ultimate["coming_soon"] = [
        {"name":g["name"], **({"year":g["year"]} if g.get("year") else {}),
         "date_label":g.get("availability_date","TBD"), "date_type":g.get("availability_date_type","tbd")}
        for g in upcoming_feed["games"]
    ]
    ultimate["new_releases"] = [
        {"name":g["name"], **({"year":g["year"]} if g.get("year") else {}),
         "date_label":g.get("plan_added_dates",{}).get("ultimate",""), "date_type":"added"}
        for g in converted_games if "ultimate" in g.get("new_plans",[])
    ]
    ultimate["leaving_soon"] = [
        {"name":g["name"], **({"year":g["year"]} if g.get("year") else {}),
         "date_label":g.get("leaving_dates",{}).get("ultimate",""), "date_type":"leaves"}
        for g in converted_games if "ultimate" in g.get("leaving_plans",[])
    ]
    coverage = dict(previous_catalog.get("addition_date_coverage",{}))
    coverage["microsoft_pass_date_games"] = sum(bool(g.get("plan_added_dates")) for g in converted_games)
    return {
        "source":"Microsoft Xbox Game Pass public catalog",
        "source_pages":{p:f"https://www.xbox.com/{snapshot['language']}/xbox-game-pass/games" for p in PLAN_ORDER},
        "updated_at":snapshot["updated_at"], "service_counts":counts,
        "genre_counts":genre_counts, "service_pages":service_pages,
        "game_count_unique":len(converted_games), "games":converted_games,
        "addition_date_coverage":coverage,
    }



def build_added_dates_index(catalog):
    """Publish a compact date index derived exclusively from Microsoft pass metadata."""
    games = {}
    for game in catalog.get("games", []):
        url = game.get("url")
        dates = game.get("plan_added_dates") or {}
        if not url or not isinstance(dates, dict) or not dates:
            continue
        games[url] = {
            "plan_added_dates": dates,
            "plan_added_date_sources": game.get("plan_added_date_sources", {}),
            "plan_added_date_precision": game.get("plan_added_date_precision", {}),
            "plan_added_date_platforms": game.get("plan_added_date_platforms", {}),
        }
    return {
        "source": "Microsoft PassMetadataByPassProductId",
        "updated_at": catalog.get("updated_at"),
        "games": games,
    }



def compare_catalogs(old_catalog, new_catalog, old_upcoming, new_upcoming):
    def index(items):
        result = defaultdict(list)
        for item in items:
            result[title_key(str(item.get("name","")))].append(item)
        return result
    old_games,new_games = old_catalog.get("games",[]),new_catalog.get("games",[])
    old_idx,new_idx = index(old_games),index(new_games)
    old_keys,new_keys = set(old_idx),set(new_idx)
    common = old_keys & new_keys
    diffs,samples = Counter(),defaultdict(list)
    for key in common:
        before=set(old_idx[key][0].get("plans",[]))
        after=set(new_idx[key][0].get("plans",[]))
        for plan in before ^ after:
            diffs[plan]+=1
            if len(samples[plan])<20:
                samples[plan].append(new_idx[key][0].get("name",key))
    old_up,new_up = index(old_upcoming.get("games",[])),index(new_upcoming.get("games",[]))
    old_up_keys,new_up_keys = set(old_up),set(new_up)
    fields=("description","cover_url","screenshot_urls","genres","game_modes","game_style","playtime_hours","community_rating")
    old_counts,new_counts=old_catalog.get("service_counts",{}),new_catalog.get("service_counts",{})
    return {
        "baseline_source":old_catalog.get("source"),"candidate_source":new_catalog.get("source"),
        "baseline_updated_at":old_catalog.get("updated_at"),"candidate_updated_at":new_catalog.get("updated_at"),
        "baseline_game_count_unique":len(old_games),"candidate_game_count_unique":len(new_games),
        "unique_title_match_count":len(common),"baseline_only_title_count":len(old_keys-new_keys),
        "candidate_only_title_count":len(new_keys-old_keys),
        "baseline_only_titles":sorted([old_idx[k][0].get("name",k) for k in old_keys-new_keys],key=str.casefold),
        "candidate_only_titles":sorted([new_idx[k][0].get("name",k) for k in new_keys-old_keys],key=str.casefold),
        "baseline_service_counts":old_counts,"candidate_service_counts":new_counts,
        "service_count_deltas":{p:new_counts.get(p,0)-old_counts.get(p,0) for p in PLAN_ORDER},
        "plan_membership_mismatch_counts":dict(diffs),"plan_membership_mismatch_samples":dict(samples),
        "duplicate_normalized_titles":{"baseline":sum(len(v)>1 for v in old_idx.values()),"candidate":sum(len(v)>1 for v in new_idx.values())},
        "baseline_upcoming_count":old_upcoming.get("count",len(old_upcoming.get("games",[]))),
        "candidate_upcoming_count":new_upcoming.get("count",len(new_upcoming.get("games",[]))),
        "upcoming_title_match_count":len(old_up_keys & new_up_keys),
        "baseline_only_upcoming_titles":sorted([old_up[k][0].get("name",k) for k in old_up_keys-new_up_keys],key=str.casefold),
        "candidate_only_upcoming_titles":sorted([new_up[k][0].get("name",k) for k in new_up_keys-old_up_keys],key=str.casefold),
        "candidate_metadata_coverage":{f:sum(bool(g.get(f)) for g in new_games) for f in fields},
        "safe_to_switch_automatically":False,
        "note":"Baseline is last successful GameScriptions snapshot, not a live scrape: GitHub Actions currently receives Cloudflare verification. Shadow-only comparison; production is unchanged.",
    }

def render_report(report):
    lines=[
        "# Microsoft catalog shadow comparison","",
        f"- Baseline: **{report['baseline_source']}** ({report['baseline_updated_at']})",
        f"- Candidate: **{report['candidate_source']}** ({report['candidate_updated_at']})",
        f"- Unique games: **{report['baseline_game_count_unique']} → {report['candidate_game_count_unique']}**",
        f"- Matched normalized titles: **{report['unique_title_match_count']}**",
        f"- Baseline-only / candidate-only: **{report['baseline_only_title_count']} / {report['candidate_only_title_count']}**","",
        "## Service counts","","| Plan | Baseline | Microsoft | Delta |","|---|---:|---:|---:|",
    ]
    for plan in PLAN_ORDER:
        before=report["baseline_service_counts"].get(plan,0)
        after=report["candidate_service_counts"].get(plan,0)
        lines.append(f"| {plan} | {before} | {after} | {after-before:+d} |")
    lines += ["","## Membership and upcoming","",
        f"- Plan membership mismatches: {report['plan_membership_mismatch_counts']}",
        f"- Upcoming titles: **{report['baseline_upcoming_count']} → {report['candidate_upcoming_count']}**",
        f"- Matched upcoming titles: **{report['upcoming_title_match_count']}**","",
        "## Metadata coverage","","| Field | Filled |","|---|---:|"]
    for field,count in report["candidate_metadata_coverage"].items():
        lines.append(f"| {field} | {count} / {report['candidate_game_count_unique']} |")
    lines += ["","## Cutover status","","Not approved for automatic publication. This report is shadow-only. Production JSON, HTML and main are unchanged.","",report["note"],"","## Microsoft-only titles (first 120)",""]
    lines.extend(f"- {name}" for name in report["candidate_only_titles"][:120])
    lines += ["","## Baseline-only titles (first 120)",""]
    lines.extend(f"- {name}" for name in report["baseline_only_titles"][:120])
    return "\n".join(lines)+"\n"
