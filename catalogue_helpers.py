"""Shared, source-neutral helpers for the Microsoft-backed catalogue."""
from __future__ import annotations

import html
import json
import re
import unicodedata
from datetime import datetime, timezone

PLAN_ORDER = ("essential", "pc", "premium", "ultimate", "ea_play", "ubisoft_classics")


def clean(value: str | None) -> str:
    return re.sub(r"\\s+", " ", value or "").strip()


def normalize_history_title(value: str) -> str:
    """Build a stable title key without expanding trademark glyphs into letters."""
    value = re.sub(r"[™®©]", "", clean(value))
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold().replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def short_description(text: str) -> str:
    """Keep up to three concise sentences from a trusted source description."""
    text = clean(text)
    text = re.sub(r"\\s*(Read More|Game Trailer|Share Game)\\s*$", "", text, flags=re.I)
    if not text:
        return ""
    sentences = re.split(r"(?<=[.!?])\\s+", text)
    chosen = " ".join(sentences[:3]).strip()
    if len(chosen) > 480:
        chosen = chosen[:477].rsplit(" ", 1)[0] + "..."
    return chosen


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
        normalized = re.sub(r"(\d{1,2})(st|nd|rd|th)", r"\1", raw, flags=re.I)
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
