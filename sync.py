# Manual sync trigger: 2026-10-31
#!/usr/bin/env python3
"""Build the complete Xbox Game Pass catalog for Subli.one."""
from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

OUT = Path("xbox-essential.json")
USER_AGENT = "Mozilla/5.0 (compatible; SubliXboxCatalog/5.2; +https://github.com/)"
SERVICES = {
    "essential": "https://gamescriptions.com/subscription/service/xbox_essential",
    "pc": "https://gamescriptions.com/subscription/service/xbox_pc",
    "premium": "https://gamescriptions.com/subscription/service/xbox_premium",
    "ultimate": "https://gamescriptions.com/subscription/service/xbox_ultimate",
    "ea_play": "https://gamescriptions.com/subscription/service/xbox_ea_play",
    "ubisoft_classics": "https://gamescriptions.com/subscription/service/xbox_ubisoft_classics",
}
PLAN_ORDER = ("essential", "pc", "premium", "ultimate", "ea_play", "ubisoft_classics")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": USER_AGENT})


def clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def clean_title(value: str) -> tuple[str, int | None]:
    value = clean(value)
    match = re.match(r"^(.*?)\s*\(\s*(\d{4})\s*\)\s*$", value)
    if match:
        return clean(match.group(1)), int(match.group(2))
    return value, None


AVAILABLE_HEADING_SELECTOR = "h1, h2, h3, h4, h5, h6, [role='heading']"
AVAILABLE_COUNT_RE = re.compile(r"\bAvailable\s+Games\s*\(\s*(\d+)\s*\)", re.I)


def _available_count_from_text(value: str | None) -> int | None:
    match = AVAILABLE_COUNT_RE.search(clean(value))
    return int(match.group(1)) if match else None


def expected_count(page) -> int | None:
    headings = page.locator(AVAILABLE_HEADING_SELECTOR)
    for i in range(headings.count()):
        count = _available_count_from_text(headings.nth(i).inner_text())
        if count is not None:
            return count
    return _available_count_from_text(page.locator("body").inner_text())


def wait_for_available_count(
    page,
    plan: str,
    timeout_ms: int = 30000,
    poll_interval_ms: int = 500,
) -> int:
    """Wait for the source's dynamically-rendered Available Games count.

    GameScriptions sometimes renders the PC plan's main list later than
    DOMContentLoaded. Do not treat that transient state as a missing section,
    and never infer the expected count from a partially-rendered table.
    """
    deadline = time.monotonic() + (timeout_ms / 1000)
    while True:
        count = expected_count(page)
        if count is not None:
            return count

        remaining_ms = int((deadline - time.monotonic()) * 1000)
        if remaining_ms <= 0:
            break
        page.wait_for_timeout(min(poll_interval_ms, max(1, remaining_ms)))

    try:
        title = clean(page.title())
    except Exception:
        title = "<unavailable>"
    try:
        body_preview = clean(page.locator("body").inner_text())[:240]
    except Exception:
        body_preview = "<unavailable>"
    raise RuntimeError(
        f"{plan}: could not read Available Games count after {timeout_ms} ms "
        f"(title={title!r}, url={getattr(page, 'url', '<unknown>')!r}, "
        f"body_preview={body_preview!r})"
    )


def available_heading(page):
    headings = page.locator(AVAILABLE_HEADING_SELECTOR)
    for i in range(headings.count()):
        heading = headings.nth(i)
        if _available_count_from_text(heading.inner_text()) is not None:
            return heading
    return None


def best_available_table(page, heading):
    # Prefer the first table after the Available Games heading.
    if heading is not None:
        candidate = heading.locator("xpath=following::table[1]")
        if candidate.count():
            anchors = candidate.locator('a[href*="/game/"]')
            if anchors.count():
                return candidate

    # Fallback: choose the table containing the most game links.
    tables = page.locator("table")
    best = None
    best_count = 0
    for i in range(tables.count()):
        table = tables.nth(i)
        count = table.locator('a[href*="/game/"]').count()
        if count > best_count:
            best = table
            best_count = count
    return best


def collect_table_games(table, page_url: str) -> dict[str, dict]:
    games: dict[str, dict] = {}
    anchors = table.locator('a[href*="/game/"]')
    for i in range(anchors.count()):
        a = anchors.nth(i)
        href = urljoin(page_url, a.get_attribute("href") or "")
        name, year = clean_title(a.inner_text())
        if not href or "/game/" not in href or not name:
            continue
        item = games.setdefault(href, {"name": name, "url": href})
        if year:
            item["year"] = year
    return games


def collect_section_games(page, heading_name: str) -> set[str]:
    headings = page.locator("h2, h3")
    target = None
    for i in range(headings.count()):
        if clean(headings.nth(i).inner_text()).lower() == heading_name.lower():
            target = headings.nth(i)
            break
    if target is None:
        return set()

    # The service pages render these sections as cards/list items. Use the
    # nearest following container/table first, then a bounded DOM fallback.
    container = target.locator("xpath=following::*[self::div or self::section or self::ul or self::table][1]")
    if container.count():
        links = container.locator('a[href*="/game/"]')
        found = set()
        for i in range(links.count()):
            href = links.nth(i).get_attribute("href") or ""
            if "/game/" in href:
                found.add(urljoin(page.url, href))
        if found:
            return found

    # Safe fallback: inspect anchors between this heading and the next h2/h3
    # using browser element positions; no page.evaluate() is required.
    box = target.bounding_box()
    if not box:
        return set()
    y0 = box["y"]
    next_y = float("inf")
    for i in range(headings.count()):
        h = headings.nth(i)
        try:
            hb = h.bounding_box()
        except Exception:
            hb = None
        if hb and h.evaluate("(el) => el.tagName.toLowerCase()") == "h2" and hb["y"] > y0 + 1:
            next_y = min(next_y, hb["y"])
    found = set()
    links = page.locator('a[href*="/game/"]')
    for i in range(links.count()):
        a = links.nth(i)
        try:
            ab = a.bounding_box()
        except Exception:
            ab = None
        if not ab or not (y0 < ab["y"] < next_y):
            continue
        href = a.get_attribute("href") or ""
        if "/game/" in href:
            found.add(urljoin(page.url, href))
    return found


def collect_section_meta(page, heading_name: str) -> dict[str, str]:
    """Return game URL -> Added/Leaves label for a service section."""
    result: dict[str, str] = {}
    headings = page.locator("h2, h3")
    target = None
    for i in range(headings.count()):
        if clean(headings.nth(i).inner_text()).lower() == heading_name.lower():
            target = headings.nth(i)
            break
    if target is None:
        return result

    links = page.locator('a[href*="/game/"]')
    for i in range(links.count()):
        a = links.nth(i)
        try:
            ab = a.bounding_box()
            tb = target.bounding_box()
        except Exception:
            ab = tb = None
        if not ab or not tb or ab["y"] <= tb["y"]:
            continue
        # Stop once the next major heading is reached.
        next_heading_y = float("inf")
        for j in range(headings.count()):
            h = headings.nth(j)
            try:
                hb = h.bounding_box()
            except Exception:
                hb = None
            if hb and hb["y"] > tb["y"] + 1:
                next_heading_y = min(next_heading_y, hb["y"])
        if ab["y"] >= next_heading_y:
            continue
        href = a.get_attribute("href") or ""
        if "/game/" not in href:
            continue
        # Inspect the nearest compact card/list ancestor for the date text.
        node = a
        date_text = ""
        for _ in range(5):
            try:
                text = clean(node.inner_text(timeout=1000))
            except Exception:
                text = ""
            m = re.search(r"(?:Added|Leaves):\s*([^\n]+)", text, re.I)
            if m:
                date_text = clean(m.group(1))
                break
            try:
                node = node.locator("xpath=..")
            except Exception:
                break
        result[urljoin(page.url, href)] = date_text
    return result



