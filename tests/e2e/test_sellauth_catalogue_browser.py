#!/usr/bin/env python3
"""Browser E2E checks for the patched SellAuth catalogue theme copy.

Runs only against the disposable theme directory pulled by the PR workflow.
It does not connect to SellAuth or mutate the live storefront.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import re
import threading
import unicodedata
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright


FIXTURE = r"""<!doctype html>
<html lang="lt">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>SellAuth Xbox catalogue E2E</title>
  <!-- Match the catalogue-specific stylesheet stack from the pulled theme's
       layouts/master.njk and its checked-in e2e-fixture.html. -->
  <link rel="stylesheet" href="/themes/257033/assets/custom-02-xbox-catalogue.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-04-catalogue-design-system.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom.css">
  <link rel="stylesheet" href="/themes/257033/assets/subli-game-detail-cinematic.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-11-game-card-rhythm.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-12-catalogue-experience.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-13-xbox-genre-chip-overflow.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-14-game-pass-offer-cta.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-03-upcoming-games.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-16-catalogue-cinematic-cards.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-17-catalogue-card-quality.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-18-catalogue-premium-finish.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-20-catalogue-layout-recovery.css">
  <link rel="stylesheet" href="/themes/257033/assets/custom-21-catalogue-list-platform-favorites.css">
</head>
<body>
<section class="sa-xbox-essential-page"
  data-xbox-essential
  data-xbox-plan="ultimate"
  data-xbox-label="Game Pass Ultimate"
  data-xbox-locale="lt"
  data-xbox-independent-catalog="shared">
  <div class="wrap pt-section pb-section">
    <header class="sa-xbox-hero">
      <p class="sa-xbox-essential-eyebrow">SUBLI.ONE · GAME PASS</p>
      <h1 class="sa-xbox-essential-title">Xbox Game Pass Ultimate žaidimų katalogas</h1>
    </header>
    <div class="sa-xbox-discovery">
      <h2>Katalogas</h2>
      <p>Ieškokite ir filtruokite Game Pass žaidimus.</p>
    </div>
    <div class="sa-xbox-essential-meta">
      <div class="sa-xbox-essential-status" data-xbox-status role="status" aria-live="polite">Įkeliamas katalogas…</div>
      <div data-xbox-updated></div>
    </div>
    <div class="sa-xbox-essential-toolbar" role="search">
      <label class="sa-xbox-essential-search">
        <span class="sr-only">Ieškoti žaidimų</span>
        <input type="search" data-xbox-search placeholder="Ieškoti žaidimų…" autocomplete="off">
      </label>
      <button type="button" class="sa-xbox-mobile-filter-toggle"
        data-xbox-mobile-filters-toggle aria-expanded="false"
        aria-controls="xbox-filter-controls">
        <span>Filtrai</span><span data-xbox-mobile-filter-count aria-hidden="true"></span>
        <span aria-hidden="true">⌄</span>
      </button>
      <div id="xbox-filter-controls" class="sa-xbox-essential-controls" data-xbox-mobile-filter-controls>
        <label for="xbox-sort">Rikiuoti
          <select id="xbox-sort" data-xbox-sort>
            <option value="default">Rekomenduojami</option>
            <option value="az">A–Z</option>
            <option value="za">Z–A</option>
            <option value="year">Naujausi pagal metus</option>
            <option value="added_newest">Neseniausiai įtraukti</option>
            <option value="added_oldest">Seniausiai įtraukti</option>
          </select>
        </label>
        <label for="xbox-platform-filter">Platforma
          <select id="xbox-platform-filter" data-xbox-platform-filter>
            <option value="all">Visos platformos</option>
            <option value="xbox-one">Xbox One</option>
            <option value="xbox-series">Xbox Series</option>
            <option value="pc">PC</option>
          </select>
        </label>
        <label class="sa-xbox-duration-control" for="xbox-duration-filter">
          <span>Žaidimo trukmė</span>
          <select id="xbox-duration-filter" data-xbox-duration-filter>
            <option value="all">Visos trukmės</option>
          </select>
          <small data-xbox-duration-note>Trukmės duomenys pildomi</small>
        </label>
        <button type="button" class="sa-xbox-reset-filters" data-xbox-reset>Išvalyti filtrus</button>
      </div>
    </div>
    <div class="sa-xbox-active-filters" data-xbox-active-filters aria-live="polite" hidden></div>
    <div class="sa-xbox-list-filter" role="group" aria-label="Sąrašai">
      <span class="sa-xbox-filter-label">Sąrašai</span>
      <button type="button" class="sa-xbox-filter is-active" data-xbox-filter="all">Visi žaidimai</button>
      <button type="button" class="sa-xbox-filter" data-xbox-filter="new">Nauji žaidimai</button>
      <button type="button" class="sa-xbox-filter" data-xbox-filter="leaving">Netrukus pašalinami</button>
      <button type="button" class="sa-xbox-filter" data-xbox-filter="favorites">Mėgstamiausi</button>
      <button type="button" class="sa-xbox-filter" data-xbox-filter="dlc">DLC</button>
      <button type="button" class="sa-xbox-filter" data-xbox-filter="single">Vieno žaidėjo</button>
      <button type="button" class="sa-xbox-filter" data-xbox-filter="multi">Kelių žaidėjų</button>
      <button type="button" class="sa-xbox-filter" data-xbox-filter="coop">Kooperacija</button>
    </div>
    <div data-xbox-genres><button type="button" data-xbox-genre="all" class="is-active">Visi žanrai</button></div>
    <section class="sa-xbox-featured" data-xbox-featured>
      <div class="sa-xbox-featured-grid" data-xbox-featured-grid></div>
    </section>
    <section class="sa-xbox-featured" data-xbox-leaving>
      <div class="sa-xbox-featured-grid" data-xbox-leaving-grid></div>
    </section>
    <div class="sa-xbox-essential-grid" data-xbox-grid aria-live="polite"></div>
    <p data-xbox-empty hidden>Nerasta žaidimų.</p>
    <button type="button" data-xbox-more>Rodyti daugiau</button>
    <button type="button" data-xbox-show-all>Rodyti naujus</button>
    <button type="button" data-xbox-show-leaving>Rodyti pašalinamus</button>
  </div>
  <div class="sa-xbox-modal" data-xbox-modal hidden aria-hidden="true">
    <div class="sa-xbox-modal-backdrop" data-xbox-close></div>
    <div class="sa-xbox-modal-card" role="dialog" aria-modal="true" aria-labelledby="xbox-modal-title">
      <button type="button" class="sa-xbox-modal-close" data-xbox-close aria-label="Uždaryti">×</button>
      <div class="sa-xbox-modal-cover" data-xbox-modal-cover></div>
      <div class="sa-xbox-modal-content">
        <div data-xbox-modal-badges></div>
        <h2 id="xbox-modal-title" data-xbox-modal-title></h2>
        <div class="sa-xbox-modal-year" data-xbox-modal-year></div>
        <div class="sa-xbox-modal-description-wrap" data-xbox-modal-description-wrap hidden>
          <h3 data-xbox-modal-about-heading>Apie žaidimą</h3>
          <p data-xbox-modal-description></p>
          <small data-xbox-description-source hidden></small>
        </div>
        <div class="sa-xbox-modal-details" data-xbox-modal-details></div>
        <div class="sa-xbox-modal-actions"><button type="button" data-xbox-share>Dalintis</button></div>
      </div>
    </div>
  </div>
