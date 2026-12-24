# Xbox Game Pass production catalogue for Subli.one

The production catalogue is sourced exclusively from Microsoft's public Xbox Game Pass catalogue API.

## Production data flow

1. `microsoft_catalog.py` reads Microsoft's public SIGL lists and hydrates product metadata.
2. `microsoft_compat.py` converts Microsoft product IDs, plan membership, platform availability, New Releases, Leaving Soon and Coming Soon into the stable Subli.one JSON contract.
3. `microsoft_sync.py` validates the complete result before writing the production files.
4. GitHub Actions publishes the validated files on the default `main` branch.

The production runtime files are:

- `xbox-essential.json` — the single authoritative catalogue for all six services.
- `upcoming-game-pass-games.json` and `upcoming-game-pass-games.html` — Microsoft's official Coming Soon list for Game Pass Ultimate.
- `xbox-essential-added-dates.json` — a compact index derived only from Microsoft's `PassMetadataByPassProductId`.

The old GameScriptions scraper and its scheduled workflows are retired. There is no fallback to the old provider. If Microsoft's feed is incomplete, inconsistent or unavailable during a sync, validation fails and the last successfully published Microsoft-backed catalogue remains in place.

## Metadata continuity

On the first Microsoft publication, the previous published JSON is read only as a one-time metadata cache for fields Microsoft does not expose consistently (for example, editorial descriptions, playtime estimates and community aggregates). Microsoft remains authoritative for all live game identities, product links, plan membership, plan counts, platforms, new/leaving flags and arrival dates.

The previous catalogue is never fetched from an external provider. After the first successful cutover, subsequent runs use the last published Microsoft-backed JSON as the metadata cache.

Old provider URLs are never emitted in the production game records. All game links are canonical Microsoft Store URLs.

## Validation and fail-safe behavior

Before writing production data, the publisher checks:

- non-empty Microsoft source and hydrated product IDs;
- exact plan counts against the Microsoft API response;
- valid and internally consistent plan/new/leaving membership;
- unique product IDs, canonical titles and Microsoft Store URLs;
- valid field types and Microsoft-only source links;
- minimum description, cover, screenshot and genre coverage;
- count consistency for the official upcoming list.

Files are written atomically only after all checks pass. A failed run cannot overwrite the last good catalogue.

## Development

Run the offline unit tests:

```bash
python -m unittest discover -s tests -v
```

Fetch and validate the current Microsoft catalogue without changing files:

```bash
python microsoft_sync.py --check
```

Publish the validated catalogue locally:

```bash
python microsoft_sync.py
```

The GitHub Actions workflow runs the check on pull requests and publishes on the default branch, on a six-hour schedule, or through manual dispatch.