def collect_service_section(page, heading_pattern: str, *, required: bool = False) -> list[dict]:
    """Collect cards until the next major service section, allowing month/year subheadings."""
    headings = page.locator("h1, h2, h3, h4")
    target_index = None
    target_text = ""
    for i in range(headings.count()):
        heading = clean(headings.nth(i).inner_text())
        if re.search(heading_pattern, heading, re.I):
            target_index = i
            target_text = heading
            break
    if target_index is None:
        if required:
            raise RuntimeError(
                f"Required source section {heading_pattern!r} was not found. "
                "Refusing to publish an incomplete catalogue."
            )
        return []

    # Month headings (e.g. "November 2026", "TBD 2027") belong to Coming Soon.
    # Stop only at the next named catalogue section, not at every h2.
    if re.search(r"Coming\s+Soon", target_text, re.I):
        boundary = re.compile(r"^Available\s+Games\b", re.I)
    elif re.search(r"Leaving\s+Soon", target_text, re.I):
        boundary = re.compile(r"^(?:Coming\s+Soon|Available\s+Games)\b", re.I)
    else:
        boundary = re.compile(r"^(?:Leaving\s+Soon|Coming\s+Soon|Available\s+Games)\b", re.I)

    target = headings.nth(target_index)
    try:
        y0 = target.bounding_box()["y"]
    except Exception as exc:
        if required:
            raise RuntimeError(
                f"Required source section {target_text!r} has no usable position. "
                "Refusing to publish an incomplete catalogue."
            ) from exc
        return []
    next_y = float("inf")
    for i in range(target_index + 1, headings.count()):
        h = headings.nth(i)
        label = clean(h.inner_text())
        if boundary.search(label):
            try:
                box = h.bounding_box()
                if box:
                    next_y = box["y"]
            except Exception:
                pass
            break

    result: list[dict] = []
    seen: set[str] = set()
    links = page.locator('a[href*="/game/"]')
    for i in range(links.count()):
        anchor = links.nth(i)
        try:
            box = anchor.bounding_box()
        except Exception:
            box = None
        if not box or not (y0 < box["y"] < next_y):
            continue
        href = anchor.get_attribute("href") or ""
        full_url = urljoin(page.url, href)
        name, year = clean_title(anchor.inner_text())
        if not name or full_url in seen:
            continue
        seen.add(full_url)

        card_text = ""
        node = anchor
        for _ in range(5):
            try:
                candidate = clean(node.inner_text(timeout=1000))
            except Exception:
                candidate = ""
            if re.search(r"(?:Added|Leaves|Arrives):|\bTBD\b", candidate, re.I):
                card_text = candidate
                break
            try:
                node = node.locator("xpath=..")
            except Exception:
                break

        item = {"name": name, "url": full_url}
        if year:
            item["year"] = year

        # Preserve the exact GameScriptions month/TBD heading for this card.
        # The game's release year is not the Game Pass availability group.
        card_y = box["y"]
        preceding_groups = []
        for heading_index in range(headings.count()):
            heading_node = headings.nth(heading_index)
            try:
                heading_box = heading_node.bounding_box()
                heading_label = clean(heading_node.inner_text())
            except Exception:
                continue
            if not heading_box or not (y0 < heading_box["y"] < card_y):
                continue
            if re.match(r"^(?:[A-Z][a-z]+ \\d{4}|TBD \\d{4}(?: and Beyond)?)$", heading_label):
                preceding_groups.append((heading_box["y"], heading_label))
        if preceding_groups:
            item["availability_group"] = max(preceding_groups, key=lambda pair: pair[0])[1]

        date_match = re.search(r"(Arrives|Added|Leaves):\s*([^\n]+)", card_text, re.I)
        if date_match:
            item["date_label"] = clean(date_match.group(2))
            item["date_type"] = date_match.group(1).casefold()
        elif re.search(r"\bTBD\b", card_text, re.I):
            item["date_label"] = "TBD"
            item["date_type"] = "tbd"
        result.append(item)
    if required and not result:
        raise RuntimeError(
            f"Required source section {target_text!r} was found, but no game cards "
            "were extracted. Refusing to publish an incomplete catalogue."
        )
    print(f"  section {target_text!r}: {len(result)} games")
    return result

def extract_service_page_data(page, plan: str, url: str, available_count: int) -> dict:
    """Capture the useful public content for a standalone subscription page."""
    soup = BeautifulSoup(page.content(), "html.parser")
    h1 = soup.find("h1")
    name = clean(h1.get_text(" ", strip=True)) if h1 else plan.replace("_", " ").title()

    description = ""
    if h1:
        for node in h1.find_all_next(["p"], limit=8):
            candidate = short_description(node.get_text(" ", strip=True))
            if candidate and len(candidate) > 35:
                description = candidate
                break

    genre_counts: dict[str, int] = {}
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href", "")
        label = clean(anchor.get_text(" ", strip=True))
        if "/genre/" not in href and "genre" not in href.casefold():
            continue
        match = re.match(r"(.+?)\s+(\d+)$", label)
        if match:
            genre_counts[clean(match.group(1))] = int(match.group(2))

    return {
        "slug": plan,
        "name": name,
        "url": url,
        "description": description,
        "available_count": available_count,
        "genre_counts": dict(sorted(genre_counts.items(), key=lambda item: (-item[1], item[0].casefold()))),
        "new_releases": collect_service_section(page, r"^New Releases$"),
        "leaving_soon": collect_service_section(page, r"^Leaving Soon$"),
        "coming_soon": collect_service_section(page, r"^Coming Soon"),
    }


def click_full_list(page) -> bool:
    locators = [
        page.get_by_text("Load Full Games List", exact=True),
        page.locator("button", has_text=re.compile(r"Load Full Games List", re.I)),
        page.locator("a", has_text=re.compile(r"Load Full Games List", re.I)),
    ]
    for locator in locators:
        if not locator.count():
            continue
        try:
            locator.first.scroll_into_view_if_needed(timeout=5000)
            locator.first.click(timeout=10000, force=True)
            return True
        except Exception:
            continue
    return False


def extract_available_games(page, expected: int) -> dict[str, dict]:
    heading = available_heading(page)
    if heading is None:
        raise RuntimeError("Available Games section not found")

    last_count = -1
    for attempt in range(12):
        table = best_available_table(page, heading)
        games = collect_table_games(table, page.url) if table is not None else {}
        count = len(games)
        print(f"  available rows: {count}/{expected}")
        if count == expected:
            return games
        if count == last_count and attempt >= 2:
            # Continue trying the full-list control; some pages need a second
            # click after their client-side table refresh.
            pass
        last_count = count
        if not click_full_list(page):
            page.wait_for_timeout(1500)
        else:
            page.wait_for_timeout(1800)

    raise RuntimeError(
        f"Available Games mismatch: extracted {last_count}, source says {expected}. "
        "Nothing will be published."
    )


def fetch(url: str) -> str:
    response = SESSION.get(url, timeout=30)
    response.raise_for_status()
    return response.text


def short_description(text: str) -> str:
    text = clean(text)
    # Remove common UI/source boilerplate if it ever leaks into the description.
    text = re.sub(r"\s*(Read More|Game Trailer|Share Game)\s*$", "", text, flags=re.I)
    if not text:
        return ""
    # Keep a useful, compact 1–3 sentence description.
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chosen = " ".join(sentences[:3]).strip()
    if len(chosen) > 480:
        chosen = chosen[:477].rsplit(" ", 1)[0] + "..."
    return chosen


