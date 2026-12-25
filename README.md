# Subli.one — Local-first Xbox catalogue

## Architecture and data ownership

`data/catalogue.local.json` is the canonical, durable database. Microsoft is the authoritative source for official game facts and Game Pass membership. The JSON files published into SellAuth are generated views of the validated local database; the browser reads catalogue data from the SellAuth theme and does not call Microsoft or GitHub data feeds.

| Domain | Source of truth | Rules |
| --- | --- | --- |
| Game identity, Microsoft product IDs, names and Store URLs | Microsoft API, persisted in local DB | Match by product ID; only an unambiguous title/year match is allowed for one-time legacy identity migration |
| Description, release date/year, developer, publisher, genre, platform | Microsoft API | Refresh from every complete snapshot; do not retain stale Microsoft facts when a field is now empty |
| Cover, hero/titled hero, screenshots, trailers | Microsoft API | Retain raw trailer objects and all screenshot URLs; do not manually curate/replace Microsoft media |
| Approximate size and age rating | Microsoft API | Preserve the raw Microsoft value and rating taxonomy exactly; readable labels are additional derived fields only |
| Current Game Pass plans, new/leaving flags and official dates | Microsoft plan SIGLs and hydrated product data | Only a complete, validated Microsoft snapshot may update membership |
| Playtime estimates | `xbox-catalogue-playtime.json` | Local-owned; never overwritten by Microsoft |
| Localized descriptions | Separate locale description JSON files (LT/EN/DE/FR/ES) | Local-owned; never overwrite the Microsoft description field |
| Game modes, style, community fields, notes and SEO | `xbox-catalogue-local-metadata.json` | Local-owned; only this file controls these fields |
| DLC editorial metadata and reviewed relationships | `xbox-catalogue-dlc-index.json` | Enriches a verified DLC record; cannot add a DLC to the active Game Pass feed |
| Other legacy / historical research | Dedicated files under `data/editorial/` | Remains separate by domain; no broad overlay is applied at runtime |

Unknown local fields are preserved. Microsoft-owned fields are refreshed authoritatively from a complete snapshot, including clearing old values when the current source provides no value. Local-owned fields are merged only from their designated source file.

## Canonical local database

- `data/catalogue.local.json` stores all known games, DLC, non-game product audits and local metadata.
- `xbox-essential.json` is a generated storefront view, not a database or recovery source.
- `upcoming-game-pass-games.json` and `xbox-essential-added-dates.json` are generated feeds.
- A game absent from one complete Microsoft snapshot is retained in the database with `availability.is_current=false`.
- DLC absent from the current Game Pass Durable snapshot is retained in `db.dlc` but marked inactive and omitted from the active storefront DLC array.
- No current sync path bootstraps the local database from `xbox-essential.json`. If the canonical DB is missing, sync stops and requires an explicit migration.

## Microsoft synchronization

The server-side pipeline:

1. Fetches the Microsoft plan-scoped SIGL lists.
2. Fetches both `RemoteHighSapphire0` and `MobileDetailsForConsole` hydration responses in bounded batches.
3. Requires every requested product ID to be returned by both hydrations. Transient errors are retried; malformed or incomplete responses fail closed.
4. Merges the two hydrations without dropping screenshots, trailers, platform data, content ratings, size or images.
5. Converts ordinary game products to the storefront game feed and converts eligible `Durable` products to a separate DLC feed.
6. Updates only Microsoft-owned fields in the canonical DB. Local files are then merged by ownership domain.
7. Validates game IDs, plan counts, media/fact propagation, DLC IDs/eligibility, DB integrity and storefront counts.
8. Writes generated feeds and the DB only after the candidate has passed validation. SellAuth publishing runs only after the sync job succeeds.

A partial/empty/malformed Microsoft response cannot mark the catalogue unavailable, clear valid data or publish a candidate.

## Game Pass DLC rules

A product is eligible for the active DLC catalogue only when both conditions are true:

- Microsoft product hydration identifies it as `ProductType = Durable`.
- Its product ID appears in Microsoft's current plan-scoped Game Pass catalogue for at least one core plan: Essential, PC, Premium or Ultimate.

A Durable product outside those plan lists is not shown as Game Pass DLC. A local DLC index entry alone never establishes active subscription membership.

DLC records live in `data/catalogue.local.json` under `dlc`, separately from `games`. They are excluded from normal game totals and cards. Active DLC rows are published separately as `dlc` with `dlc_count`.

Parent-game links are never inferred from similar titles, aliases or shared cloud title IDs. Microsoft-provided parent/base-game relationships are extracted only when explicitly identified and verified against a hydrated `ProductType = Game`. If Microsoft provides no reliable relation, the parent fields remain empty. A separately reviewed local product-ID relationship may be retained, but a title-only guess is never accepted.

DLC removed from the current Game Pass list remains in the local database for history and editorial continuity, but its `availability.is_current` is set to false and it is not included in the active DLC feed.

## One-time legacy enrichment migration

`data/editorial/manual-game-enrichment.json` is no longer a runtime source. The former issue-triggered workflow has been disabled. The legacy file is retained as an audit source while `scripts/migrate_legacy_enrichment.py` performs a one-time migration:

- playtime fields are moved into `xbox-catalogue-playtime.json`;
- local-only fields are moved into `xbox-catalogue-local-metadata.json`;
- translations are copied into their language-specific files;
- explicitly listed DLC editorial metadata is copied into the local DLC index;
- Microsoft-owned descriptions, identity, release facts, artwork, genre, platform and Game Pass membership are not imported from the overlay.

The migration creates `manual-enrichment-migration-manifest.json` with the source SHA-256 and migration counts. Existing non-empty specialized values are retained. The source overlay is frozen: if it changes after the manifest has been created, the migration stops instead of silently reapplying a shared overlay.

## SellAuth publishing

The current active theme remains SellAuth theme ID `257033` in shop `197741`.

The publishing workflow:

- pulls the current remote theme before preparing updates;
- publishes the validated generated catalogue, upcoming feed and separate editorial JSON assets to the theme;
- rewrites catalogue feed references to sibling SellAuth theme assets;
- uses content hashes for cache-busting;
- applies a non-deleting CLI preflight guard;
- requires the CLI to confirm `Sync complete` and `Deleted: 0`.

The workflow never activates another theme and does not change the active theme ID. A failed pull, validation or zero-deletion check stops the publishing job. GitHub Actions concurrency does not cancel an in-progress sync/publish job; a newer request can wait as the pending run instead.

The theme storage ceiling is 20 MB. Existing SellAuth snapshots are not duplicated on every publish; Git commit history is the durable catalogue rollback source. The workflow retains `SELLAUTH_API_KEY` as a GitHub Actions secret; the shop and theme IDs are non-secret workflow configuration.

## Development and validation

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
python scripts/migrate_legacy_enrichment.py
python microsoft_sync.py --check
```

The normal workflow runs every six hours and can also be started manually. Pull requests run unit tests and a live read-only Microsoft sync/validation; they do not write production data or publish to SellAuth.