</section>
<script>
window.__xboxE2eOpenClicks = [];
window.__xboxE2eAllClicks = [];
window.__xboxE2ePointerEvents = [];
window.__xboxE2eWindowEvents = [];
["pointerdown","pointerup","pointercancel","mousedown","mouseup","click"].forEach(type => {
  window.addEventListener(type, event => {
    const target = event.target instanceof Element ? event.target : null;
    const row = {
      where:"window-capture",type,
      target:target && target.tagName,
      targetClass:target && String(target.className || "").slice(0,120),
      cardKey:target && target.closest("[data-xbox-open]")?.dataset.xboxOpen || null,
      defaultPrevented:event.defaultPrevented
    };
    window.__xboxE2eWindowEvents.push(row);
  }, true);
  window.addEventListener(type, event => {
    const target = event.target instanceof Element ? event.target : null;
    window.__xboxE2eWindowEvents.push({
      where:"window-bubble",type,
      target:target && target.tagName,
      targetClass:target && String(target.className || "").slice(0,120),
      cardKey:target && target.closest("[data-xbox-open]")?.dataset.xboxOpen || null,
      defaultPrevented:event.defaultPrevented
    });
  }, false);
});
["pointerdown","pointerup","mousedown","mouseup","click"].forEach(type => {
  document.addEventListener(type, event => {
    const target = event.target instanceof Element ? event.target : null;
    const button = target ? target.closest("[data-xbox-open]") : null;
    window.__xboxE2ePointerEvents.push({
      type, target:target && target.tagName,
      targetClass:target && String(target.className || "").slice(0,120),
      cardKey:button && button.dataset.xboxOpen,
      trusted:event.isTrusted, defaultPrevented:event.defaultPrevented
    });
  }, true);
});
document.addEventListener("click", event => {
  const target = event.target instanceof Element ? event.target : null;
  const button = target ? target.closest("[data-xbox-open]") : null;
  window.__xboxE2eAllClicks.push({
    target:target && target.tagName,
    targetClass:target && String(target.className || "").slice(0,120),
    cardKey:button && button.dataset.xboxOpen,
    trusted:event.isTrusted,
    defaultPrevented:event.defaultPrevented
  });
  if (button) window.__xboxE2eOpenClicks.push({
    phase:"capture", key:button.dataset.xboxOpen, defaultPrevented:event.defaultPrevented
  });
}, true);
document.addEventListener("click", event => {
  const target = event.target instanceof Element ? event.target : null;
  const button = target ? target.closest("[data-xbox-open]") : null;
  if (button) window.__xboxE2eOpenClicks.push({
    phase:"bubble", key:button.dataset.xboxOpen, defaultPrevented:event.defaultPrevented,
    modalHidden:document.querySelector("[data-xbox-modal]")?.hidden
  });
}, false);
</script>
<script src="/themes/257033/assets/xbox-catalogue-core.js"></script>
</body>
</html>
"""


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    fixture_html = FIXTURE.encode("utf-8")

    def do_GET(self) -> None:
        request_path = self.path.split("?", 1)[0].rstrip("/")
        if request_path == "/game-pass-ultimate-zaidimu-katalogas":
            payload = self.fixture_html
        elif request_path == "/xbox-game-pass-ultimate-spiele":
            payload = self.fixture_html.replace(b'<html lang="lt">', b'<html lang="de">').replace(
                b'data-xbox-locale="lt"', b'data-xbox-locale="de"'
            )
        else:
            super().do_GET()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, _format: str, *args: Any) -> None:
        pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def facet_token(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").replace("™", "").replace("®", "").replace("©", ""))
    text = "".join(char for char in text if not unicodedata.combining(char)).lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text)).strip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--theme-dir", required=True, type=Path)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = parser.parse_args()

    theme_dir = args.theme_dir.resolve()
    repo_root = args.repo_root.resolve()
    assets = theme_dir / "assets"
    required = [
        assets / "custom.css",
        assets / "xbox-catalogue-core.js",
        assets / "xbox-essential.json",
        assets / "xbox-catalogue-local-metadata.json",
        assets / "xbox-catalogue-playtime.json",
        assets / "xbox-catalogue-gamepass-dlc.json",
    ]
    missing = [str(path) for path in required if not path.is_file()]
    require(not missing, "Prepared SellAuth theme is missing browser assets: " + ", ".join(missing))
    # The historical fallback feed is retired from the repository and is
    # not required by the prepared storefront. An older copy may remain inert
    # in the remote theme because the publisher intentionally never deletes files.

    feed_path = repo_root / "xbox-essential.json"
    if not feed_path.is_file():
        feed_path = assets / "xbox-essential.json"
    feed = json.loads(feed_path.read_text(encoding="utf-8"))
    games = feed.get("games", [])
    ultimate_games = [
        game for game in games
        if (game.get("ultimate") or "ultimate" in (game.get("plans") or [])) and game.get("name")
    ]
    media_candidates = [
        game for game in ultimate_games
        if game.get("cover_url") and game.get("screenshot_urls") and game.get("trailers")
    ]
    candidate = next(iter(media_candidates), None)
    require(candidate is not None,
            "No Ultimate game has both Microsoft screenshots and trailer data for card/media E2E.")
    facts_candidate = next((
        game for game in ultimate_games
        if game.get("approximate_size_bytes")
        and (game.get("content_rating_value") or game.get("content_rating_age") is not None)
    ), None)
    require(facts_candidate is not None,
            "No Ultimate game has both Microsoft install size and parsed age rating for card-facts E2E.")
    candidate_name = str(candidate["name"])
    facts_candidate_name = str(facts_candidate["name"])
    candidate_year = str(candidate.get("year") or "")
    candidate_genre = str((candidate.get("genres") or [""])[0] or "")
    candidate_genre_token = facet_token(candidate_genre)

    args.artifacts.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(QuietHandler, directory=str(repo_root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}/game-pass-ultimate-zaidimu-katalogas?lang=lt"
    results: list[dict[str, Any]] = []

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                # Desktop: feed, facet state, URL persistence, modal and image lightbox.
                desktop = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
                desktop_errors: list[str] = []
                desktop.on("pageerror", lambda error: desktop_errors.append(str(error)))
                response = desktop.goto(base_url, wait_until="domcontentloaded")
                require(response is not None and response.status == 200, "Desktop fixture did not load.")
                detail_stylesheet = desktop.locator('link[href*="subli-game-detail-cinematic.css"]')
                require(detail_stylesheet.count() == 1, "Canonical cinematic detail stylesheet is not linked in the browser fixture.")
                css_response = desktop.request.get(f"http://127.0.0.1:{server.server_port}/themes/257033/assets/subli-game-detail-cinematic.css")
                require(css_response.status == 200, "Canonical cinematic detail stylesheet did not load from the prepared theme assets.")
                desktop.wait_for_function(
                    "() => document.querySelectorAll('[data-xbox-grid] [data-xbox-open]').length > 0",
                    timeout=90000,
                )
                desktop.wait_for_selector("[data-xbox-facet-panel] [data-xbox-facet-group]", state="attached", timeout=30000)
                desktop.locator("[data-xbox-mobile-filters-toggle]").click()
                require(not desktop.locator("[data-xbox-platform-filter]").is_visible(),
                        "Legacy platform select is still visible outside the unified facet filters.")
                require(not desktop.locator("[data-xbox-duration-filter]").is_visible(),
                        "Legacy duration select is still visible outside the unified facet filters.")
                desktop_cards = desktop.locator("[data-xbox-grid] [data-xbox-open]").count()
                require(desktop_cards > 0, "Desktop catalogue loaded no game cards.")
                desktop.evaluate("window.scrollTo(0, 0)")
                desktop.screenshot(path=str(args.artifacts / "catalogue-desktop.png"), full_page=True)
                results.append({"case": "desktop catalogue load", "cards": desktop_cards, "status": desktop.locator("[data-xbox-status]").inner_text()})

                # German localized pages must now use the canonical JSON map.
                # The older eager JS map is retired and retained only as a tiny
                # no-delete tombstone in the prepared theme.
                localized = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
                localized_errors: list[str] = []
                localized.on("pageerror", lambda error: localized_errors.append(str(error)))
                localized_url = f"http://127.0.0.1:{server.server_port}/xbox-game-pass-ultimate-spiele?lang=de"
                localized_response = localized.goto(localized_url, wait_until="domcontentloaded")
                require(localized_response is not None and localized_response.status == 200,
                        "German localized catalogue fixture did not load.")
                localized.wait_for_function(
                    "() => document.querySelector('[data-xbox-essential]')?.dataset.localizedDescriptionMapSource === 'json-fetch-fallback'",
                    timeout=90000,
                )
                localized.wait_for_function(
                    "() => document.querySelectorAll('[data-xbox-grid] [data-xbox-open]').length > 0",
                    timeout=90000,
                )
                localized_state = localized.locator("[data-xbox-essential]").get_attribute("data-localized-description-map-source")
                require(localized_state == "json-fetch-fallback",
                        f"German descriptions did not load from canonical JSON: {localized_state}")
                require(not localized_errors, "German locale JavaScript errors: " + "; ".join(localized_errors))
                localized.close()
                results.append({"case": "German localized descriptions load from canonical JSON", "source": localized_state})

                # Assert the facet groups are hydrated, then select values that
                # are actually available after each render. Facet options narrow
                # with the result set, so pre-filter genre values are not stable.
                initial_groups = {
                    group: desktop.locator(f'[data-xbox-facet-group="{group}"]').count()
                    for group in ("plans", "years", "platforms", "genres", "modes", "playtime", "sizes", "ratings")
                }
                require(initial_groups["plans"] > 0, "Game Pass plan facets were not rendered.")
                require(initial_groups["years"] > 0, "Release-year facets were not rendered.")
                require(initial_groups["genres"] > 0, "Genre facets were not rendered.")

                def select_facet(group: str, preferred: str | None = None) -> str:
                    selector = f'[data-xbox-facet-group="{group}"]'
                    options = desktop.locator(selector)
                    if preferred is not None:
                        options = desktop.locator(selector + f'[value="{preferred}"]')
                    require(options.count() > 0, f"No current options are available for the {group} facet.")
                    checkbox = options.first
                    selected_value = checkbox.get_attribute("value") or ""
                    details = desktop.locator("[data-xbox-facet-panel] .sa-xbox-facet-group").filter(has=checkbox)
                    details.locator("summary").click()
                    checkbox.check()
                    desktop.wait_for_timeout(200)
                    return selected_value

                select_facet("plans", "ultimate")
                selected_year = select_facet("years")
                query = desktop.evaluate("() => Object.fromEntries(new URLSearchParams(location.search).entries())")
                require(query.get("xf-plan") == "ultimate", "Game Pass plan facet was not serialized to the URL.")
                require(query.get("xf-year") == selected_year, "Release-year facet was not serialized to the URL.")
                require(desktop.locator("[data-xbox-facet-clear]").count() == 1, "Facet clear control was not rendered.")
                desktop.locator("[data-xbox-facet-clear]").click()
                desktop.wait_for_timeout(150)
                require("xf-plan" not in desktop.url and "xf-year" not in desktop.url,
                        "Clearing facets did not clear the URL state.")
                results.append({"case": "advanced facets + URL state", "selected": ["ultimate", selected_year],
                                "facet_groups": initial_groups})
                # Close the overlay before interacting with cards beneath the toolbar.
                desktop_filter_toggle = desktop.locator("[data-xbox-mobile-filters-toggle]")
                if desktop_filter_toggle.get_attribute("aria-expanded") == "true":
                    desktop_filter_toggle.click()

                # Validate Microsoft API facts on a representative card before
                # returning to the screenshot + video candidate for modal playback.
                desktop.locator("[data-xbox-search]").fill(facts_candidate_name)
                facts_card = desktop.locator("[data-xbox-grid] [data-xbox-open]").filter(has_text=facts_candidate_name).first
                facts_card.wait_for(state="visible", timeout=30000)
                require(facts_card.locator("[data-xbox-card-fact-size]").count() == 1,
                        f"Microsoft install size is missing from the game card: {facts_candidate_name}")
                require(facts_card.locator("[data-xbox-card-fact-rating]").count() == 1,
                        f"Microsoft age rating is missing from the game card: {facts_candidate_name}")
                card_facts = facts_card.locator("[data-xbox-card-facts]").inner_text()
                desktop.locator("[data-xbox-search]").fill(candidate_name)
                matching_card = desktop.locator("[data-xbox-grid] [data-xbox-open]").filter(has_text=candidate_name).first
                matching_card.wait_for(state="visible", timeout=30000)
                cover_container = matching_card.locator(".sa-xbox-game-cover")
                require(cover_container.count() == 1, f"Microsoft cover container is missing from the card: {candidate_name}")
                desktop.wait_for_function("""container => {
                  const image = container.querySelector('img');
                  return !!container.querySelector('[data-xbox-cover-fallback]') ||
                    !!(image && image.complete && image.naturalWidth > 0);
                }""", arg=cover_container.element_handle(), timeout=30000)
                cover_state = cover_container.evaluate("""container => {
                  const image = container.querySelector('img');
                  const fallback = container.querySelector('[data-xbox-cover-fallback]');
                  const style = image ? getComputedStyle(image) : null;
                  return {
                    imageLoaded:!!(image && image.naturalWidth > 0),
                    fallback:!!fallback,
                    fallbackLabel:fallback && fallback.getAttribute('aria-label'),
                    objectFit:style && style.objectFit,
                    objectPosition:style && style.objectPosition,
                    transform:style && style.transform,
                    naturalWidth:image && image.naturalWidth || 0,
                    naturalHeight:image && image.naturalHeight || 0
                  };
                }""")
                require(cover_state["imageLoaded"] or cover_state["fallback"],
                        f"Microsoft cover has neither a loaded image nor a resilient fallback: {candidate_name}: {cover_state}")
                if cover_state["imageLoaded"]:
                    require(cover_state["objectFit"] == "contain",
                            f"Microsoft cover is cropped instead of fully contained: {cover_state}")
                    require(cover_state["transform"] == "none",
                            f"Microsoft cover is zoomed and may be clipped: {cover_state}")
                else:
                    require(bool(cover_state["fallbackLabel"]),
                            f"Microsoft cover fallback is missing an accessible title: {candidate_name}: {cover_state}")

                # Force a deterministic image error to prove an unreachable CDN
                # image is replaced by a named visual fallback instead of a blank tile.
                fallback_probe = desktop.evaluate("""() => {
                  const root = document.querySelector('[data-xbox-essential]');
                  const fixture = document.createElement('div');
                  fixture.dataset.xboxOpen = 'fallback-probe';
                  fixture.innerHTML = '<div class="sa-xbox-game-cover"><img alt="Fallback Probe Game" src="https://invalid.example.test/cover.webp"></div><span class="sa-xbox-game-title">Fallback Probe Game</span>';
                  root.appendChild(fixture);
                  fixture.querySelector('img').dispatchEvent(new Event('error', {bubbles:true}));
                  const node = fixture.querySelector('[data-xbox-cover-fallback]');
                  const result = {
                    rendered:!!node,
                    label:node && node.getAttribute('aria-label'),
                    mark:node && node.querySelector('.sa-xbox-cover-fallback-mark')?.textContent,
                    title:node && node.querySelector('.sa-xbox-cover-fallback-title')?.textContent
                  };
                  fixture.remove();
                  return result;
                }""")
                require(fallback_probe["rendered"] and fallback_probe["label"] == "Fallback Probe Game",
                        f"Broken cover image did not produce an accessible fallback: {fallback_probe}")
                clicked_game_key = matching_card.get_attribute("data-xbox-open") or ""
                require(matching_card.locator("[data-xbox-card-media]").count() == 0,
                        "Catalogue cards must not render screenshot/video thumbnail strips; media belongs in the detail modal.")
                click_target = matching_card.evaluate("""element => {
                  const rect = element.getBoundingClientRect();
                  const x = rect.left + rect.width / 2;
                  const y = rect.top + rect.height / 2;
                  const hit = document.elementFromPoint(x, y);
                  const describe = node => node && ({
                    tag:node.tagName, className:String(node.className || "").slice(0,120),
                    cardKey:node.closest && node.closest("[data-xbox-open]")?.dataset.xboxOpen || null,
                    pointerEvents:getComputedStyle(node).pointerEvents
                  });
                  return {
                    rect:{left:rect.left,top:rect.top,width:rect.width,height:rect.height},
                    center:{x,y}, disabled:element.disabled,
                    pointerEvents:getComputedStyle(element).pointerEvents,
                    hit:describe(hit), ariaExpanded:document.querySelector("[data-xbox-mobile-filters-toggle]")?.getAttribute("aria-expanded"),
                    filterPanelOpen:document.querySelector("[data-xbox-mobile-filter-controls]")?.classList.contains("is-open")
                  };
                }""")
                card_title = matching_card.locator(".sa-xbox-game-title")
                card_title.wait_for(state="visible", timeout=10000)
                card_title.scroll_into_view_if_needed()
                title_hit_target = card_title.evaluate("""element => {
                  const rect = element.getBoundingClientRect();
                  const x = Math.max(1, Math.min(window.innerWidth - 2, rect.left + rect.width / 2));
                  const y = Math.max(1, Math.min(window.innerHeight - 2, rect.top + rect.height / 2));
                  const hit = document.elementFromPoint(x, y);
                  const describe = node => node && ({
                    tag:node.tagName, className:String(node.className || "").slice(0,120),
                    cardKey:node.closest && node.closest("[data-xbox-open]")?.dataset.xboxOpen || null,
                    pointerEvents:getComputedStyle(node).pointerEvents
                  });
                  return {x,y,rect:{left:rect.left,top:rect.top,width:rect.width,height:rect.height},
                          hit:describe(hit), own:describe(element),
                          button:describe(element.closest("[data-xbox-open]"))};
                }""")
                desktop.screenshot(path=str(args.artifacts / "catalogue-desktop-card-debug.png"), full_page=True)
                # Send a real pointer/mouse click at the visible title centre.
                desktop.mouse.click(title_hit_target["x"], title_hit_target["y"])
                desktop.wait_for_timeout(250)
                fallback_click_point = None
                if desktop.locator("[data-xbox-modal]").is_hidden():
                    # Retry at a visible point inside the card image and record
                    # the hit-tested node; this distinguishes overlay issues
                    # from a missing/dead delegated click handler.
                    fallback_click_point = matching_card.evaluate("""element => {
                      const rect = element.getBoundingClientRect();
                      const x = rect.left + rect.width / 2;
                      const y = rect.top + Math.min(rect.height / 2, 180);
                      const hit = document.elementFromPoint(x, y);
                      return {x,y,hitTag:hit && hit.tagName,
                        hitClass:hit && String(hit.className || "").slice(0,120),
                        cardKey:hit && hit.closest && hit.closest("[data-xbox-open]")?.dataset.xboxOpen || null};
                    }""")
                    desktop.mouse.click(fallback_click_point["x"], fallback_click_point["y"])
                    desktop.wait_for_timeout(250)
                modal_state = desktop.locator("[data-xbox-modal]").evaluate(
                    "element => ({hidden:element.hidden, ariaHidden:element.getAttribute('aria-hidden')})"
                )
                click_events = desktop.evaluate("""() => ({
                  card:window.__xboxE2eOpenClicks || [],
                  all:window.__xboxE2eAllClicks || [],
                  pointer:window.__xboxE2ePointerEvents || [],
                  cancelCalls:window.__xboxE2eCancelCalls || [],
                  windowEvents:window.__xboxE2eWindowEvents || []
                })""")
                feed_match = desktop.evaluate("""async key => {
                  const script = document.querySelector('script[src*="xbox-catalogue-core.js"]');
                  const feedUrl = new URL("xbox-essential.json", script.src).href;
                  const response = await fetch(feedUrl);
                  const payload = await response.json();
                  const games = Array.isArray(payload) ? payload : (payload.games || []);
                  const match = games.find(game => game.url === key || game.name === key);
                  return {feedUrl, matched:!!match, matchedName:match && match.name, matchedUrl:match && match.url};
                }""", clicked_game_key)
                require(not modal_state["hidden"],
                        "Game modal did not open after clicking the matching card. "
                        + json.dumps({"game": candidate_name, "key": clicked_game_key,
                                      "modal": modal_state, "page_errors": desktop_errors,
                                      "click_target": click_target, "title_hit_target": title_hit_target,
                                      "fallback_click_point": fallback_click_point,
                                      "click_events": click_events, "feed_match": feed_match}, ensure_ascii=False))
                modal_title = desktop.locator("[data-xbox-modal-title]").inner_text()
                require(candidate_name.lower() in modal_title.lower(), "Opened modal title does not match the selected game.")
                gallery_items = desktop.locator("[data-xbox-gallery-open]")
                gallery_count = gallery_items.count()
                if gallery_count:
                    gallery_items.first.click()
                    lightbox = desktop.locator("[data-xbox-gallery-lightbox]")
                    desktop.wait_for_function(
                        "() => { const el=document.querySelector('[data-xbox-gallery-lightbox]'); return el && !el.hidden; }",
                        timeout=10000,
                    )
                    require(lightbox.locator("[data-xbox-gallery-lightbox-image]").get_attribute("src") is not None,
                            "Gallery lightbox did not receive an image URL.")
                    lightbox.locator("[data-xbox-gallery-close]").click()
                desktop.keyboard.press("Escape")
                desktop.wait_for_function(
                    "() => { const el=document.querySelector('[data-xbox-modal]'); return el && el.hidden; }",
                    timeout=10000,
                )
                require(not desktop_errors, "Desktop JavaScript errors: " + "; ".join(desktop_errors))
                modal_video_count = desktop.locator(".sa-xbox-media-videos").count()
                require(modal_video_count > 0, "Microsoft trailer player was not rendered in the game modal.")
                require(desktop.locator(".sa-xbox-media-video a").count() == 0,
                        "Raw Open trailer/DASH stream links must not be exposed; playback stays in the modal player.")
                require(desktop.locator(".sa-xbox-media-video video, .sa-xbox-media-video iframe").count() > 0,
                        "The modal trailer section must contain an embedded/native player.")
                results.append({"case": "clean cover cards + size/age + modal gallery/video", "title": modal_title,
                                "gallery_images": gallery_count, "video_sections": modal_video_count,
                                "card_facts": card_facts, "cover_state": cover_state, "fallback_probe": fallback_probe})

                # Mobile viewport/touch emulation: ensure the real theme CSS and
                # patched JavaScript keep the controls and modal within 390 px.
                mobile = browser.new_page(
                    viewport={"width": 390, "height": 844},
                    device_scale_factor=3,
                    is_mobile=True,
                    has_touch=True,
                )
                mobile_errors: list[str] = []
                mobile.on("pageerror", lambda error: mobile_errors.append(str(error)))
                mobile.goto(base_url, wait_until="domcontentloaded")
                mobile.wait_for_function(
                    "() => document.querySelectorAll('[data-xbox-grid] [data-xbox-open]').length > 0",
                    timeout=90000,
                )
                mobile.wait_for_selector("[data-xbox-facet-panel]", state="attached", timeout=30000)
                toggle = mobile.locator("[data-xbox-mobile-filters-toggle]")
                toggle.click()
                require(toggle.get_attribute("aria-expanded") == "true", "Mobile filter toggle did not set aria-expanded=true.")
                panel_open = mobile.locator("[data-xbox-mobile-filter-controls]").evaluate(
                    "element => element.classList.contains('is-open')"
                )
                require(panel_open, "Mobile filter panel did not open.")
                mobile_metrics = mobile.evaluate("""() => {
                  const panel = document.querySelector('[data-xbox-mobile-filter-controls]');
                  const rect = panel.getBoundingClientRect();
                  return {
                    viewport: window.innerWidth,
                    viewportHeight: window.innerHeight,
                    document: document.documentElement.scrollWidth,
                    panelLeft: rect.left,
                    panelRight: rect.right,
                    panelWidth: rect.width,
                    panelHeight: rect.height
                  };
                }""")
                require(mobile_metrics["document"] <= mobile_metrics["viewport"] + 1,
                        f"Mobile page has horizontal overflow: {mobile_metrics}")
                require(mobile_metrics["panelLeft"] >= -1 and mobile_metrics["panelRight"] <= mobile_metrics["viewport"] + 1,
                        f"Mobile filter panel escapes the viewport: {mobile_metrics}")
                require(mobile_metrics["panelHeight"] <= mobile_metrics["viewportHeight"] * 0.68,
                        f"Mobile filter panel covers too much of the screen: {mobile_metrics}")
                mobile.screenshot(path=str(args.artifacts / "catalogue-mobile-390.png"), full_page=False)
                mobile.keyboard.press("Escape")
                mobile.wait_for_function(
                    "() => !document.querySelector('[data-xbox-mobile-filter-controls]')?.classList.contains('is-open')",
                    timeout=5000,
                )
                require(toggle.get_attribute("aria-expanded") == "false",
                        "Escape did not reset the mobile filter toggle aria-expanded state.")
                mobile.locator("[data-xbox-search]").fill(candidate_name)
                mobile_card = mobile.locator("[data-xbox-grid] [data-xbox-open]").filter(has_text=candidate_name).first
                mobile_card.wait_for(state="visible", timeout=30000)
                mobile_cover_container = mobile_card.locator(".sa-xbox-game-cover")
                require(mobile_cover_container.count() == 1, "Mobile catalogue card is missing the cover container.")
                mobile.wait_for_function("""container => {
                  const image = container.querySelector('img');
                  return !!container.querySelector('[data-xbox-cover-fallback]') ||
                    !!(image && image.complete && image.naturalWidth > 0);
                }""", arg=mobile_cover_container.element_handle(), timeout=30000)
                mobile_cover_state = mobile_cover_container.evaluate("""container => {
                  const image = container.querySelector('img');
                  const fallback = container.querySelector('[data-xbox-cover-fallback]');
                  const style = image ? getComputedStyle(image) : null;
                  return {
                    imageLoaded:!!(image && image.naturalWidth > 0),
                    fallback:!!fallback,
                    objectFit:style && style.objectFit,
                    transform:style && style.transform
                  };
                }""")
                require(mobile_cover_state["imageLoaded"] or mobile_cover_state["fallback"],
                        f"Mobile cover has neither an image nor fallback: {mobile_cover_state}")
                if mobile_cover_state["imageLoaded"]:
                    require(mobile_cover_state["objectFit"] == "contain" and mobile_cover_state["transform"] == "none",
                            f"Mobile Microsoft cover is cropped or zoomed: {mobile_cover_state}")
                require(mobile_card.locator("[data-xbox-card-media]").count() == 0,
                        "Mobile catalogue cards must not render screenshot/video thumbnail strips.")
                mobile_title = mobile_card.locator(".sa-xbox-game-title")
                mobile_title.wait_for(state="visible", timeout=10000)
                mobile_title.scroll_into_view_if_needed()
                mobile_hit = mobile_title.evaluate("""element => {
                  const rect = element.getBoundingClientRect();
                  const x = Math.max(1, Math.min(window.innerWidth - 2, rect.left + rect.width / 2));
                  const y = Math.max(1, Math.min(window.innerHeight - 2, rect.top + rect.height / 2));
                  const hit = document.elementFromPoint(x, y);
                  const describe = node => node && ({
                    tag:node.tagName, className:String(node.className || "").slice(0,120),
                    cardKey:node.closest && node.closest("[data-xbox-open]")?.dataset.xboxOpen || null,
                    pointerEvents:getComputedStyle(node).pointerEvents
                  });
                  return {
                    x,y,rect:{left:rect.left,top:rect.top,width:rect.width,height:rect.height},
                    own:describe(element), hit:describe(hit),
                    card:describe(element.closest("[data-xbox-open]")),
                    filterOpen:document.querySelector("[data-xbox-mobile-filter-controls]")?.classList.contains("is-open")
                  };
                }""")
                mobile.screenshot(path=str(args.artifacts / "catalogue-mobile-card-debug.png"), full_page=False)
                # First send a real touch tap, matching the mobile interaction.
                mobile.touchscreen.tap(mobile_hit["x"], mobile_hit["y"])
                mobile.wait_for_timeout(300)
                tap_result = mobile.locator("[data-xbox-modal]").evaluate(
                    "element => ({hidden:element.hidden, ariaHidden:element.getAttribute('aria-hidden')})"
                )
                if tap_result["hidden"]:
                    # Fall back to the exact title coordinate using a real mouse
                    # pointer only to isolate touch-specific event handling.
                    mobile.mouse.click(mobile_hit["x"], mobile_hit["y"])
                    mobile.wait_for_timeout(300)
                modal_state = mobile.locator("[data-xbox-modal]").evaluate(
                    "element => ({hidden:element.hidden, ariaHidden:element.getAttribute('aria-hidden')})"
                )
                if modal_state["hidden"]:
                    mobile.screenshot(path=str(args.artifacts / "catalogue-mobile-modal-failure.png"), full_page=True)
                    mobile_diagnostics = mobile.evaluate("""() => ({
                      viewport:{width:innerWidth,height:innerHeight,scrollY},
                      cards:[...document.querySelectorAll("[data-xbox-grid] [data-xbox-open]")].slice(0,5).map(el => ({
                        key:el.dataset.xboxOpen,text:el.innerText.slice(0,100),rect:(() => {const r=el.getBoundingClientRect();return {left:r.left,top:r.top,width:r.width,height:r.height}})()
                      })),
                      clickEvents:window.__xboxE2eOpenClicks || [],
                      allClicks:window.__xboxE2eAllClicks || [],
                      pointerEvents:window.__xboxE2ePointerEvents || [],
                      windowEvents:window.__xboxE2eWindowEvents || [],
                      pageErrors:[]
                    })""")
                    raise AssertionError("Mobile game modal did not open after touch tap / mouse retry. "
                        + json.dumps({"game":candidate_name,"hit":mobile_hit,"tap_result":tap_result,
                                      "modal":modal_state,"diagnostics":mobile_diagnostics,
                                      "page_errors":mobile_errors},ensure_ascii=False))
                modal_metrics = mobile.locator(".sa-xbox-modal-card[role='dialog']").evaluate("""element => {
                  const rect = element.getBoundingClientRect();
                  const style = getComputedStyle(element);
                  return {
                    left:rect.left, right:rect.right, top:rect.top, bottom:rect.bottom,
                    width:rect.width, height:rect.height, viewport:window.innerWidth,
                    visible:style.display !== "none" && style.visibility !== "hidden"
                  };
                }""")
                require(modal_metrics["left"] >= -1 and modal_metrics["right"] <= modal_metrics["viewport"] + 1,
                        f"Mobile game modal escapes the viewport: {modal_metrics}")
                mobile.screenshot(path=str(args.artifacts / "catalogue-mobile-modal.png"), full_page=False)
                mobile.keyboard.press("Escape")
                mobile.wait_for_function(
                    "() => { const el=document.querySelector('[data-xbox-modal]'); return el && el.hidden; }",
                    timeout=10000,
                )
                require(not mobile_errors, "Mobile JavaScript errors: " + "; ".join(mobile_errors))
                results.append({"case": "mobile 390x844 touch viewport", "filter_panel": mobile_metrics, "modal": modal_metrics})

            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

    print(json.dumps({"status": "passed", "results": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