def section_values(soup: BeautifulSoup, *heading_names: str) -> list[str]:
    """Extract values following GameScriptions' inline metadata labels."""
    wanted = {clean(name).rstrip(":").casefold() for name in heading_names}
    labels = {"modes", "play modes", "genres", "themes", "platforms"}

    def add_from(container) -> list[str]:
        values: list[str] = []
        seen: set[str] = set()
        candidates = list(container.find_all(["a", "button"]))
        candidates.extend(container.select("[role='listitem']"))
        for candidate in candidates:
            value = clean(candidate.get_text(" ", strip=True)).rstrip(":")
            key = value.casefold()
            if value and len(value) <= 80 and key not in seen and key not in labels:
                seen.add(key)
                values.append(value)
        return values

    # Current pages render these as inline labels, not necessarily headings.
    for text_node in soup.find_all(string=True):
        raw_text = clean(str(text_node))
        label = raw_text.rstrip(":").casefold()
        inline_match = re.match(
            r"^(Modes|Play Modes|Genres|Themes|Platforms)\s*:\s*(.+)$",
            raw_text, re.I
        )
        if label not in wanted and not (
            inline_match and inline_match.group(1).casefold() in wanted
        ):
            continue
        ancestor = text_node.parent
        for _ in range(5):
            if ancestor is None:
                break
            container_text = clean(ancestor.get_text(" ", strip=True))
            other_labels = re.findall(
                r"\b(?:Modes|Play Modes|Genres|Themes|Platforms)\s*:",
                container_text, re.I
            )
            if len(other_labels) <= 1:
                values = add_from(ancestor)
                if values:
                    return values
                remainder = re.sub(
                    r"^(?:Modes|Play Modes|Genres|Themes|Platforms)\s*:\s*",
                    "", container_text, flags=re.I
                ).strip()
                if remainder and len(remainder) <= 400:
                    return [remainder]
            ancestor = ancestor.parent

    # Compatibility fallback for older heading-based layouts.
    heading = soup.find(
        lambda tag: tag.name in {"h2", "h3", "h4"}
        and clean(tag.get_text(" ", strip=True)).rstrip(":").casefold() in wanted
    )
    if heading:
        values: list[str] = []
        seen: set[str] = set()
        node = heading
        for _ in range(8):
            node = node.find_next_sibling()
            if node is None or getattr(node, "name", None) in {"h1", "h2", "h3", "h4"}:
                break
            for value in add_from(node):
                if value.casefold() not in seen:
                    seen.add(value.casefold())
                    values.append(value)
        if values:
            return values
    return []


def extract_community_stats(body_text: str) -> dict:
    """Read public aggregate community rating and tracking counts, when present."""
    result: dict = {}
    section = re.search(
        r"\bCommunity(?:\s+Rating)?\b(.*?)(?=\bDescription\b)",
        body_text, re.I
    )
    if not section:
        return result
    text = section.group(1)
    rating = re.search(
        r"\b(\d+(?:\.\d+)?)\s+(.+?)\s+Based on\s+(\d+)\s+ratings?\b",
        text, re.I
    )
    if rating:
        result["community_rating"] = float(rating.group(1))
        result["community_sentiment"] = clean(rating.group(2))
        result["community_rating_count"] = int(rating.group(3))
    total = re.search(r"\b(\d+)\s+Total\b", text, re.I)
    if total:
        result["community_total"] = int(total.group(1))
    status_names = {
        "completed": "completed", "queued": "queued", "playing": "playing",
        "abandoned": "abandoned", "interested": "interested", "no interest": "no_interest",
    }
    statuses = {}
    for label, count in re.findall(
        r"\b(Completed|Queued|Playing|Abandoned|Interested|No Interest)\s+(\d+)\b",
        text, re.I
    ):
        statuses[status_names[label.casefold()]] = int(count)
    if statuses:
        result["community_status_counts"] = statuses
    return result


def extract_related_games(soup: BeautifulSoup, page_url: str) -> list[dict]:
    """Extract linked games from the Related Games section."""
    heading = soup.find(
        lambda tag: tag.name in {"h2", "h3", "h4"}
        and clean(tag.get_text(" ", strip=True)).casefold().startswith("related games")
    )
    if not heading:
        return []
    result: list[dict] = []
    seen: set[str] = set()
    node = heading
    for _ in range(12):
        node = node.find_next_sibling()
        if node is None or getattr(node, "name", None) in {"h1", "h2", "h3", "h4"}:
            break
        for anchor in node.select('a[href*="/game/"]'):
            url = urljoin(page_url, anchor.get("href", ""))
            name, year = clean_title(anchor.get_text(" ", strip=True))
            if not name or url in seen:
                continue
            seen.add(url)
            item = {"name": name, "url": url}
            if year:
                item["year"] = year
            result.append(item)
    return result[:30]



def xbox_pc_platforms(values: list[str]) -> list[str]:
    """Keep useful Xbox/Windows platform distinctions for the catalogue."""
    text = " ".join(values).casefold()
    result: list[str] = []
    if "series x" in text or "series s" in text or "series x|s" in text:
        result.append("Xbox Series X|S")
    if "xbox one" in text:
        result.append("Xbox One")
    if "windows" in text or re.search(r"\bpc\b", text):
        result.append("PC (Microsoft Windows)")
    # Older source pages sometimes expose only the generic Xbox label.
    if not result and "xbox" in text:
        result.append("Xbox")
    return list(dict.fromkeys(result))


