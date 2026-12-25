# Subli.one — Persistent local Xbox catalogue

The Microsoft feed is an upstream source for official Game Pass membership and Microsoft-owned product facts/media. It is consumed only by the server-side synchronization job; it is not the website's database.

The durable source of truth is the Git-tracked local catalogue and its editorial assets in this repository. SellAuth receives a validated, versioned copy of those local files. Visitors' browsers read only the files published in the SellAuth theme; they do not call Microsoft catalogue APIs or GitHub raw feeds.

## Data ownership

| Data | Owner | Automatic sync behavior |
| --- | --- | --- |
| Stable local game identity and Microsoft product IDs | Local catalogue | Match by product ID first; title/year only as an unambiguous migration fallback |
| Game Pass plans, new/leaving state and official membership dates | Microsoft API | Refresh from a complete, validated Microsoft snapshot |
| Product title, description, release date/year, developer, publisher, genres and platforms | Microsoft API | Fresh Microsoft values replace older values; missing values clear stale Microsoft-owned fields |
| Cover/poster/tile, hero/titled hero, screenshots and trailer URLs | Microsoft API | Fresh Microsoft media replaces the previous Microsoft media set |
| Approximate size and original content-rating payload/system/value | Microsoft API | Store the byte count and preserve the original rating structure and labels |
| Localized descriptions and interface translations | Separate local language files | Never overwritten by Microsoft |
| Playtime estimates (main story, main + extras, completionist, early access) | Local editorial data | Never overwritten |
| Active Game Pass DLC membership and Microsoft product type | Microsoft API + local DB | Only `ProductType=Durable` products present in a current Essential, PC, Premium or Ultimate list enter `xbox-essential-dlc.json`; removed products stay in the DB but leave the active feed |
| Editorial DLC notes and known base-game links | Local DLC registry | Retained for history and display metadata; never used by itself to qualify an item for active Game Pass DLC |
| Base-game product relationship | Explicit Microsoft product relationship data | Link only when Microsoft provides an unambiguous product ID; otherwise leave the relationship unresolved |
| Community ratings, status totals, game modes/style, locally curated trailer URL, notes and SEO copy | Local editorial data | Never overwritten |

Unknown fields are preserved by default. To introduce a new locally owned field, add it to the relevant local record or editorial file; do not add it to the Microsoft-owned field set.

## Persistent local database

- `data/catalogue.local.json` is the canonical record store.
- `data/catalogue.local.json` keeps active games and games no longer present in the current Game Pass snapshot.
- Removed games receive `availability.status = "not_currently_in_game_pass"`; their local data, translations, DLC links and playtime are retained.
- `data/editorial/` contains the existing separate local research files and localized description files: metadata, playtime, fallback, historical added dates, EA Play verification and language-specific game descriptions.
- `data/editorial/locales/` contains SellAuth interface locale JSON files (currently LT, EN and DE). These are imported once and then Git-owned, just like the editorial data.
- The recovered Game Pass description sets are retained for LT, EN, DE, FR and ES. PL, IT, NL and PT placeholder files are preserved as placeholders and are not represented as completed translations.
- `data/editorial/xbox-catalogue-dlc-index.json` remains a separate, manually owned editorial/history registry. It preserves previously reviewed DLC names, playtime and any researched parent-game details, but it does not decide which products are currently in Game Pass.
- Active DLC is generated separately as `xbox-essential-dlc.json`: only Microsoft `ProductType=Durable` products that are members of a current Essential, PC, Premium or Ultimate catalogue are included. Their exact Product IDs and plan membership are reconciled against the Microsoft list response. Removed DLC remains in `data/catalogue.local.json` with an inactive status and is no longer in the active feed.
- `data/catalogue.local.json` retains Microsoft non-game product types in a separate audit collection; partial API samples are marked as partial and never assumed to be a complete DLC feed.
- Git history retains previous versions. SellAuth also receives immutable, versioned catalogue snapshot files alongside the current stable aliases, with content-hash cache versions for changed assets.

The first successful SellAuth-enabled run bootstraps the editorial files from the currently installed theme. It imports each file only when the repository copy does not already exist. Once imported, the Git repository is authoritative; the workflow never overwrites repository editorial files from the theme.

## Microsoft synchronization behavior

1. Fetch all plan and product facts server-side.
2. Validate the snapshot and plan counts before changing local data.
3. Match each product by its stable product ID.
4. Update Microsoft-owned membership, product metadata and media only.
5. Preserve every local-only field and every previously known record.
6. Mark absent records unavailable; never hard-delete them.
7. Save a complete local database and the backward-compatible site JSON.
8. Validate the local database, editorial assets and generated feeds.
9. Publish the checked local data into SellAuth only after the current theme has been pulled successfully.

An empty, malformed or partial catalogue fails closed. It cannot replace the last valid local catalogue or trigger mass removals.

## SellAuth publishing

The official SellAuth Theme CLI pulls the current remote theme before each update. This is deliberate: the CLI compares the local and remote theme trees and can delete remote files that are absent locally. Publishing from a fresh pull prevents unrelated theme files from being removed.

