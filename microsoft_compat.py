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

def _media_urls(product, field, limit=40):
    """Extract unique HTTPS media URLs while tolerating known Microsoft key casing."""
    result = []
    for media in product.get(field) or []:
        if isinstance(media, str):
            url = media
        elif isinstance(media, dict):
            url = next((
                media.get(key) for key in ("URL", "URI", "Url", "Uri", "url", "uri")
                if isinstance(media.get(key), str) and media.get(key).strip()
            ), None)
        else:
            url = None
        if not isinstance(url, str) or not url.strip():
            continue
        url = "https:" + url if url.startswith("//") else url
        # Microsoft trailer streams can be returned with an http scheme even
        # though the Xbox video host is HTTPS-capable. Upgrade only that
        # Microsoft-owned host to avoid mixed content in the storefront.
        if url.startswith("http://xbox-mbr.xboxlive.com/"):
            url = "https://" + url[len("http://"):]
        if url.startswith("https://") and url not in result:
            result.append(url)
    return result[:limit]


def _screenshots(product):
    return _media_urls(product, "Screenshots")


def _trailer_assets(product):
    """Keep Microsoft video records explicitly classified as trailers."""
    videos = product.get("Videos")
    if isinstance(videos, list):
        result = []
        for video in videos:
            if not isinstance(video, dict):
                continue
            purpose = video.get("VideoPurpose")
            if not isinstance(purpose, str) or purpose.strip().casefold() != "trailer":
                continue
            urls = _media_urls({"items": [video]}, "items", limit=1)
            if not urls:
                continue
            asset = copy.deepcopy(video)
            asset["url"] = urls[0]
            if asset not in result:
                result.append(asset)
        return result[:30]

    # Backward compatibility for catalog responses that still expose Trailers.
    result = []
    for url in _media_urls(product, "Trailers", limit=30):
        result.append({"url": url, "VideoPurpose": "trailer"})
    return result