def extract_game_media(soup: BeautifulSoup, page_url: str) -> tuple[list[str], str | None, str | None]:
    """Extract screenshots and video URLs despite lazy-loaded/source markup variations."""
    import html as html_lib

    screenshots: list[str] = []
    seen_images: set[str] = set()

    def add_screenshot(raw: str | None, context: str = "") -> None:
        if not raw:
            return
        value = html_lib.unescape(str(raw)).replace("\\/", "/").strip().strip("'\"")
        if not value or value.startswith("data:") or value.startswith("javascript:"):
            return
        url = urljoin(page_url, value)
        low = url.casefold()
        path = low.split("?", 1)[0].split("#", 1)[0]
        parsed_url = urlsplit(url)
        canonical_image = urlunsplit((parsed_url.scheme, parsed_url.netloc, parsed_url.path, "", ""))
        image_like = (
            bool(re.search(r"\.(?:jpe?g|png|webp|avif)(?:$|[?#])", low))
            or "/image/upload/" in low
            or "images.igdb.com" in low
        )
        if not image_like:
            return
        signal = f"{context} {low}"
        screenshot_like = bool(re.search(
            r"screens?hots?|screen[-_ ]?shots?|gallery|game[-_ ]?images?|"
            r"t_screenshot|screenshot_(?:big|med|huge)|gameplay[-_ ]?image",
            signal, re.I
        ))
        not_screenshot = bool(re.search(
            r"(?:^|[/_.-])(?:cover|logo|avatar|icon|flag|badge|profile)(?:[/_.-]|$)|"
            r"t_cover_(?:big|small|thumb)",
            path, re.I
        ))
        if not screenshot_like or not_screenshot or canonical_image in seen_images:
            return
        seen_images.add(canonical_image)
        screenshots.append(url)

    image_attrs = (
        "src", "data-src", "data-lazy-src", "data-original", "data-image",
        "data-full", "data-large", "data-zoom-image", "href"
    )
    for tag in soup.find_all(["img", "source", "a"]):
        context_parts = []
        node = tag
        for _ in range(5):
            if node is None:
                break
            context_parts.extend([
                " ".join(node.get("class", [])) if isinstance(node.get("class"), list) else str(node.get("class", "")),
                str(node.get("id", "")),
                str(node.get("data-fancybox", "")),
                str(node.get("data-gallery", "")),
                str(node.get("aria-label", "")),
            ])
            node = node.parent
        context = " ".join(context_parts)
        for attr in image_attrs:
            add_screenshot(tag.get(attr), context)
        srcset = tag.get("srcset") or tag.get("data-srcset") or ""
        for part in str(srcset).split(","):
            candidate = part.strip().split()
            if candidate:
                add_screenshot(candidate[0], context)

    # Next.js pages can keep the full gallery only inside script/JSON payloads,
    # so scan the decoded document as well as the visible DOM above.
    raw_document = html_lib.unescape(str(soup)).replace("\\\\/", "/")
    raw_document = raw_document.replace("\\\\u0026", "&").replace("\\\\u003d", "=")
    decoded_document = unquote(raw_document)
    igdb_image_pattern = re.compile(
        r"""https?://images\.igdb\.com/igdb/image/upload/[^"'\s<>\\]+""",
        re.I
    )
    for match in igdb_image_pattern.finditer(decoded_document):
        candidate = match.group(0).rstrip("),;]")
        # IGDB gallery URLs use the screenshot transformation; ignore cover-art variants.
        if re.search(r"t_screenshot|screenshot", candidate, re.I):
            add_screenshot(candidate, "gallery screenshot")

    # Gallery images are sometimes supplied as CSS background URLs rather than <img> tags.
    for tag in soup.find_all(style=True):
        style = str(tag.get("style", ""))
        context = " ".join([
            str(tag.get("class", "")), str(tag.get("id", "")),
            str(tag.get("data-gallery", "")), style
        ])
        if not re.search(r"gallery|screenshot|gameplay", context, re.I):
            continue
        for raw in re.findall(r"url\(\s*['\"]?([^'\")]+)", style, re.I):
            add_screenshot(raw, context + " screenshot")

    video_urls: dict[str, str] = {}

    def add_video(raw: str, context: str = "") -> None:
        """Extract a YouTube video ID from a URL or known JSON video-ID field."""
        candidate = html_lib.unescape(str(raw)).replace("\\/", "/")
        candidate = candidate.replace("\\u0026", "&").replace("\\u003d", "=").replace("\\u002F", "/")
        video_id = ""
        try:
            parsed = urlsplit(candidate)
            host = (parsed.hostname or "").casefold()
            if host in {"youtu.be", "www.youtu.be"}:
                video_id = parsed.path.strip("/").split("/")[0]
            elif host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
                query = dict(part.split("=", 1) for part in parsed.query.split("&") if "=" in part)
                video_id = query.get("v", "")
                if not video_id:
                    match = re.match(r"^/(?:embed|shorts|live|v)/([A-Za-z0-9_-]{6,})", parsed.path)
                    video_id = match.group(1) if match else ""
            elif re.fullmatch(r"[A-Za-z0-9_-]{6,}", candidate.strip()):
                video_id = candidate.strip()
        except Exception:
            return
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,}", video_id or ""):
            return
        kind = "gameplay_url" if re.search(
            r"gameplay|walkthrough|playthrough|longplay|lets.?play", context, re.I
        ) else "trailer_url"
        video_urls.setdefault(kind, f"https://www.youtube.com/watch?v={video_id}")

    # Visible links, iframe/video sources and CMS data attributes.
    attrs_to_scan = (
        "src", "href", "data-src", "data-url", "data-video", "data-trailer",
        "data-gameplay", "data-embed", "data-embed-url", "content",
        "data-video-id", "data-youtube-id", "data-ytid", "title",
        "aria-label", "class", "id", "itemprop"
    )
    for tag in soup.find_all(["a", "iframe", "video", "source", "meta", "link", "div"]):
        attrs = " ".join(str(tag.get(key, "")) for key in attrs_to_scan)
        parent_text = clean(tag.parent.get_text(" ", strip=True)) if tag.parent else ""
        context = clean(attrs + " " + parent_text)
        for value in re.findall(r"""https?://[^\s"'<>]+""", attrs, re.I):
            add_video(value.rstrip("),;]"), context)
        for key in ("data-video-id", "data-youtube-id", "data-ytid"):
            if tag.get(key):
                add_video(str(tag.get(key)), context)

    # Open Graph/Twitter metadata, JSON-LD and JS/Next.js embedded payloads.
    raw_html = html_lib.unescape(str(soup)).replace("\\/", "/")
    raw_html = raw_html.replace("\\u0026", "&").replace("\\u003d", "=").replace("\\u002F", "/")
    decoded_html = unquote(raw_html)
    url_pattern = re.compile(
        r"""https?://(?:www\.)?(?:youtube\.com|youtube-nocookie\.com|youtu\.be)/[^\s"'<>\\]+""",
        re.I
    )
    id_pattern = re.compile(
        r"""["'](?:youtubeId|youtube_id|videoId|video_id|trailerId|trailer_id)["']\s*:\s*["']([A-Za-z0-9_-]{6,})["']""",
        re.I
    )
    for document in (raw_html, decoded_html):
        for match in url_pattern.finditer(document):
            nearby = document[max(0, match.start() - 320):match.end() + 320]
            add_video(match.group(0).rstrip("),;]"), nearby)
        for match in id_pattern.finditer(document):
            nearby = document[max(0, match.start() - 240):match.end() + 240]
            add_video(match.group(1), nearby)

    return screenshots[:40], video_urls.get("trailer_url"), video_urls.get("gameplay_url")


def extract_playtime(body_text: str) -> tuple[str | None, str | None]:
    """Read only explicit playtime estimates; never infer or fabricate hours."""
    text = clean(body_text)
    duration = r"\d+(?:\s*-\s*\d+)?\s*(?:Hours?|Minutes?)"

    # GameScriptions' current compact label, e.g. "A Solid Adventure (10-19 Hours)".
    match = re.search(
        rf"(?P<label>[A-Z][A-Za-z'’& /+-]{{2,55}})\s*\(\s*(?P<hours>{duration})\s*\)",
        text
    )
    if match:
        return clean(match.group("label")), re.sub(r"\s+", " ", match.group("hours")).strip()

    # Alternate explicit labels used by playtime databases.
    match = re.search(
        rf"(?P<label>Main Story|Main\s*\+\s*Sides?|Completionist|All Styles|Average Playtime|"
        rf"Estimated Playtime|Playtime|Time to Beat|Completion Time)\s*[:：–-]?\s*"
        rf"(?P<hours>{duration})",
        text, re.I
    )
    if match:
        return clean(match.group("label")), re.sub(r"\s+", " ", match.group("hours")).strip()

    # A generic estimate label is accepted only when the text explicitly names it.
    match = re.search(rf"(?:Estimated\s+)?Play\s*Time\s*[:：–-]\s*(?P<hours>{duration})", text, re.I)
    if match:
        return "Estimated", re.sub(r"\s+", " ", match.group("hours")).strip()
    return None, None
def parse_release_date(text: str) -> str | None:
    m = re.search(r"Released:\s*([A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,]?\s+\d{4})", text, re.I)
    if m:
        return clean(m.group(1))
    return None


