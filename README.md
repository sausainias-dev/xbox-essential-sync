# Subli.one — Persistent local Xbox catalogue

Microsoft is the authoritative source for Microsoft-owned product facts and media. The repository keeps a durable local database, merges the separate local editorial domains, validates the result and generates the JSON feeds used by the SellAuth storefront.

The browser reads published SellAuth theme assets only; it does not call Microsoft catalogue APIs or GitHub raw feeds.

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

**SellAuth UI integration status:** this PR includes one multi-facet filter panel (Game Pass plan, year, platform, genre, game mode, playtime, install size and age rating), Microsoft screenshot thumbnails and video previews on game cards, plus install size and content-rating/age facts on cards. The game modal retains the full Microsoft screenshot gallery/lightbox and trailer playback, together with the detailed metadata and DLC/base-game links. CI applies the patch to a freshly pulled disposable copy of theme `257033`, then runs desktop and 390 × 844 mobile browser E2E. CI #238 passed, including card media/facts, eight facet groups, mobile touch and modal/gallery/video checks. The live theme is still unchanged; publication is a separate, explicit post-merge action.

## Durable database and generated feeds

- `data/catalogue.local.json` is the canonical durable merged record store. It keeps active and unavailable games, DLC and non-game product records.
- A game absent from one Microsoft snapshot is marked unavailable; it is not hard-deleted.
- Dedicated JSON files under `data/editorial/` remain the editing sources for their own domains. The database stores the merged values, but does not replace those domain files as the editing source.
- `xbox-essential.json`, Upcoming feeds and the Game Pass DLC feed are generated outputs. They are not database backups and are never used to bootstrap the local database.
- No duplicate full-catalogue snapshot is created on each sync or deployment. Git commit history is the rollback mechanism.
- `data/editorial/locales/` contains SellAuth interface translations; these are separate from game-description data.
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
- The Theme CLI is guarded against deleting remote files that were not present in the pulled theme.
- The workflow requires a completed push and a confirmed **zero deletions** result.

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