The publishing step:
- uploads the validated local catalogue and upcoming feed to the stable SellAuth theme asset URLs;
- copies the Git-owned editorial JSON assets and interface locales to the theme, minifying JSON copies without changing their decoded data;
- does not create another full catalogue snapshot on every publish. Earlier SellAuth snapshot files remain untouched, and every prior catalogue version is recoverable from GitHub commit history;
- changes `xbox-catalogue-core.js`, `custom.js`, both Upcoming scripts and Nunjucks `data-feed-url` / `data-live-url` attributes to read sibling SellAuth theme assets;
- removes the obsolete GitHub Pages preconnect;
- patches the installed Theme CLI with a preflight guard: if any remote file is missing from the freshly pulled local theme, the CLI aborts **before any upload or deletion**;
- verifies that Theme CLI reports a completed push with **zero deletions**.

SellAuth's theme storage limit is 20 MB. The no-new-snapshot policy avoids adding another 2.5 MB duplicate per sync; Git history is the durable rollback store. The no-delete guard is fail-closed. If SellAuth changes the CLI implementation and the known sync block cannot be safely patched, the workflow stops rather than publishing with deletion behavior.
It does not apply or activate a different theme.

### GitHub Actions secret

In GitHub → Settings → Secrets and variables → Actions, add only:

- `SELLAUTH_API_KEY` — a SellAuth API key with access to the Subli.one storefront theme. Keep it secret; never add it to source files or chat.

The confirmed non-secret identifiers are already configured in the workflow:
- SellAuth shop ID: `197741`.
- Active SellAuth theme ID: `257033`.

Without `SELLAUTH_API_KEY`, the Microsoft-to-local-database sync still runs and commits the local catalogue, but publishing to SellAuth is skipped. Once the API key is present, the workflow pulls the current theme, imports any missing editorial assets, syncs the local database and publishes the local copy.

The official CLI documents the Theme ID in Storefront → Themes → Edit theme, and its pull/push commands in [sellauth-theme-cli](https://github.com/sellauth-com/sellauth-theme-cli).

### One-time original editorial data recovery

The live theme currently contains a reduced local metadata file (766 rows), while the previously supplied original theme backup contains the full 1,392-row local metadata set and 468 playtime records. The importer refuses to treat the reduced live copy as complete.

Before the first SellAuth import can pass, upload the provided original recovery bundle to this exact repository path:

`data/editorial/subli-original-editorial-recovery.zip`

The bundle contains the original local metadata, playtime, fallback catalogue, added-date index, LT catalogue, all language description JSON files, the three existing locale-specific description JS files, Upcoming translations, and the original LT/EN/DE interface locale JSON files. Every included file has a SHA-256 checksum in `manifest.json`.

The importer verifies the ZIP manifest, hashes, sizes, JSON validity and allowed file paths. It imports the archive before considering the smaller live-theme copy. Existing Git-owned editorial files are never overwritten. The archive is retained in Git as the recovery source; it is not copied into the live SellAuth theme.

On mobile GitHub: open the repository → `data/editorial/` → **Add file** → **Upload files** → select the ZIP and commit it to `main`. That commit starts the workflow again. If the archive is missing or fails a check, publishing stops without changing the live theme.

## Manual enrichment editor (no JSON editing)

Use the mobile-friendly [Add or edit game data form](https://github.com/sausainias-dev/xbox-essential-sync/issues/new?template=game-enrichment.yml). Enter the Xbox Store Product ID and only the fields you want to add or change.

The form supports:
- Main story, main + extras and completionist hours, estimate method, source URL, confidence and verification date.
- Localized descriptions in LT, EN, DE, FR and ES.
- DLC/expansion names, URL, year, standalone status and base-game requirement.
- Game modes, style tags, trailer/gameplay URLs, SEO title/meta description and editorial notes.

Submitting the form as the repository owner validates the data, merges it into `data/editorial/manual-game-enrichment.json`, commits it to Git and starts the normal Microsoft/local-catalogue sync plus SellAuth publish workflow. The form workflow only processes issues created by the repository owner account `sausainias-dev`; other issue authors cannot change the local catalogue.

### Assistant-assisted enrichment

The assistant can update the exact same `manual-game-enrichment.json` file directly through the connected GitHub repository. Give the assistant a game name and its playtime/DLC/description research, or provide the Xbox Store Product ID for an unambiguous match. The assistant resolves the ID against the local catalogue, updates only manual fields, and leaves Microsoft-owned identity, plan membership and dates untouched. The normal sync then merges and publishes those changes.

The manual overlay is authoritative for editor-owned fields. Blank form fields preserve existing content; they never erase previous values. The sync also mirrors manual playtime into `xbox-catalogue-playtime.json`, translations into the five existing language description assets, DLC into the separate local DLC index, and includes the same values in the published catalogue data. Git history retains each revision.

## Development and validation

Install dependencies and run:

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
python microsoft_sync.py --check
```

The normal workflow runs every six hours and can also be started manually. Pull requests run validation without writing production data or publishing a SellAuth theme.
