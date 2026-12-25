# Data-source ownership and migration rules

This document defines which source is authoritative for each catalogue field. It is intended to prevent duplicate sources, stale overrides and silent data loss.

## Canonical stores

| Path | Role | Writable by |
| --- | --- | --- |
| `data/catalogue.local.json` | Durable merged local database; active and unavailable records | Validated sync pipeline |
| `data/editorial/xbox-catalogue-playtime.json` | Playtime estimates and provenance | Playtime-domain maintenance |
| `data/editorial/xbox-catalogue-local-metadata.json` | Game modes and game style | Local gameplay-metadata maintenance |
| `data/editorial/xbox-game-pass-ultimate-*-descriptions.json` | Per-language localized descriptions and provenance | Translation/editorial maintenance |
| `data/editorial/xbox-catalogue-dlc-index.json` | Optional DLC metadata and base-game relation hints | DLC-domain maintenance |
| `xbox-essential.json` | Generated active storefront catalogue | Sync pipeline only |
| `upcoming-game-pass-games.json` and HTML | Generated Upcoming feed | Sync pipeline only |
| `data/editorial/xbox-catalogue-gamepass-dlc.json` | Generated Microsoft-eligible Game Pass DLC feed | Sync pipeline only |

The local database is the durable merged record store. The dedicated domain files remain the editing sources for their respective local fields. The generated storefront feed is an output, not a backup or bootstrap source.

## Ownership rules

### Microsoft-owned product data

The Microsoft API owns:
- Microsoft product ID, source product IDs, product name and Microsoft Store URL;
- current Game Pass membership, new/leaving flags and official plan dates;
- the description for the configured Microsoft sync locale;
- developer, publisher, genres and platforms;
- poster/tile/cover artwork, hero and titled-hero images, all supported image assets, screenshots and trailers;
- approximate install size;
- the original content-rating object and its parsed rating system, rating value and age;
- product type, including the `Game` versus `Durable` distinction used for DLC.

Local records must not set or restore any of these fields over a Microsoft response. When the API mapper emits an empty value for a Microsoft-owned field, it clears the stale cached value. No hard-coded external cover, gallery or video fallback is an authoritative source.

**SellAuth UI integration:** this PR includes the UI patch for the current theme: one multi-facet filter panel (plans, years, platforms, genres, modes, playtime, install size and rating), Microsoft screenshot/video previews and API-backed size/age facts on game cards, plus the full modal gallery and video playback. The patch is tested against a freshly pulled disposable copy of theme `257033` in desktop and mobile browser E2E. The live theme is changed only by the separate, explicitly approved publish workflow after merge.

### Locally owned domains

- **Playtime:** `xbox-catalogue-playtime.json` contains estimates, estimate types, sources, confidence and verification dates. It is not a product-facts source.
- **Gameplay classification:** `xbox-catalogue-local-metadata.json` contains only `game_modes` and `game_style`.
- **Localized text:** the nine language-specific description JSON files remain separate and are the canonical locale-description assets. Their product ID is used when verified. The Microsoft description takes precedence in the configured sync locale; local translation text must not replace it.
- **DLC relation hints:** `xbox-catalogue-dlc-index.json` may enrich the base-game relation of DLC that Microsoft has independently confirmed as Game Pass eligible. It cannot make a row active, create a Microsoft product ID or classify a game as DLC.
- **Community and notes:** these remain locally stored and cannot override Microsoft-owned product facts or media.

## Identity and matching

1. Use the exact Microsoft product ID whenever the domain row has one.
2. For a legacy row without a product ID, normalize the title and require a unique exact title/year match.
3. If there are multiple candidates or no candidate, do not guess. Keep the source row intact, report it as ambiguous/unmatched and skip it for that sync.
4. Never use a loose title similarity to infer an identity or DLC parent.
5. A product omitted from one Microsoft snapshot is retained in the local database with unavailable status.

## Migration result recorded in this branch

The previous mixed `manual-game-enrichment.json` input was read and its relevant values migrated into the domain-specific files:

- The playtime domain now contains 619 unique title/year rows (down from 675). The 56 duplicate rows were consolidated only after confirming that all overlapping non-empty values agreed. 338 rows received an explicit product ID from the old ID-keyed record; another 25 received an ID only through a unique exact DB match. 256 historical playtime rows remain without a verified ID and are not force-matched.
- The local metadata domain now contains 430 rows: 424 product-ID-keyed rows sourced from the current durable DB and six older rows retained because their identity could not be established uniquely.
- The localized descriptions remain in separate LT, EN, DE, FR, ES, PL, IT, NL and PT JSON files. The DE/FR/ES JSON maps are canonical: they contain more entries than the old eagerly preloaded JS maps and are now loaded through the shared JSON loader. The old DE/FR/ES JS maps are retired, while their remote paths are retained as tiny non-executable tombstones so publishing can still report zero deletions. The 95 LT, 98 EN and 95 each DE/FR/ES descriptions migrated from the old overlay match their existing language-file text exactly. Their verified product IDs and per-description source URL, verification date and style are stored beside the description.
- The old overlay's playtime and translation provenance was moved into those same domain files. Its DB shadow metadata is removed during the next validated sync after the dedicated sources have been applied.

The legacy `xbox-catalogue-fallback.json` duplicate was removed from the active repository after an audit of its 690 rows. It had no Microsoft Product IDs; Microsoft-owned facts were stale, and its locally owned playtime, gameplay metadata and LT/EN descriptions were checked against their dedicated domain files. Nothing needs to be restored from that file. The audit report remains at `docs/xbox-catalogue-fallback-audit.md`; the original file is recoverable only from Git history and is not copied into runtime or SellAuth assets.

## DLC eligibility

A DLC row is eligible for the published Game Pass DLC feed only when both conditions are true:
- Microsoft identifies the product as `Durable`;
- the Microsoft snapshot confirms that exact product ID in at least one active Game Pass plan.

The DLC metadata index can add a verified parent-game hint after eligibility is established. It cannot add membership. DLC stays separate from the game-card collection and game-count calculations.

## Generated assets, rollback and publication

- Do not use a previous generated storefront JSON to bootstrap or restore the durable database.
- Do not write full-catalogue backup copies or versioned catalogue snapshots on each sync/deploy.
- Git history is the rollback mechanism for source, domain data and generated outputs.
- A pull request must not publish the SellAuth theme.
- Scheduled synchronization must not publish the SellAuth theme.
- A live theme publish requires a manual workflow dispatch on `main` with `publish_sellauth=true`.
- The Theme CLI must pull the current theme and report a completed push with zero deletions.
