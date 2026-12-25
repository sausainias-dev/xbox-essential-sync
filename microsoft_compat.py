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
    # Editorial/research enrichment not currently exposed by Microsoft's API.
    # All catalogue identity, membership and core product metadata comes from Microsoft.
    "game_modes", "game_style", "trailer_url", "gameplay_url",
    "playtime_category", "playtime_hours", "community_rating",
    "community_sentiment", "community_rating_count", "community_total",
    "community_status_counts",
)

def title_key(value: str) -> str:
    return helpers.normalize_history_title(value)

def _index_previous(items):
    result = defaultdict(list)
    for item in items:
        if isinstance(item, dict) and item.get("name"):
            result[title_key(str(item["name"]))].append(item)
    return result

def _match_previous(item, index, used, product=None):
    """Reuse research metadata only for an unambiguous same-title/year match."""
    candidates = [x for x in index.get(title_key(str(item.get("name", ""))), []) if id(x) not in used]
    if not candidates:
        return None

    source_year = item.get("year") if isinstance(item.get("year"), int) else None
    if source_year is None and isinstance(product, dict):
        raw_date = product.get("OriginalReleaseDate")
        if isinstance(raw_date, str):
            match = re.match(r"^(\d{4})-", raw_date.strip())
            if match and int(match.group(1)) < 9990:
                source_year = int(match.group(1))
    if source_year is not None:
        same_year = [x for x in candidates if int(x.get("year") or x.get("release_year") or 0) == source_year]
        if len(same_year) == 1:
            selected = same_year[0]
            used.add(id(selected))
            return selected
        if same_year:
            candidates = same_year
        else:
            # Do not let an old edition's researched data leak onto another year.
            return None

    if len(candidates) == 1:
        selected = candidates[0]
        used.add(id(selected))
        return selected

    scored = []
    source_plans = set(item.get("plans", []))
    source_platforms = {str(x).casefold() for x in item.get("platforms", [])}
    for candidate in candidates:
        overlap = len(source_plans & set(candidate.get("plans", [])))
        candidate_platforms = {str(x).casefold() for x in candidate.get("platforms", [])}
        platform_overlap = len(source_platforms & candidate_platforms)
        scored.append(((overlap, platform_overlap), candidate))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None
    selected = scored[0][1]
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


def _trailer_urls(trailers):
    """Extract only explicit video URL fields; keep raw trailer objects separately."""
    result = []
    url_keys = {
        "url", "uri", "videourl", "trailerurl", "mediaurl",
        "streamurl", "downloadurl", "hlsurl", "dashurl",
    }

    def walk(value, depth=0):
        if depth > 5:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                normalized = re.sub(r"[^a-z]", "", str(key).casefold())
                if normalized in url_keys and isinstance(child, str):
                    candidate = "https:" + child if child.startswith("//") else child
                    if candidate.startswith("https://") and candidate not in result:
                        result.append(candidate)
                elif isinstance(child, (dict, list)):
                    walk(child, depth + 1)
        elif isinstance(value, list):
            for child in value:
                walk(child, depth + 1)

    walk(trailers or [])
    return result[:20]


def _content_rating_parts(value):
    """Expose common rating labels without altering Microsoft's original payload."""
    system_keys = ("RatingSystem", "RatingSystemName", "ratingSystem", "AgencyName", "agencyName")
    value_keys = ("RatingValue", "Rating", "rating", "Value", "value")

    def walk(node, depth=0):
        if depth > 5:
            return None, None
        if isinstance(node, dict):
            system = next((node.get(key) for key in system_keys if isinstance(node.get(key), str) and node.get(key).strip()), None)
            rating = next((node.get(key) for key in value_keys if isinstance(node.get(key), str) and node.get(key).strip()), None)
            if system or rating:
                return system, rating
            for key in ("Ratings", "ContentRatings", "RatingInfo", "ContentRating"):
                if key in node:
                    found = walk(node[key], depth + 1)
                    if found != (None, None):
                        return found
        elif isinstance(node, list):
            for child in node:
                found = walk(child, depth + 1)
                if found != (None, None):
                    return found
        return None, None

    return walk(value)