def _size_bytes(value):
    """Normalize Microsoft's approximate size to a non-negative integer byte count."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def _content_rating_parts(value):
    """Expose the supplied rating system/value without modifying the original payload."""
    candidates = value if isinstance(value, list) else [value]
    system_keys = ("ratingsystem", "ratingsystemname", "system", "systemname")
    value_keys = ("ratingvalue", "rating", "ratingname", "value")
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        keyed = {str(key).casefold(): item for key, item in candidate.items()}
        system = next((keyed[key] for key in system_keys if keyed.get(key) not in (None, "")), None)
        rating = next((keyed[key] for key in value_keys if keyed.get(key) not in (None, "")), None)
        if system is not None or rating is not None:
            return copy.deepcopy(system), copy.deepcopy(rating)
    return None, None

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
        "product_id": product_id,
        "source_product_ids": list(product.get("SourceProductIds") or [product_id]),
        "product_type": product.get("ProductType"),
        "name": name,
        "url": _store_url(name, product_id, language),
        "plans": list(source_game.get("plans", [])),
        "new_plans": list(source_game.get("new_plans", [])),
        "leaving_plans": list(source_game.get("leaving_plans", [])),
        "new_plan_order": dict(source_game.get("new_plan_order", {})),
        "leaving_plan_order": dict(source_game.get("leaving_plan_order", {})),
        "plan_added_dates": dict(item.get("plan_added_dates", {})),
        "leaving_dates": {},
    })
    # These fields belong to Microsoft. An absent value is emitted explicitly so
    # the local DB can clear stale Microsoft-owned data instead of retaining it.
    release, year = _release_date(product.get("OriginalReleaseDate"))
    item["release_date"] = release
    item["year"] = year

    description = product.get("ProductDescriptionShort") or product.get("ProductDescription")
    item["description"] = (
        helpers.short_description(description)
        if isinstance(description, str) and description.strip()
        else None
    )

    for field, source_field in (("developer", "DeveloperName"), ("publisher", "PublisherName")):
        current = product.get(source_field)
        value = current.strip() if isinstance(current, str) else ""
        value = re.sub(r"^\(\s*\d{4}\s*\)\s*", "", value).strip()
        item[field] = value or None

    item["poster_url"] = _image(product, "Image_Poster")
    item["tile_url"] = _image(product, "Image_Tile")
    item["cover_url"] = item["poster_url"] or item["tile_url"]
    item["hero_url"] = _image(product, "Image_Hero")
    item["titled_hero_url"] = _image(product, "Image_TitledHero")
    item["screenshot_urls"] = _screenshots(product)
    if "Videos" in product or "Trailers" in product:
        trailer_assets = _trailer_assets(product)
        item["trailer_urls"] = [asset["url"] for asset in trailer_assets]
        item["trailer_metadata"] = trailer_assets
    item["size_bytes"] = _size_bytes(product.get("ApproximateSizeInBytes"))
    content_rating = copy.deepcopy(product.get("ContentRating"))
    rating_system, rating_value = _content_rating_parts(content_rating)
    item["content_rating"] = content_rating
    item["content_rating_system"] = rating_system
    item["content_rating_value"] = rating_value

    categories = product.get("LocalizedCategories") or product.get("Categories") or []
    item["genres"] = (
        list(dict.fromkeys(v.strip() for v in categories if isinstance(v, str) and v.strip()))
        if isinstance(categories, list) else []
    )
    item["platforms"] = _platforms(product)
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



def _explicit_base_game_reference(product):
    """Read only a direct Microsoft parent/base-game product ID, never a title guess."""
    fields = (
        "ParentProductId", "ParentProductID", "parentProductId",
        "BaseGameProductId", "BaseGameProductID", "baseGameProductId",
    )
    for field in fields:
        value = product.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip().upper(), field
    return None, None


def build_dlc_feed(snapshot):
    """Build the active DLC candidate feed from Microsoft-listed Durable products."""
    durable_rows = snapshot.get("durable_products", [])
    raw_products = snapshot.get("raw_products") or {}
    language = snapshot.get("language") or "en-US"
    if not isinstance(durable_rows, list):
        raise RuntimeError("Microsoft Durable product list must be an array.")

    products = []
    seen_ids = set()
    for source_row in durable_rows:
        if not isinstance(source_row, dict):
            raise RuntimeError("Microsoft Durable product row is invalid.")
        product_id = str(source_row.get("product_id") or "").strip().upper()
        if not product_id or product_id in seen_ids:
            raise RuntimeError("Microsoft Durable product ID is missing or duplicated.")
        product = raw_products.get(product_id) or raw_products.get(source_row.get("product_id"))
        if not isinstance(product, dict):
            raise RuntimeError(f"Microsoft Durable product {product_id} has no raw product record.")
        product_type = str(product.get("ProductType") or "").strip()
        if product_type.casefold() != "durable":
            raise RuntimeError(f"Product {product_id} is not Microsoft ProductType Durable.")

        plans = source_row.get("plans")
        if (
            not isinstance(plans, list)
            or not plans
            or not set(plans).issubset({"essential", "pc", "premium", "ultimate"})
        ):
            raise RuntimeError(f"Durable product {product_id} is not in an active Game Pass plan.")

        item = _microsoft_item(source_row, product, None, language)
        item["product_type"] = "Durable"

        # Resolve only a directly supplied Microsoft parent/base-game ID and
        # only when the referenced product is present as a Game in this snapshot.
        parent_id, parent_field = _explicit_base_game_reference(product)
        raw_by_id = {
            str(raw_id).strip().upper(): raw
            for raw_id, raw in raw_products.items()
            if isinstance(raw, dict)
        }
        parent = raw_by_id.get(parent_id) if parent_id else None
        parent_is_game = (
            isinstance(parent, dict)
            and str(parent.get("ProductType") or "").strip().casefold() == "game"
        )
        if parent_is_game and parent_id != product_id:
            base_game_name = parent.get("ProductTitle") or parent.get("StoreTitle") or ""
            if not isinstance(base_game_name, str) or not base_game_name.strip():
                relation = {
                    "base_game_product_id": None,
                    "base_game_name": None,
                    "base_game_url": None,
                    "base_game_link_status": "unresolved",
                    "base_game_link_source": None,
                }
            else:
                base_game_name = base_game_name.strip()
                base_game_url = _store_url(base_game_name, parent_id, language)
                relation = {
                    "base_game_product_id": parent_id,
                    "base_game_name": base_game_name,
                    "base_game_url": base_game_url,
                    "base_game_link_status": "resolved",
                    "base_game_link_source": "microsoft:" + str(parent_field),
                }
        else:
            relation = {
                "base_game_product_id": None,
                "base_game_name": None,
                "base_game_url": None,
                "base_game_link_status": "unresolved",
                "base_game_link_source": None,
            }

        item.update({
            "entity_type": "dlc",
            "is_game": False,
            "is_dlc": True,
            **relation,
        })
        products.append(item)
        seen_ids.add(product_id)

    products.sort(key=lambda item: (item["name"].casefold(), item["product_id"]))
    plan_counts = {
        plan: sum(plan in (item.get("plans") or []) for item in products)
        for plan in ("essential", "pc", "premium", "ultimate")
    }
    return {
        "source": "Microsoft Xbox Game Pass public catalog",
        "updated_at": snapshot.get("updated_at"),
        "count": len(products),
        "plan_counts": plan_counts,
        "products": products,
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
