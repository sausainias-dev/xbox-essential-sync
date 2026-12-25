"""Convert Microsoft catalog responses to existing site contract."""
from __future__ import annotations
import copy
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import quote
import catalogue_helpers as helpers
from microsoft_catalog import PLAN_ORDER, PASS_IDS, PASS_CONSOLE, PASS_UBISOFT_PC, _related_product_ids

DATE_PASSES = {
    "essential": (PASS_IDS["essential"],), "pc": (PASS_IDS["pc"],),
    "premium": (PASS_IDS["premium"],),
    "ultimate": (PASS_CONSOLE, PASS_IDS["pc"], PASS_IDS["ultimate"]),
    "ea_play": (PASS_IDS["ea_play"],),
    "ubisoft_classics": (PASS_IDS["ubisoft_classics"], PASS_UBISOFT_PC),
}
PRESERVED_FIELDS = (
    # Preserve only local community/editorial fields not owned by Microsoft's Store API.
    "game_modes", "game_style",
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
    """Reuse legacy data only by product ID or one exact title/year match."""
    all_candidates = [
        candidate
        for group in index.values()
        for candidate in group
        if id(candidate) not in used
    ]
    product_id = str(item.get("product_id") or "").strip().upper()
    if product_id:
        by_id = [
            candidate for candidate in all_candidates
            if str(candidate.get("product_id") or "").strip().upper() == product_id
        ]
        if len(by_id) == 1:
            selected = by_id[0]
            used.add(id(selected))
            return selected

    title = title_key(str(item.get("name", "")))
    candidates = [
        candidate for candidate in index.get(title, [])
        if id(candidate) not in used
    ]
    if not candidates:
        return None

    source_year = item.get("year")
    try:
        source_year = int(source_year) if source_year not in (None, "") else None
    except (TypeError, ValueError):
        source_year = None
    if source_year is None and isinstance(product, dict):
        raw_date = product.get("OriginalReleaseDate")
        if isinstance(raw_date, str):
            match = re.match(r"^(\d{4})-", raw_date.strip())
            if match and int(match.group(1)) < 9990:
                source_year = int(match.group(1))
    if source_year is None:
        return None

    same_year = []
    for candidate in candidates:
        candidate_year = candidate.get("year") or candidate.get("release_year")
        try:
            candidate_year = int(candidate_year) if candidate_year not in (None, "") else None
        except (TypeError, ValueError):
            candidate_year = None
        if candidate_year == source_year:
            same_year.append(candidate)
    if len(same_year) != 1:
        return None

    selected = same_year[0]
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

def _media_url(value):
    if isinstance(value, dict):
        value = value.get("URL") or value.get("URI") or value.get("Url") or value.get("Uri")
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.startswith("//"):
        value = "https:" + value
    return value if value.startswith("https://") else None


def _screenshots(product):
    result = []
    for shot in product.get("Screenshots") or []:
        url = _media_url(shot)
        if url and url not in result:
            result.append(url)
    return result[:40]


def _all_images(product):
    result = []
    known = (
        ("poster", ("Image_Poster", "ImagePoster")),
        ("tile", ("Image_Tile", "ImageTile")),
        ("hero", ("Image_Hero", "ImageHero")),
        ("titled_hero", ("Image_TitledHero", "ImageTitledHero")),
    )
    for kind, keys in known:
        url = _media_url(next((product.get(key) for key in keys if product.get(key)), None))
        if url and all(item["url"] != url for item in result):
            result.append({"kind": kind, "url": url, "source": "Microsoft"})
    for key, value in product.items():
        if not str(key).casefold().startswith("image"):
            continue
        url = _media_url(value)
        if url and all(item["url"] != url for item in result):
            result.append({
                "kind": re.sub(r"[^a-z0-9]+", "_", str(key).casefold()).strip("_"),
                "url": url,
                "source": "Microsoft",
            })
    return result[:24]


def _trailers(product):
    """Normalize Microsoft's FormatURL HLS/DASH trailer records.

    Microsoft MobileDetailsForConsole returns an array such as:
    {Caption, PreviewImageURL, FormatURL: {Hls, Dash, Smooth}}.
    Prefer HLS (broad native/browser support via HLS.js), retain DASH as a
    fallback link, and never manufacture a trailer URL from another field.
    """
    source = product.get("Trailers") or []
    if isinstance(source, dict):
        for key in ("Items", "items", "Trailers", "trailers", "Results", "results"):
            if isinstance(source.get(key), list):
                source = source[key]
                break
        else:
            source = [source]
    if not isinstance(source, list):
        return []

    result = []
    seen = set()
    for entry in source:
        if not isinstance(entry, dict):
            continue

        format_urls = entry.get("FormatURL") or entry.get("FormatUrls") or entry.get("formatUrl") or {}
        if not isinstance(format_urls, dict):
            format_urls = {}

        hls_url = _media_url(
            format_urls.get("Hls") or format_urls.get("HLS")
            or entry.get("Hls") or entry.get("HLS")
        )
        smooth_url = _media_url(
            format_urls.get("Smooth") or entry.get("Smooth")
        )
        dash_url = _media_url(
            format_urls.get("Dash") or format_urls.get("DASH")
            or entry.get("Dash") or entry.get("DASH")
        )
        url = hls_url or smooth_url or dash_url

        # Retain support for other Microsoft trailer shapes if the service
        # adds a direct playback URL to the record.
        if not url:
            for key in ("URL", "URI", "Url", "Uri", "VideoUrl", "TrailerUrl", "StreamUrl", "PlaybackUrl"):
                if entry.get(key):
                    url = _media_url(entry[key])
                    if url:
                        break
        if not url or url in seen:
            continue
        seen.add(url)

        caption = entry.get("Caption")
        title = caption if isinstance(caption, str) and caption.strip() else next((
            entry.get(key) for key in (
                "Title", "Name", "LocalizedTitle", "LocalizedName", "TrailerType", "Type"
            ) if isinstance(entry.get(key), str) and entry.get(key).strip()
        ), "Trailer")
        thumbnail = _media_url(
            entry.get("PreviewImageURL") or entry.get("PreviewImageUrl")
            or entry.get("Thumbnail") or entry.get("ThumbnailUrl")
            or entry.get("PreviewImage") or entry.get("PreviewImageUrl")
            or entry.get("Image") or entry.get("ImageUrl")
        )
        item = {
            "title": str(title).strip()[:180],
            "url": url,
            "type": "hls" if hls_url else ("smooth" if smooth_url else ("dash" if dash_url else "trailer")),
            "source": "Microsoft",
        }
        if dash_url and dash_url != url:
            item["dash_url"] = dash_url
        if smooth_url and smooth_url != url:
            item["smooth_url"] = smooth_url
        if thumbnail:
            item["thumbnail_url"] = thumbnail
        result.append(item)

    return result[:12]


def _content_rating(product):
    """Preserve Microsoft's rating object and expose its board, value and age."""
    raw = product.get("ContentRating")
    if raw in (None, "", [], {}):
        return None, None, None, None

    system = value = None
    age = None
    candidates = raw if isinstance(raw, list) else [raw]
    for entry in candidates:
        if isinstance(entry, str):
            match = re.match(r"^\s*(ESRB|PEGI|IARC|USK|CERO|ACB)\s*[:\-]\s*(.+?)\s*$", entry, re.I)
            if match:
                system = system or match.group(1).upper()
                value = value or match.group(2).strip()
            elif not value:
                value = entry.strip()
            continue
        if not isinstance(entry, dict):
            continue

        for key in ("RatingSystem", "RatingSystemName", "System", "Board", "RatingBoard", "Organization"):
            candidate = entry.get(key)
            if isinstance(candidate, str) and candidate.strip():
                system = system or candidate.strip()

        # LongName is the Microsoft display label (for example "PEGI 12" or
        # "ESRB Teen"). Prefer it over the longer legal/consumer description.
        for key in ("LongName", "RatingValue", "Rating", "DisplayRating", "Name", "Value"):
            candidate = entry.get(key)
            if isinstance(candidate, str) and candidate.strip():
                value = value or candidate.strip()
            elif isinstance(candidate, dict):
                nested = candidate.get("Value") or candidate.get("Name") or candidate.get("Description")
                if isinstance(nested, str) and nested.strip():
                    value = value or nested.strip()

        for key in ("Age", "MinimumAge", "MinimumAgeYears"):
            candidate = entry.get(key)
            if isinstance(candidate, bool):
                continue
            if isinstance(candidate, (int, float)) and candidate >= 0:
                age = age or int(candidate)
            elif isinstance(candidate, str) and re.fullmatch(r"\s*\d{1,2}\s*", candidate):
                age = age or int(candidate.strip())

    if value and not system:
        match = re.match(r"^\s*(ESRB|PEGI|IARC|USK|CERO|ACB)\s*[:\-]?\s*(.+?)\s*$", value, re.I)
        if match:
            system, value = match.group(1).upper(), match.group(2).strip()
    elif value and system:
        prefix = re.match(r"^\s*" + re.escape(system) + r"\s*[:\-]?\s*(.+?)\s*$", value, re.I)
        if prefix:
            value = prefix.group(1).strip()

    return copy.deepcopy(raw), system, value, age


def _size_bytes(product):
    value = product.get("ApproximateSizeInBytes")
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if 0 < parsed < 10**14 else None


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
    # Microsoft is authoritative for core product facts. The previous published
    # snapshot is only a research-metadata cache and never overrides fresh API data.
    release, year = _release_date(product.get("OriginalReleaseDate"))
    item["release_date"] = release
    item["year"] = year

    description = product.get("ProductDescriptionShort") or product.get("ProductDescription")
    item["description"] = (
        helpers.short_description(description)
        if isinstance(description, str) and description.strip() else None
    )

    for field, source_field in (("developer", "DeveloperName"), ("publisher", "PublisherName")):
        current = product.get(source_field)
        value = current.strip() if isinstance(current, str) else ""
        value = re.sub(r"^\(\s*\d{4}\s*\)\s*", "", value).strip()
        item[field] = value or None

    # These are Microsoft-owned fields. Explicit empty values clear stale
    # hand-entered artwork/media so the live Store response remains authoritative.
    item["cover_url"] = _image(product, "Image_Poster", "Image_Tile")
    item["image_hero_url"] = _image(product, "Image_Hero")
    item["image_titled_hero_url"] = _image(product, "Image_TitledHero")
    item["images"] = _all_images(product)
    item["screenshot_urls"] = _screenshots(product)
    item["trailers"] = _trailers(product)
    item["microsoft_trailers_raw"] = copy.deepcopy(product.get("Trailers") or [])
    item["trailer_url"] = None
    item["gameplay_url"] = None
    item["approximate_size_bytes"] = _size_bytes(product)
    rating_raw, rating_system, rating_value, rating_age = _content_rating(product)
    item["content_rating"] = rating_raw
    item["content_rating_system"] = rating_system
    item["content_rating_value"] = rating_value
    item["content_rating_age"] = rating_age
    item["microsoft_product_type"] = str(product.get("ProductType") or "Game")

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

def build_upcoming_feed(snapshot, previous_catalog=None):
    """Build only Microsoft's official Coming Soon list; previous data is metadata cache only."""
    catalog_index = _index_previous((previous_catalog or {}).get("games", []))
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



def build_catalog(snapshot, previous_catalog=None, upcoming_feed=None):
    old_index = _index_previous((previous_catalog or {}).get("games", []))
    used, converted_games = set(), []
    products = snapshot["products"]
    for source_game in snapshot.get("games", []):
        old = _match_previous(source_game, old_index, used, products.get(source_game.get('product_id')))
        converted_games.append(_microsoft_item(
            source_game, products[source_game["product_id"]], old, snapshot["language"]
        ))
    converted_games.sort(key=lambda g:g["name"].casefold())

    # Attach only Microsoft-explicit related Game product IDs which also resolve
    # to another current, hydrated Game record in this catalogue.
    converted_by_id = {
        str(game.get("product_id") or "").strip().upper(): game
        for game in converted_games
    }
    product_to_canonical = snapshot.get("product_to_canonical") or {}
    for game in converted_games:
        product_id = str(game.get("product_id") or "").strip().upper()
        source_product = products.get(game.get("product_id"))
        related_rows = []
        seen_related = set()
        if isinstance(source_product, dict):
            for related_source_id in _related_product_ids(source_product):
                canonical_id = product_to_canonical.get(related_source_id, related_source_id)
                canonical_id = str(canonical_id or "").strip().upper()
                related_game = converted_by_id.get(canonical_id)
                if not canonical_id or canonical_id == product_id or not related_game or canonical_id in seen_related:
                    continue
                seen_related.add(canonical_id)
                related_rows.append({
                    "product_id": canonical_id,
                    "name": related_game.get("name"),
                    "url": related_game.get("url"),
                })
        game["related_games"] = related_rows

    converted_dlc = []
    for source_dlc in snapshot.get("gamepass_dlc", []):
        product_id = str(source_dlc.get("product_id") or "")
        product = source_dlc.get("product")
        if not product_id or not isinstance(product, dict):
            raise RuntimeError("Microsoft Game Pass DLC is missing its product ID or hydrated product.")
        dlc_item = _microsoft_item({
            "name": source_dlc.get("name") or _product_title(product),
            "product_id": product_id,
            "plans": list(source_dlc.get("plans") or []),
            "new_plans": [],
            "leaving_plans": [],
        }, product, None, snapshot["language"])
        dlc_item.update({
            "entity_type": "dlc",
            "is_dlc": True,
            "is_game": False,
            "microsoft_product_type": str(source_dlc.get("product_type") or "Durable"),
            "base_game_product_id": source_dlc.get("base_game_product_id"),
            "base_game_name": source_dlc.get("base_game_name"),
            "base_game_url": (
                _store_url(
                    str(source_dlc.get("base_game_name")),
                    str(source_dlc.get("base_game_product_id")),
                    snapshot["language"],
                )
                if source_dlc.get("base_game_name") and source_dlc.get("base_game_product_id")
                else None
            ),
        })
        converted_dlc.append(dlc_item)
    converted_dlc.sort(key=lambda item: (item["name"].casefold(), item["product_id"]))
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
        "gamepass_dlc": converted_dlc,
        "gamepass_dlc_count": len(converted_dlc),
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