def enrich(game: dict) -> None:
    try:
        soup = BeautifulSoup(fetch(game["url"]), "html.parser")
        body_text = clean(soup.get_text(" ", strip=True))

        h1 = soup.find("h1")
        if h1:
            name, year = clean_title(h1.get_text(" ", strip=True))
            if name:
                game["name"] = name
            if year:
                game["year"] = year

        # Cover: prefer the explicit cover-art image.
        img = soup.find("img", alt=re.compile(r"cover art", re.I))
        if img:
            src = img.get("src") or img.get("data-src")
            if src:
                game["cover_url"] = urljoin(game["url"], src)

        # Gallery screenshots and official/embedded YouTube trailer.
        screenshots, trailer_url, gameplay_url = extract_game_media(soup, game["url"])
        if screenshots:
            game["screenshot_urls"] = screenshots
        if trailer_url:
            game["trailer_url"] = trailer_url
        if gameplay_url:
            game["gameplay_url"] = gameplay_url

        # Explicit playtime only; keep the value when the source does not provide one.
        playtime_category, playtime_hours = extract_playtime(body_text)
        if playtime_hours:
            game["playtime_category"] = playtime_category or "Estimated"
            game["playtime_hours"] = playtime_hours

        chapters = re.search(r"Story & Campaign\s*\(\s*(\d+)\s+Chapters?\s*\)", body_text, re.I)
        if chapters:
            game["campaign_chapters"] = int(chapters.group(1))

        game.update(extract_community_stats(body_text))
        related_games = extract_related_games(soup, game["url"])
        if related_games:
            game["related_games"] = related_games

        release_date = parse_release_date(body_text)
        if release_date:
            game["release_date"] = release_date

        # Developer and publisher appear immediately before the release date.
        release_marker = re.search(r"Released:\s*", body_text, re.I)
        if release_marker:
            before = body_text[:release_marker.start()].strip()
            if game.get("name"):
                tail = before.rsplit(game["name"], 1)[-1].strip()
                tail = re.sub(r"^\s*\(\s*\d{4}\s*\)\s*", "", tail)
                tail = re.sub(r"^\s*Share Game\s*", "", tail, flags=re.I).strip()
                tail = tail.strip("·/ ")
                if tail and len(tail) <= 220:
                    parts = [clean(x) for x in re.split(r"\s*[·/]\s*", tail) if clean(x)]
                    if parts:
                        game["developer"] = parts[0]
                    if len(parts) > 1:
                        game["publisher"] = parts[1]

        # Description, limited to a short useful summary.
        desc_heading = soup.find(
            lambda tag: tag.name in {"h2", "h3"}
            and clean(tag.get_text(" ", strip=True)).lower() == "description"
        )
        if desc_heading:
            paragraph = desc_heading.find_next("p")
            if paragraph:
                desc = short_description(paragraph.get_text(" ", strip=True))
                if desc:
                    game["description"] = desc

        game["genres"] = section_values(soup, "Genres")
        game["game_modes"] = section_values(soup, "Modes", "Play Modes")
        game["game_style"] = section_values(soup, "Themes")
        raw_platforms = section_values(soup, "Platforms")
        game["platforms"] = xbox_pc_platforms(raw_platforms)

    except Exception as exc:
        game["enrich_error"] = str(exc)
    time.sleep(0.08)

def index_service_section(items: list[dict]) -> dict[str, dict]:
    """Index service-section entries by URL while preserving their source order."""
    indexed: dict[str, dict] = {}
    order = 0
    for item in items or []:
        href = clean(item.get("url"))
        if not href or href in indexed:
            continue
        indexed[href] = {
            "date_label": clean(item.get("date_label")),
            "order": order,
        }
        order += 1
    return indexed



GAME_PASS_HISTORY_URL = "https://thedigitalplaylab.com/subscriptions/xbox-game-pass/"


def normalize_history_title(value: str) -> str:
    """Normalize titles while removing trademark glyphs before Unicode decomposition.

    NFKD expands the trademark glyph ™ into the letters "TM"; stripping the
    glyph afterwards is too late and causes duplicate editions/cards to survive.
    """
    value = re.sub(r"[™®©]", "", clean(value))
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def normalize_history_date(value: str) -> tuple[str | None, str | None]:
    """Return (display value, precision) without inventing a day or year."""
    raw = clean(value)
    if not raw:
        return None, None
    raw = raw.replace(",", "")
    for fmt in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(raw, fmt)
            return parsed.strftime("%b %d, %Y"), "day"
        except ValueError:
            pass
    for fmt in ("%b %Y", "%B %Y"):
        try:
            parsed = datetime.strptime(raw, fmt)
            return parsed.strftime("%B %Y"), "month"
        except ValueError:
            pass
    return None, None


def parse_game_pass_history(html: str) -> list[dict]:
    """Parse Game Pass history tables into normalized, source-backed records."""
    soup = BeautifulSoup(html, "html.parser")
    records = []
    seen = set()
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        headers = [clean(cell.get_text(" ", strip=True)).casefold() for cell in rows[0].find_all(["th", "td"])]
        if not {"game", "platform", "added"}.issubset(set(headers)):
            continue
        positions = {name: headers.index(name) for name in headers}
        for row in rows[1:]:
            cells = [clean(cell.get_text(" ", strip=True)) for cell in row.find_all(["td", "th"])]
            if len(cells) <= max(positions["game"], positions["platform"], positions["added"]):
                continue
            name = cells[positions["game"]]
            platform = cells[positions["platform"]]
            added_raw = cells[positions["added"]]
            added, precision = normalize_history_date(added_raw)
            title_key = normalize_history_title(name)
            if not title_key or not added or not platform:
                continue
            left = cells[positions["left"]] if "left" in positions and len(cells) > positions["left"] else ""
            tier = cells[positions["tier"]] if "tier" in positions and len(cells) > positions["tier"] else ""
            record = {
                "name": name,
                "title_key": title_key,
                "platform": platform,
                "platform_key": history_platform_key(platform),
                "tier": tier,
                "added": added,
                "precision": precision,
                "left": left,
            }
            identity = (title_key, record["platform_key"], added, left)
            if identity not in seen:
                seen.add(identity)
                records.append(record)
    return records


def history_platform_key(platform: str) -> str:
    value = clean(platform).casefold()
    if value == "pc" or "windows" in value or " pc " in f" {value} ":
        return "pc"
    if "series" in value:
        return "xbox_series"
    if "one" in value and "xbox" in value:
        return "xbox_one"
    if "xbox" in value or "console" in value:
        return "xbox_other"
    return "other"


def catalog_platform_keys(platforms: list[str]) -> set[str]:
    """Map supported game metadata to the same precise platform families."""
    result = set()
    for platform in platforms or []:
        value = clean(str(platform)).casefold()
        if value == "pc" or "windows" in value or " pc " in f" {value} ":
            result.add("pc")
        elif "series" in value:
            result.add("xbox_series")
        elif "one" in value and "xbox" in value:
            result.add("xbox_one")
        elif "xbox" in value or "console" in value:
            result.add("xbox_other")
    return result

def history_date_sort_value(display_value: str) -> datetime:
    """Sort exact-day and month-only dates while preserving their precision."""
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%B %Y"):
        try:
            return datetime.strptime(display_value, fmt)
        except ValueError:
            pass
    return datetime.max