def _microsoft_item(source_game, product, old, language):
    """Build only Microsoft-owned facts; local editorial sources are merged later."""
    name = str(source_game["name"]).strip()
    product_id = str(source_game["product_id"]).strip().upper()
    release, year = _release_date(product.get("OriginalReleaseDate"))

    description = product.get("ProductDescriptionShort") or product.get("ProductDescription")
    description = helpers.short_description(description) if isinstance(description, str) else None

    def clean_person(value):
        if not isinstance(value, str) or not value.strip():
            return None
        return re.sub(r"^\(\s*\d{4}\s*\)\s*", "", value.strip())

    cover = _image(product, "Image_Poster", "Image_Tile")
    hero = _image(product, "Image_Hero")
    titled_hero = _image(product, "Image_TitledHero")
    screenshots = _screenshots(product)
    raw_trailers = copy.deepcopy(product.get("Trailers")) if isinstance(product.get("Trailers"), list) else []
    rating = copy.deepcopy(product.get("ContentRating"))
    rating_system, rating_value = _content_rating_parts(rating)
    platforms = _platforms(product)
    categories = product.get("LocalizedCategories") or product.get("Categories") or []
    genres = list(dict.fromkeys(
        value.strip() for value in categories
        if isinstance(value, str) and value.strip()
    )) if isinstance(categories, list) else []

    item = {
        "product_id": product_id,
        "source_product_ids": list(product.get("SourceProductIds") or [product_id]),
        "name": name,
        "url": _store_url(name, product_id, language),
        "plans": list(source_game.get("plans", [])),
        "new_plans": list(source_game.get("new_plans", [])),
        "leaving_plans": list(source_game.get("leaving_plans", [])),
        "new_plan_order": dict(source_game.get("new_plan_order", {})),
        "leaving_plan_order": dict(source_game.get("leaving_plan_order", {})),
        "plan_added_dates": {},
        "leaving_dates": {},
        "release_date": release,
        "year": year,
        "description": description,
        "developer": clean_person(product.get("DeveloperName")),
        "publisher": clean_person(product.get("PublisherName")),
        "cover_url": cover,
        "hero_url": hero,
        "titled_hero_url": titled_hero,
        "screenshot_urls": screenshots,
        "trailers": raw_trailers,
        "trailer_urls": _trailer_urls(raw_trailers),
        "platforms": platforms,
        "genres": genres,
        "approximate_size_in_bytes": copy.deepcopy(product.get("ApproximateSizeInBytes")),
        # Preserve Microsoft's full source object and its original rating taxonomy.
        "content_rating": rating,
        "content_rating_system": rating_system,
        "content_rating_value": rating_value,
    }

    sources, precision, date_platforms = {}, {}, {}
    for plan in item["plans"]:
        added = _pass_date(product, DATE_PASSES.get(plan, ()), "EntryDateUTC")
        if added:
            item["plan_added_dates"][plan] = added
            sources[plan] = "Microsoft PassMetadataByPassProductId"
            precision[plan] = "day"
        leaving = _pass_date(product, DATE_PASSES.get(plan, ()), "ExitDateUTC")
        if leaving and plan in item["leaving_plans"]:
            item["leaving_dates"][plan] = leaving

    item["plan_added_date_sources"] = sources
    item["plan_added_date_precision"] = precision
    item["plan_added_date_platforms"] = date_platforms
    return helpers.normalise(item)


def build_dlc_catalog(snapshot):
    """Convert Microsoft Durable products into the separate active DLC feed."""
    result = []
    for durable in snapshot.get("durable_products", []):
        product = durable.get("_microsoft_product")
        if not isinstance(product, dict):
            raise RuntimeError(f"Microsoft DLC {durable.get('product_id')!r} has no hydrated product.")
        source_game = {
            "product_id": durable["product_id"],
            "name": durable["name"],
            "plans": durable["plans"],
            "new_plans": [],
            "leaving_plans": [],
            "new_plan_order": {},
            "leaving_plan_order": {},
        }
        item = _microsoft_item(source_game, product, None, snapshot["language"])
        item.update({
            "entity_type": "dlc",
            "is_dlc": True,
            "product_type": "Durable",
            "base_game_product_id": durable.get("base_game_product_id"),
            "base_game_name": durable.get("base_game_name"),
            "base_game_url": (
                _store_url(durable.get("base_game_name"), durable.get("base_game_product_id"), snapshot["language"])
                if durable.get("base_game_name") and durable.get("base_game_product_id") else None
            ),
            "microsoft_parent_product_id": durable.get("microsoft_parent_product_id"),
            "relationship_source": durable.get("relationship_source"),
        })
        result.append(item)

    ids = [row.get("product_id") for row in result]
    if len(ids) != len(set(ids)):
        raise RuntimeError("Converted Microsoft DLC feed contains duplicate product IDs.")
    return sorted(result, key=lambda row: (row.get("name", "").casefold(), row.get("product_id", "")))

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
        old = _match_previous(source_game, catalog_index, used_catalog, product)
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
        old = _match_previous(source_game, old_index, used, products.get(source_game.get('product_id')))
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
    ultimate_games = [g for g in converted_games if "ultimate" in g["plans"]]
    ultimate = {
        "slug": "ultimate",
        "name": "Game Pass Ultimate",
        "url": f"https://www.xbox.com/{snapshot['language']}/xbox-game-pass/games",
        "description": "Official Xbox Game Pass Ultimate game catalogue from Microsoft.",
        "available_count": counts["ultimate"],
        "genre_counts": genre_counts["ultimate"],
        "available_games": [
            {"name":g["name"], **({"year":g["year"]} if g.get("year") else {})} for g in ultimate_games
        ],
        "upcoming_games": copy.deepcopy(upcoming_feed["games"]),
        "coming_soon": [
            {"name":g["name"], **({"year":g["year"]} if g.get("year") else {}),
             "date_label":g.get("availability_date","TBD"), "date_type":g.get("availability_date_type","tbd")}
            for g in upcoming_feed["games"]
        ],
        "new_releases": [
            {"name":g["name"], **({"year":g["year"]} if g.get("year") else {}),
             "date_label":g.get("plan_added_dates",{}).get("ultimate",""), "date_type":"added"}
            for g in converted_games if "ultimate" in g.get("new_plans",[])
        ],
        "leaving_soon": [
            {"name":g["name"], **({"year":g["year"]} if g.get("year") else {}),
             "date_label":g.get("leaving_dates",{}).get("ultimate",""), "date_type":"leaves"}
            for g in converted_games if "ultimate" in g.get("leaving_plans",[])
        ],
    }
    service_pages = {"ultimate": ultimate}
    coverage = {
        "microsoft_pass_date_games": sum(bool(g.get("plan_added_dates")) for g in converted_games),
        "catalogue_games": len(converted_games),
    }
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
