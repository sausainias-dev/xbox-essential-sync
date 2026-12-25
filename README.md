# Subli.one — Persistent local Xbox catalogue

Microsoft is the authoritative source for Microsoft-owned product facts and media. The repository keeps a durable local database, merges the separate local editorial domains, validates the result and generates the JSON feeds used by the SellAuth storefront.

The browser reads published SellAuth theme assets only; it does not call Microsoft catalogue APIs or GitHub raw feeds. Runtime code is kept as a single catalogue core: Microsoft product facts and media are authoritative, local JSON domains enrich only their owned fields, and generated storefront feeds are immutable outputs of a validated sync.

## Source ownership

| Data | Authoritative source | Rule |
| --- | --- | --- |
| Product identity, product name and Microsoft Store URL | Microsoft API | Match and persist by Microsoft product ID |
| Game Pass membership, plan dates and new/leaving state | Microsoft API | Refresh from a complete, validated Microsoft snapshot |
| Configured-locale product description | Microsoft API | Local sources cannot overwrite it |
| Cover, tile, hero, titled hero, gallery images, screenshots and trailers | Microsoft API | No manual artwork or video fallback can override the API |
| Approximate install size and content-rating system/value/age | Microsoft API | Preserve the raw rating and its parsed fields |
| Playtime estimates and source provenance | `xbox-catalogue-playtime.json` | Separate local domain; product ID first |
| Game modes and game style | `xbox-catalogue-local-metadata.json` | Separate local domain; product ID first |
| Localized descriptions and translation provenance | `xbox-game-pass-ultimate-*-descriptions.json` | Separate per-language domain; Microsoft description wins for the configured sync locale |
| DLC membership | Microsoft API | Only Microsoft `Durable` products in an active Game Pass plan qualify |
| Optional DLC-to-base-game editorial hints | `xbox-catalogue-dlc-index.json` | May enrich a Microsoft-listed DLC; cannot create membership |
| Community data, local notes and SEO copy | Local database/domain data | Cannot replace Microsoft-owned facts or media |

The full ownership and identity contract is in [`data-source-ownership.md`](docs/data-source-ownership.md) and `data/editorial/xbox-catalogue-data-contract.json`.

**SellAuth storefront status (2026-12-25):** the 777-game sharded catalogue was published successfully to Shop `197741`, Theme `257033` in Actions run [#286](https://github.com/sausainias-dev/xbox-essential-sync/actions/runs/51845019368). The live theme uses one multi-facet filter panel (plan, year, platform, genre, game mode, playtime, install size and age rating), Microsoft-owned cover art, size/age facts, and a modal-only screenshot gallery and trailer player. The detail modal uses HLS with DASH fallback; raw stream links and card-level screenshot/video strips are not part of the target UI. Desktop and 390 × 844 mobile Playwright E2E passed in PR #24 before the live publish. Subsequent catalogue UI refactors are validated in a pull request and require a separate explicit publish-enabled workflow dispatch before they affect SellAuth.

## Durable database and generated feeds

- `data/catalogue.local.json` is the canonical durable merged record store. It keeps active and unavailable games, DLC and non-game product records.
- A game absent from one Microsoft snapshot is marked unavailable; it is not hard-deleted.
- Dedicated JSON files under `data/editorial/` remain the editing sources for their own domains. The database stores the merged values, but does not replace those domain files as the editing source.
- `xbox-essential.json`, Upcoming feeds and the Game Pass DLC feed are generated outputs. They are not database backups and are never used to bootstrap the local database.
- No duplicate full-catalogue snapshot is created on each sync or deployment. Git commit history is the rollback mechanism.
- `data/editorial/locales/` contains SellAuth interface translations; these are separate from game-description data.
- `theme-assets/subli-game-detail-cinematic.css` is the canonical source for the catalogue detail modal, gallery, responsive video player and focus states. The theme preparer copies it into SellAuth `assets/` and versions its URL from the content hash.
- The old `xbox-catalogue-fallback.json` duplicate was removed after its audit. The audit report remains at `docs/xbox-catalogue-fallback-audit.md`; the original file is recoverable from Git history, not copied into runtime or SellAuth assets.
- The previous `manual-game-enrichment.json` overlay has been migrated into the separate playtime, metadata and language-specific sources and is no longer part of the sync pipeline.

## Synchronization and validation

The server-side sync follows this order:

1. Fetch the Microsoft plan and product data.
2. Validate the source snapshot and its membership counts before mutating local data.
3. Map Microsoft product facts and media by stable product ID.
4. Merge local domain sources by explicit product ID. A title/year match is accepted only when unique; ambiguous records are preserved but skipped.
5. Update the durable local database and mark records missing from the current snapshot unavailable.
6. Generate the storefront and Upcoming feeds, keeping the Game Pass DLC collection separate.
7. Validate Microsoft-to-catalogue-to-database field flow, product counts, DLC eligibility and the final storefront feed.
8. Write generated outputs only after the candidate has passed validation.

An empty, malformed or partial Microsoft catalogue fails closed. It cannot replace the last valid local catalogue or trigger mass removals.

## GitHub Actions and SellAuth publishing

The scheduled workflow runs the local Microsoft sync every six hours and commits validated database/feed changes to `main`. Pull requests run tests and validation without committing production data or publishing a theme. A push to `main` does **not** start a SellAuth publish.

A live theme publish is an explicit operation:
- Start **Subli.one local Xbox catalogue sync and SellAuth publish** manually from GitHub Actions on `main`.
- Set the `publish_sellauth` input to `true`. Its default is `false`.
- The workflow pulls the current remote theme before preparing the local assets.
- The Theme CLI is guarded by an exact allowlist: any unrecognised remote-only path aborts before mutation.
- The workflow checks that the completed push reports exactly the number of explicitly audited legacy files prepared for removal. A non-zero deletion count is expected only for those named assets.

Without a publish-enabled manual run, the workflow may update the Git-owned local database and generated feeds, but it does not publish to the live SellAuth theme.

In GitHub → Settings → Secrets and variables → Actions, only the following secret is required:

- `SELLAUTH_API_KEY` — an API key with access to the storefront theme. Do not place it in source files or chat.

The configured non-secret identifiers are SellAuth shop ID `197741` and active theme ID `257033`. The official CLI commands are documented in [sellauth-theme-cli](https://github.com/sellauth-com/sellauth-theme-cli).

## Development and validation

Install dependencies and run:

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
python microsoft_sync.py --check
```

The check mode fetches and validates the Microsoft snapshot and local candidate without writing production JSON files.