def enrich_plan_added_dates(games: list[dict], records: list[dict]) -> dict:
    """Fill missing addition dates using exact title + compatible platform matches."""
    by_title: dict[str, list[dict]] = {}
    for record in records:
        by_title.setdefault(record["title_key"], []).append(record)

    filled = 0
    unmatched = 0
    for game in games:
        title_key = normalize_history_title(game.get("name", ""))
        matches = by_title.get(title_key, [])
        if not matches:
            unmatched += 1
            continue

        supported_platforms = catalog_platform_keys(game.get("platforms", []))
        platform_dates = {}
        for platform_key in supported_platforms:
            candidates = [r for r in matches if r["platform_key"] == platform_key]
            if not candidates:
                continue
            # If a title left and rejoined on the same platform, prefer the
            # latest active membership; older departures remain historical.
            active = [r for r in candidates if not r.get("left")]
            selected = max(active or candidates, key=lambda r: history_date_sort_value(r["added"]))
            platform_dates[platform_key] = selected

        if not platform_dates:
            unmatched += 1
            continue

        game.setdefault("plan_added_date_platforms", {})
        game.setdefault("plan_added_date_sources", {})
        game.setdefault("plan_added_date_precision", {})
        existing_dates = game.setdefault("plan_added_dates", {})
        for plan in game.get("plans", []):
            if plan in existing_dates and str(existing_dates[plan]).strip().lower() not in {"today", "yesterday", "now"}:
                # The page's own dated value wins; history is used to fill gaps
                # and to upgrade yearless month/day values only when verified.
                raw = str(existing_dates[plan]).strip()
                if re.search(r"(?:19|20|21)[0-9]{2}", raw):
                    continue
            if plan == "pc":
                keys = ["pc"]
            elif plan == "essential":
                keys = [key for key in ("xbox_one", "xbox_series", "xbox_other") if key in platform_dates]
            else:
                keys = [key for key in ("pc", "xbox_one", "xbox_series", "xbox_other") if key in platform_dates]
            candidates = [platform_dates[key] for key in keys if key in platform_dates]
            if not candidates:
                continue
            # Use the earliest supported platform arrival as the plan's first
            # availability date; retain each platform's date separately.
            chosen = min(candidates, key=lambda r: history_date_sort_value(r["added"]))
            existing_dates[plan] = chosen["added"]
            game["plan_added_date_sources"][plan] = GAME_PASS_HISTORY_URL
            game["plan_added_date_precision"][plan] = chosen["precision"]
            game["plan_added_date_platforms"][plan] = {
                key: platform_dates[key]["added"] for key in keys if key in platform_dates
            }
            filled += 1
    return {"filled_plan_dates": filled, "unmatched_games": unmatched, "history_records": len(records)}


def fetch_game_pass_history() -> list[dict]:
    """Fetch the independent historical register; fail soft if it is unavailable."""
    try:
        response = SESSION.get(GAME_PASS_HISTORY_URL, timeout=(10, 35))
        response.raise_for_status()
        records = parse_game_pass_history(response.text)
        if not records:
            print("Warning: Game Pass historical register returned no parsable records.")
        return records
    except Exception as exc:
        print(f"Warning: historical Game Pass dates unavailable: {exc}")
        return []


def normalise(game: dict) -> dict:
    for key in ("plans", "new_plans", "leaving_plans"):
        game[key] = sorted(set(game.get(key, [])), key=PLAN_ORDER.index)
    for key in ("genres", "game_modes", "game_style", "platforms"):
        game[key] = list(dict.fromkeys(clean(v) for v in game.get(key, []) if clean(v)))
    game["plan_added_dates"] = {k: v for k, v in game.get("plan_added_dates", {}).items() if k in game["plans"] and v}
    game["leaving_dates"] = {k: v for k, v in game.get("leaving_dates", {}).items() if k in game["leaving_plans"] and v}
    plans = game["plans"]
    game["essential"] = "essential" in plans
    game["pc_game_pass"] = "pc" in plans
    game["premium"] = "premium" in plans
    game["ultimate"] = "ultimate" in plans
    game["ea_play"] = "ea_play" in plans
    game["ubisoft_classics"] = "ubisoft_classics" in plans
    game["new"] = bool(game["new_plans"])
    game["leaving"] = bool(game["leaving_plans"])
    for key in ("new_plan_order", "leaving_plan_order"):
        raw_order = game.get(key, {})
        if not isinstance(raw_order, dict):
            raw_order = {}
        valid_plans = game["new_plans"] if key == "new_plan_order" else game["leaving_plans"]
        game[key] = {
            plan_name: int(position)
            for plan_name, position in raw_order.items()
            if plan_name in valid_plans and str(position).isdigit() and int(position) >= 0
        }
    return game


def render_upcoming_html(feed: dict) -> str:
    """Render a complete, self-contained HTML page with all game data embedded."""
    import html

    games = feed.get("games", [])
    def esc(value) -> str:
        return html.escape(str(value), quote=True)

    def format_arrival(value) -> str:
        raw = str(value or "").strip()
        if not raw or raw.upper() in {"TBD", "TBA", "DATE TBA"}:
            return "Date not announced"
        # Source values such as "Nov 2" have no year; never let browsers infer 2001.
        match = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{1,2})", raw)
        if match:
            try:
                month = datetime.strptime(match.group(1), "%b").month if len(match.group(1)) <= 3 else datetime.strptime(match.group(1), "%B").month
                now = datetime.now(timezone.utc)
                year = now.year
                candidate = datetime(year, month, int(match.group(2)), tzinfo=timezone.utc)
                if (candidate.date() - now.date()).days < -90:
                    year += 1
                return f"{match.group(1)} {int(match.group(2))}, {year}"
            except ValueError:
                pass
        return raw

    def sort_date(value) -> str:
        """Return YYYY-MM-DD for a date label; unknown/TBD dates sort last."""
        raw = str(value or "").strip()
        if not raw or raw.upper() in {"TBD", "TBA", "DATE TBA", "DATE NOT ANNOUNCED"}:
            return ""
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return parsed.date().isoformat()
        except ValueError:
            pass
        normalized = re.sub(r"(\\d{1,2})(st|nd|rd|th)", r"\\1", raw, flags=re.I)
        for date_format in ("%b %d, %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(normalized, date_format).date().isoformat()
            except ValueError:
                continue
        return ""

    cards = []
    schema_items = []
    for index, game in enumerate(games, 1):
        name = esc(game.get("name", "Upcoming game"))
        year = esc(game.get("year", ""))
        description = esc(game.get("description", "Game details will be added soon."))
        release = esc(game.get("release_date", "TBA"))
        availability = esc(format_arrival(game.get("availability_date")))
        genres = game.get("genres", [])
        platforms = game.get("platforms", [])
        modes = game.get("game_modes", [])
        cover = game.get("cover_url", "")
        images = game.get("screenshot_urls", [])
        videos = [
            ("Trailer", game.get("trailer_url")),
            ("Gameplay", game.get("gameplay_url")),
        ]
        title = name + (f" ({year})" if year else "")
        # Store genres as a JSON array, not a space-delimited string. Genre
        # labels such as "Turn-Based Strategy" must remain one filter value.
        tags = esc(json.dumps([str(x).casefold() for x in genres], ensure_ascii=False))
        platform_tags = esc(json.dumps([str(x).casefold() for x in platforms], ensure_ascii=False))
        arrival_sort = esc(sort_date(game.get("availability_date")))
        release_sort = esc(sort_date(game.get("release_date")))
        details = []
        if genres:
            details.append("<p><strong>Genres:</strong> " + ", ".join(esc(x) for x in genres) + "</p>")
        if platforms:
            details.append("<p><strong>Platforms:</strong> " + ", ".join(esc(x) for x in platforms) + "</p>")
        if modes:
            details.append("<p><strong>Game modes:</strong> " + ", ".join(esc(x) for x in modes) + "</p>")
        if game.get("developer"):
            details.append("<p><strong>Developer:</strong> " + esc(game["developer"]) + "</p>")
        if game.get("publisher"):
            details.append("<p><strong>Publisher:</strong> " + esc(game["publisher"]) + "</p>")
        playtime_parts = [
            esc(game.get("playtime_category", "")),
            esc(game.get("playtime_hours", "")),
        ]
        playtime_parts = [part for part in playtime_parts if part]
        if playtime_parts:
            details.append("<p><strong>Estimated playtime:</strong> " + " · ".join(playtime_parts) + "</p>")
        if game.get("campaign_chapters"):
            details.append("<p><strong>Campaign chapters:</strong> " + esc(game["campaign_chapters"]) + "</p>")
        media = ""
        if cover:
            media += f'<img class="cover" src="{esc(cover)}" alt="{name} cover art" loading="lazy">'
        if images:
            media += '<div class="gallery">' + "".join(
                f'<img src="{esc(src)}" alt="{name} screenshot {n}" loading="lazy">'
                for n, src in enumerate(images[:8], 1)
            ) + "</div>"
        for video_label, video_url in videos:
            if not video_url:
                continue
            video_id = ""
            m = re.search(
                r"(?:youtube(?:-nocookie)?\.com/(?:watch\?[^\s]*?v=|embed/|shorts/)|youtu\.be/)([A-Za-z0-9_-]{6,})",
                str(video_url), re.I
            )
            if m:
                video_id = m.group(1)
            if video_id:
                media += f'<div class="video"><p><strong>{esc(video_label)}:</strong></p><iframe loading="lazy" src="https://www.youtube-nocookie.com/embed/{esc(video_id)}" title="{name} {esc(video_label.lower())}" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" allowfullscreen></iframe></div>'
            else:
                media += f'<p><a href="{esc(video_url)}" rel="noopener" target="_blank">{esc(video_label)}</a></p>'
        cards.append(
            f'<article class="game-card" data-title="{name.lower()}" data-genres="{tags}" data-platforms="{platform_tags}" data-arrival-sort="{arrival_sort}" data-release-sort="{release_sort}">'
            f'<div class="game-media">{media}</div><div class="game-info">'
            f'<h2>{title}</h2><p>{description}</p>'
            f'<p><strong>Original release:</strong> {release}</p>'
            f'<p><strong>Expected Game Pass arrival:</strong> {availability}</p>'
            + "".join(details) + "</div></article>"
        )
        schema_items.append({
            "@type": "ListItem", "position": index,
            "item": {
                "@type": "VideoGame", "name": game.get("name", ""),
                "description": game.get("description", ""),
                "datePublished": game.get("release_date", None),
                "genre": genres,
                "image": ([cover] if cover else []) + images[:5],
                "gamePlatform": platforms,
            }
        })

    genres_all = sorted({g for game in games for g in game.get("genres", [])}, key=str.casefold)
    options = '<option value="">All genres</option>' + "".join(
        f'<option value="{esc(g.lower())}">{esc(g)}</option>' for g in genres_all
    )
    platforms_all = sorted(
        {str(p) for game in games for p in game.get("platforms", []) if p},
        key=str.casefold,
    )
    platform_options = '<option value="">All platforms</option>' + "".join(
        f'<option value="{esc(p.casefold())}">{esc(p)}</option>' for p in platforms_all
    )
    sort_options = (
        '<option value="arrival-asc">Expected arrival (soonest)</option>'
        '<option value="arrival-desc">Expected arrival (latest)</option>'
        '<option value="title-asc">Title (A–Z)</option>'
        '<option value="title-desc">Title (Z–A)</option>'
        '<option value="release-asc">Release date (earliest)</option>'
    )
    updated = esc(feed.get("updated_at", ""))
    schema = json.dumps({
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "Upcoming Game Pass Games",
        "description": "Discover upcoming Xbox Game Pass games, release dates, trailers, screenshots, genres and platforms.",
        "mainEntity": {"@type": "ItemList", "numberOfItems": len(games), "itemListElement": schema_items}
    }, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Upcoming Game Pass Games | Subli.one</title>
<meta name="description" content="Explore upcoming Xbox Game Pass games, confirmed and expected arrival dates, trailers, screenshots, genres and platforms. Updated regularly on Subli.one.">
<link rel="canonical" href="https://subli.one/upcoming-game-pass-games">
<meta property="og:type" content="website"><meta property="og:title" content="Upcoming Game Pass Games | Subli.one">
<meta property="og:description" content="Discover upcoming Xbox Game Pass releases, dates, trailers and screenshots.">
<meta name="robots" content="index,follow">
<script type="application/ld+json">{schema}</script>
<style>
:root{{--bg:#0d1020;--panel:#171b2d;--text:#f5f6ff;--muted:#b9bfd4;--accent:#5865f2}}
*{{box-sizing:border-box}}body{{margin:0;background:linear-gradient(130deg,#29134b,#101b48);color:var(--text);font:16px/1.6 system-ui,-apple-system,Segoe UI,sans-serif}}
main{{max-width:1180px;margin:auto;padding:36px 20px 64px}}h1{{font-size:clamp(2rem,5vw,3.3rem);line-height:1.1;margin:0 0 16px}}h2{{font-size:1.45rem;margin:0 0 12px}}p{{margin:10px 0}}.intro,.toolbar,.game-card{{background:rgba(18,22,39,.88);border:1px solid #343b60;border-radius:18px;padding:22px;margin-bottom:20px}}.intro p,.muted{{color:var(--muted)}}.toolbar{{display:grid;grid-template-columns:2fr 1fr 1fr 1fr;gap:14px}}input,select{{width:100%;padding:14px 16px;border-radius:12px;border:1px solid #444b6d;background:#0d1120;color:white;font:inherit}}.count{{color:var(--muted);margin:14px 0}}.game-card{{display:grid;grid-template-columns:minmax(220px,34%) 1fr;gap:22px;overflow:hidden}}.cover{{display:block;width:100%;height:260px;object-fit:contain;object-position:center;background:#101525;border-radius:12px}}.gallery{{display:grid;grid-template-columns:repeat(2,1fr);gap:8px;margin-top:10px}}.gallery img{{width:100%;border-radius:8px}}.video{{position:relative;aspect-ratio:16/9;margin-top:12px}}.video iframe{{position:absolute;inset:0;width:100%;height:100%;border:0;border-radius:10px}}a{{color:#aab4ff}}footer{{color:var(--muted);font-size:.9rem;margin-top:28px}}@media(max-width:700px){{main{{padding:24px 14px}}.toolbar{{grid-template-columns:1fr 1fr}}.toolbar label:first-child{{grid-column:1/-1}}.game-card{{grid-template-columns:1fr}}.cover{{height:230px;max-height:230px;object-fit:contain;object-position:center}}}}
</style></head>
<body><main>
<header class="intro"><h1>Upcoming Game Pass Games</h1>
<p>Track upcoming titles expected to join Xbox Game Pass. These games are not included in the library yet. Browse release details, expected arrival dates, genres, platforms, screenshots and trailers.</p>
<p class="muted">Expected arrival dates come from the source and may change. An expected date is not an official confirmation.</p></header>
<section class="toolbar" aria-label="Filter and sort upcoming games">
<label>Search games<input id="search" type="search" placeholder="Enter a game title..." autocomplete="off"></label>
<label>Genre<select id="genre">{options}</select></label>
<label>Platform<select id="platform">{platform_options}</select></label>
<label>Sort by<select id="sort">{sort_options}</select></label></section>
<p class="count" id="count">{len(games)} upcoming games · Data updated {updated}</p>
<section id="games" aria-label="Upcoming Game Pass games">{''.join(cards) if cards else '<p>No upcoming games are listed right now. Check back soon.</p>'}</section>
<footer>Last data refresh: <time>{updated}</time>. Game information is provided for discovery purposes and may be updated as release plans change.</footer>
</main><script>
(()=>{{const q=document.getElementById('search'),g=document.getElementById('genre'),p=document.getElementById('platform'),s=document.getElementById('sort'),cards=[...document.querySelectorAll('.game-card')],container=document.getElementById('games'),count=document.getElementById('count');
function compareTitle(a,b){{return a.dataset.title.localeCompare(b.dataset.title)}}
function sortCards(){{const mode=s.value;const sorted=[...cards].sort((a,b)=>{{if(mode==='title-asc')return compareTitle(a,b);if(mode==='title-desc')return compareTitle(b,a);const key=mode==='release-asc'?'releaseSort':'arrivalSort';const da=a.dataset[key]||'',db=b.dataset[key]||'';if(!da&&!db)return compareTitle(a,b);if(!da)return 1;if(!db)return -1;const cmp=da.localeCompare(db);return (mode==='arrival-desc'?-cmp:cmp)||compareTitle(a,b)}});container.append(...sorted)}}
function filter(){{let n=0;const term=q.value.trim().toLowerCase(),genre=g.value,platform=p.value;cards.forEach(c=>{{const genres=JSON.parse(c.dataset.genres||"[]"),platforms=JSON.parse(c.dataset.platforms||"[]");const ok=c.dataset.title.includes(term)&&(!genre||genres.includes(genre))&&(!platform||platforms.includes(platform));c.hidden=!ok;if(ok)n++}});count.textContent=n+' of '+cards.length+' games shown · Data updated {updated}'}}
q.addEventListener('input',filter);g.addEventListener('change',filter);p.addEventListener('change',filter);s.addEventListener('change',()=>{{sortCards();filter()}});sortCards();filter()}})();
</script></body></html>"""

def main() -> None:
    merged: dict[str, dict] = {}
    service_counts: dict[str, int] = {}
    service_pages: dict[str, dict] = {}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1440, "height": 1200},
        )
        page = context.new_page()
        page.set_default_timeout(15000)

        for plan, url in SERVICES.items():
            print(f"Loading {plan}: {url}")
            page.goto(url, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(1500)

            expected = wait_for_available_count(page, plan)

            games_by_url = extract_available_games(page, expected)
            if plan == "ultimate":
                service_pages[plan] = extract_service_page_data(page, plan, url, expected)
                service_pages[plan]["available_games"] = sorted(
                    [{"name": game["name"], **({"year": game["year"]} if game.get("year") else {})}
                     for game in games_by_url.values()],
                    key=lambda item: item["name"].casefold()
                )
                upcoming_details = []
                seen_upcoming = set()
                for upcoming in service_pages[plan].get("coming_soon", []):
                    source_url = upcoming.get("url")
                    if not source_url or source_url in seen_upcoming:
                        continue
                    seen_upcoming.add(source_url)
                    detail = {"name": upcoming["name"], "url": source_url}
                    if upcoming.get("year"):
                        detail["year"] = upcoming["year"]
                    enrich(detail)
                    detail["availability_date"] = upcoming.get("date_label")
                    if upcoming.get("availability_group"):
                        detail["availability_group"] = upcoming["availability_group"]
                    detail["availability_date_type"] = upcoming.get("date_type", "tbd")
                    for key in list(detail):
                        if key.startswith("community_") or key in {"enrich_error", "url"}:
                            detail.pop(key, None)
                    upcoming_details.append(detail)
                service_pages[plan]["upcoming_games"] = upcoming_details
                for item in service_pages[plan].get("coming_soon", []):
                    item.pop("url", None)
            # Read exact membership and display order from the bounded sections.
            # Unlike the legacy heading scan, this stops at the next major section
            # and cannot accidentally absorb the full Available Games list.
            new_section = index_service_section(
                collect_service_section(page, r"^New Releases\b")
            )
            leaving_section = index_service_section(
                collect_service_section(
                    page, r"^Leaving Soon\b", required=(plan == "ultimate")
                )
            )
            if len(leaving_section) > max(40, int(expected * 0.25)):
                raise RuntimeError(
                    f"{plan}: suspicious Leaving Soon section size "
                    f"{len(leaving_section)} for {expected} available games; refusing to publish bad flags"
                )
            if len(new_section) > max(80, int(expected * 0.50)):
                raise RuntimeError(
                    f"{plan}: suspicious New Releases section size "
                    f"{len(new_section)} for {expected} available games; refusing to publish bad flags"
                )
            new_links = set(new_section)
            leaving_links = set(leaving_section)
            new_meta = {href: item["date_label"] for href, item in new_section.items()}
            leaving_meta = {href: item["date_label"] for href, item in leaving_section.items()}
            print(
                f"  {plan}: New Releases={len(new_section)}, "
                f"Leaving Soon={len(leaving_section)}"
            )
            service_counts[plan] = expected

            for game in games_by_url.values():
                game.setdefault("plans", []).append(plan)
                if game["url"] in new_links:
                    game.setdefault("new_plans", []).append(plan)
                    game.setdefault("new_plan_order", {})[plan] = new_section[game["url"]]["order"]
                    if new_meta.get(game["url"]):
                        game.setdefault("plan_added_dates", {})[plan] = new_meta[game["url"]]
                if game["url"] in leaving_links:
                    game.setdefault("leaving_plans", []).append(plan)
                    game.setdefault("leaving_plan_order", {})[plan] = leaving_section[game["url"]]["order"]
                    if leaving_meta.get(game["url"]):
                        game.setdefault("leaving_dates", {})[plan] = leaving_meta[game["url"]]
                current = merged.setdefault(game["url"], {"name": game["name"], "url": game["url"]})
                current.update({
                    k: v for k, v in game.items()
                    if k not in {"plans", "new_plans", "leaving_plans", "plan_added_dates", "leaving_dates", "new_plan_order", "leaving_plan_order"}
                })
                for key in ("plans", "new_plans", "leaving_plans"):
                    current.setdefault(key, []).extend(game.get(key, []))
                for key in ("plan_added_dates", "leaving_dates", "new_plan_order", "leaving_plan_order"):
                    current.setdefault(key, {}).update(game.get(key, {}))

            print(f"OK {plan}: {len(games_by_url)} games")

        browser.close()

    games = [normalise(g) for g in merged.values()]

    # Final count guard BEFORE enrichment and publication.
    for plan, expected in service_counts.items():
        actual = sum(plan in g["plans"] for g in games)
        if actual != expected:
            raise RuntimeError(f"{plan}: merged plan count {actual} != source count {expected}")

    for i, game in enumerate(sorted(games, key=lambda x: x["name"].lower()), 1):
        print(f"[{i}/{len(games)}] {game['name']}")
        enrich(game)

    games.sort(key=lambda x: x["name"].lower())
    genre_counts: dict[str, dict[str, int]] = {}
    for plan in PLAN_ORDER:
        counts: dict[str, int] = {}
        for game in games:
            if plan not in game["plans"]:
                continue
            for genre in game.get("genres", []):
                counts[genre] = counts.get(genre, 0) + 1
        genre_counts[plan] = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower())))

    history_records = fetch_game_pass_history()
    history_stats = enrich_plan_added_dates(games, history_records)
    print("Historical added-date enrichment:", history_stats)

    payload = {
        "source": "GameScriptions",
        "source_pages": SERVICES,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "service_counts": service_counts,
        "genre_counts": genre_counts,
        "service_pages": service_pages,
        "game_count_unique": len(games),
        "games": games,
        "addition_date_coverage": history_stats,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    compact_added_dates = {
        "source": GAME_PASS_HISTORY_URL,
        "updated_at": payload["updated_at"],
        "coverage": history_stats,
        "games": {
            game["url"]: {
                "plan_added_dates": game.get("plan_added_dates", {}),
                "plan_added_date_sources": game.get("plan_added_date_sources", {}),
                "plan_added_date_precision": game.get("plan_added_date_precision", {}),
                "plan_added_date_platforms": game.get("plan_added_date_platforms", {}),
            }
            for game in games
            if game.get("plan_added_dates")
        },
    }
    Path("xbox-essential-added-dates.json").write_text(
        json.dumps(compact_added_dates, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    media_fields = ("cover_url", "screenshot_urls", "trailer_url", "gameplay_url",
                    "playtime_hours")
    media_coverage = {
        field: sum(bool(game.get(field)) for game in games)
        for field in media_fields
    }
    print("Media/playtime coverage:", media_coverage)

    print(f"Wrote {len(games)} unique games to {OUT}")
    print("Service counts:", service_counts)


if __name__ == "__main__":
    main()
