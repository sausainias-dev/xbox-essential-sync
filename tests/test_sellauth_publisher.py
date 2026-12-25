import contextlib
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]


def load_script(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


PREPARE = load_script("prepare_sellauth_theme_test", "prepare_sellauth_theme.py")
PATCH_CLI = load_script("patch_sellauth_cli_test", "patch_sellauth_cli.py")
PATCH_UI = load_script("patch_catalogue_ui_test", "patch_catalogue_ui.py")


class SellAuthPublisherTests(unittest.TestCase):
    def make_core(self):
        return """const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';
  const addedDatesPromise = requestJson(
    'https://sausainias-dev.github.io/xbox-essential-sync/xbox-essential-added-dates.json?v=old',
    { cache: 'no-cache' },
    9000
  ).catch(() => {
    if (!catalogueAssetBase) return { games: {} };
    return requestJson(
      catalogueAssetBase + 'xbox-catalogue-added-dates.json?v=old',
      { cache: 'no-cache' },
      9000
    ).catch(() => ({ games: {} }));
  });

  function mergeVerifiedAddedDates(gameList, datePayload) {
    return gameList;
  }
"""

    def make_upcoming(self):
        return """  const endpoint = root.dataset.feedUrl ||
    'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/upcoming-game-pass-games.json?v=old';
  const grid = root.querySelector('[data-upcoming-grid]');
"""

    def test_sellauth_cli_guard_fails_before_deletion_and_uploads_binary_safely(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sync-theme.js"
            path.write_text(
                PATCH_CLI.OLD + "\n" + PATCH_CLI.UPLOAD_OLD + "\n" + PATCH_CLI.DELETE_OLD,
                encoding="utf-8",
            )
            PATCH_CLI.patch_cli(path)
            patched = path.read_text(encoding="utf-8")
            self.assertIn("not on the audited delete allowlist", patched)
            self.assertIn("allowedDeletes", patched)
            self.assertIn("deletes.push(file)", patched)
            self.assertIn("uploadPriority", patched)
            self.assertIn("assets/xbox-essential.json", patched)
            self.assertIn("xbox-catalogue-shard-", patched)
            self.assertIn("runtimeUploads", patched)
            self.assertIn("dataUploads", patched)
            self.assertIn("api.deleteFile(themeId, folderName, fileName)", patched)
            self.assertIn("isBinaryAsset", patched)
            self.assertIn("api.uploadFile(themeId, folderName, fullPath)", patched)
            self.assertIn("api.updateFile(themeId, folderName, fileName, content)", patched)
            self.assertIn("fs.readFile(fullPath, 'utf-8')", patched)

            PATCH_CLI.patch_cli(path)
            self.assertEqual(path.read_text(encoding="utf-8"), patched)

    def test_sellauth_cli_guard_refuses_unknown_cli_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sync-theme.js"
            path.write_text("export function syncTheme() { return true; }", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "changed"):
                PATCH_CLI.patch_cli(path)

    def test_catalogue_ui_patch_contains_plan_filter_parent_link_and_gallery_fallback(self):
        source = Path(PATCH_UI.__file__).read_text(encoding="utf-8")
        self.assertIn("FACET_GROUPS = ['plans','years'", source)
        self.assertIn("plans:'xf-plan'", source)
        self.assertIn("'xf-plan', 'xf-year'", source)
        self.assertIn("params.append(({plans:'xf-plan'", source)
        self.assertIn("values = (Array.isArray(game.plans) ? game.plans : []).map(facetToken)", source)
        self.assertIn("function baseGameMarkup(game)", source)
        self.assertIn("function relatedGameMarkup(game)", source)
        self.assertIn("function relatedDlcMarkup(game)", source)
        self.assertIn("baseGameMarkup(game) +", source)
        self.assertIn("relatedGameMarkup(game) +", source)
        self.assertIn("relatedDlcMarkup(game) +", source)
        self.assertIn("return /^https:", source)
        self.assertIn("tile.remove();", source)
        self.assertIn("gallery.remove();", source)
        self.assertIn("function cardFactsMarkup(game)", source)
        self.assertIn("data-xbox-card-fact-size", source)
        self.assertIn("data-xbox-card-fact-rating", source)
        self.assertIn("SUBLI_CARD_FACTS_V1", source)
        self.assertNotIn("cardMediaPreviewMarkup", source)
        self.assertIn("clean_catalogue_styles(css)", Path(PATCH_UI.__file__).read_text(encoding="utf-8"))
        from catalogue_runtime_cleanup import clean_catalogue_runtime, clean_catalogue_styles
        cleanup_source = Path(ROOT / "scripts" / "catalogue_runtime_cleanup.py").read_text(encoding="utf-8")
        self.assertIn("SUBLI_CATALOGUE_RUNTIME_CLEANUP_V1", cleanup_source)
        self.assertIn("SUBLI_CINEMATIC_MEDIA_PLAYER_V3", cleanup_source)
        self.assertIn("loadMicrosoftDashLibrary", cleanup_source)
        self.assertIn("destroyMicrosoftVideoPlayers", cleanup_source)
        self.assertNotIn("cardMediaPreviewMarkup", source)
        cleaned_css = clean_catalogue_styles("/* SUBLI_CARD_MICROSOFT_MEDIA_FACTS_V1 */\n.sa-xbox-card-media-thumb{display:grid}\n.sa-xbox-card-fact{display:flex}\n")
        self.assertNotIn("sa-xbox-card-media-thumb", cleaned_css)
        self.assertIn("sa-xbox-card-fact", cleaned_css)

    def test_catalogue_cleanup_removes_dead_helpers_preloads_and_card_media_only(self):
        from catalogue_runtime_cleanup import clean_catalogue_runtime
        source = r"""/* Subli.one Xbox & partner game catalog
  function catalogueFallbackTimestamp(game) {
    return game.updated_at;
  }

  function getPlanSourceOrder() { return []; }
  function uniqueGameScreenshots(values) {
    return values;
  }

  function gameMediaMarkup(game) {
    const videos = [];
    const url = game.trailer;
      } else if (/\.m3u8(?:$|[?#])/i.test(url)) {
        videos.push('<p class="sa-xbox-media-link"><a href="' + esc(url) + '">Open trailer stream</a></p>');
      } else if (/\.(mp4|webm|ogg)/i.test(url)) {
        videos.push('<video src="' + esc(url) + '"></video>');
      } else {
        videos.push('<p class="sa-xbox-media-link"><a href="' + esc(url) + '">Open DASH stream</a></p>');
      }
    return videos.join('');
  }

  function cardMediaPreviewMarkup(game) { return '<div data-xbox-card-photo></div>'; }
  function cardFactsMarkup(game) { return '<span data-xbox-card-fact-size></span>'; }

    // The map script is loaded by master.njk before this core script. Prefer it
    // to fetch(): script delivery works even on theme/CDN hosts that do not send
    // the CORS headers required for a cross-origin JSON fetch.
    const preloaded = window.subliGameDescriptionMaps && window.subliGameDescriptionMaps[lang];
    if (hasDescriptions(preloaded)) {
      root.dataset.localizedDescriptionMapSource = 'preloaded-script';
      return Promise.resolve(preloaded);
    }

      const preloadedLocalizedMap = window.subliGameDescriptionMaps && window.subliGameDescriptionMaps[copy.lang];
      if (['de', 'fr', 'es'].includes(copy.lang) &&
          preloadedLocalizedMap && typeof preloadedLocalizedMap === 'object') {
        return Promise.resolve(normalizeDescriptionPayload(preloadedLocalizedMap));
      }
  const MICROSOFT_HLS_JS = 'old player';
  function openGame(game, trigger = null) {}
  function closeGame() {
    modal.hidden = true;
  }
  let activeGalleryIndex = 0;
  root.addEventListener('error', event => {
    const tile = image.closest('.sa-xbox-card-media-thumb');
    tile.remove();
    const gallery = image.closest('.sa-xbox-media-gallery');
    gallery.remove();
  }, true);
  root.addEventListener('click', event => {
    const open = event.target.closest('[data-xbox-gallery-open]');
    if (open) openGallery(Number(open.dataset.xboxGalleryOpen));
  });
"""
        cleaned = clean_catalogue_runtime(source)
        self.assertEqual(cleaned, clean_catalogue_runtime(cleaned))
        for retired in (
            "catalogueFallbackTimestamp", "uniqueGameScreenshots",
            "cardMediaPreviewMarkup", "data-xbox-card-photo", "data-xbox-card-video",
            "sa-xbox-card-media-thumb", "Open trailer stream", "Open DASH stream",
            "window.subliGameDescriptionMaps",
        ):
            self.assertNotIn(retired, cleaned)
        self.assertIn("SUBLI_CATALOGUE_RUNTIME_CLEANUP_V1", cleaned)
        self.assertIn("SUBLI_CINEMATIC_MEDIA_PLAYER_V3", cleaned)
        self.assertIn("destroyMicrosoftVideoPlayers(modal);", cleaned)
        self.assertIn("data-xbox-hls-src", cleaned)
        self.assertIn("data-xbox-dash-src", cleaned)
        self.assertIn("data-xbox-cover-fallback", cleaned)
        self.assertIn("sa-xbox-game-cover--fallback", cleaned)

    def test_catalogue_styles_add_accessible_cover_fallback_without_reviving_card_media(self):
        css = """
.sa-xbox-essential-page .sa-xbox-card-media-strip{display:flex}
.sa-xbox-essential-page .sa-xbox-card-media-thumb{width:80px}
.sa-xbox-essential-page .sa-xbox-game-cover img{object-fit:contain}
"""
        cleaned = PATCH_UI.clean_catalogue_styles(css)
        self.assertIn("SUBLI_CATALOGUE_COVER_FALLBACK_V1", cleaned)
        self.assertIn(".sa-xbox-cover-fallback-mark", cleaned)
        self.assertIn(".sa-xbox-cover-fallback-title", cleaned)
        self.assertNotIn(".sa-xbox-card-media-strip", cleaned)
        self.assertNotIn(".sa-xbox-card-media-thumb", cleaned)

    def test_facet_index_is_cached_by_source_collection(self):
        from catalogue_runtime_cleanup import optimize_facet_index
        source = """  const facetSource = () => filter === 'dlc' ? gamepassDlc : uniquePlanGames;
  function renderFacetPanel() {
    if (!mobileFilterControls) return;
    const maps = Object.fromEntries(FACET_GROUPS.map(key => [key, new Map()]));
    const add = (group, value, label) => {
      const token = facetToken(value);
      if (!token) return;
      const item = maps[group].get(token) || {label:String(label || value),count:0};
      item.count += 1;
      maps[group].set(token,item);
    };
    facetSource().forEach(game => {
      const planLabels = {essential:'Essential'};
      (Array.isArray(game.plans) ? game.plans : []).forEach(value => add('plans',value,planLabels[value] || value));
      const year = catalogueReleaseYear(game) || releaseYear(game) || game.year;
      if (year) add('years',year,String(year));
      platformsOf(game).forEach(value => add('platforms',value,value));
      genresOf(game).forEach(value => add('genres',value,displayGenre(value)));
      modesOf(game).forEach(value => add('modes',value,localizeCatalogTag(value,'mode') || value));
      const play = facetPlaytime(game);
      const playLabels = {under3:'< 3 h'};
      add('playtime',play,playLabels[play] || play);
      const size = facetSize(game);
      const sizeLabels = {under10:'< 10 GB'};
      add('sizes',size,sizeLabels[size] || size);
      add('ratings',facetRating(game),facetRatingLabel(game));
    });
    FACET_GROUPS.forEach(group => { facetOptions[group] = maps[group]; });
    let panel = mobileFilterControls.querySelector('[data-xbox-facet-panel]');
  }
"""
        optimized = optimize_facet_index(source)
        self.assertIn("function buildFacetIndex()", optimized)
        self.assertIn("facetIndexCache.get(cacheKey)", optimized)
        self.assertIn("facetIndexSources.get(cacheKey) === games", optimized)
        self.assertIn("const maps = buildFacetIndex();", optimized)
        self.assertNotIn("facetSource().forEach(game =>", optimized)
        self.assertIn("facetIndexCache.set(cacheKey,maps)", optimized)

    def test_catalogue_runtime_cleanup_is_idempotent_and_removes_retired_paths(self):
        from catalogue_runtime_cleanup import clean_catalogue_runtime
        source = (ROOT / "themes" / "257033" / "assets" / "xbox-catalogue-core.js")
        if not source.is_file():
            # The function source is independently exercised below without a remote theme fixture.
            patcher = Path(PATCH_UI.__file__).read_text(encoding="utf-8")
            self.assertIn("clean_catalogue_runtime(strip_legacy_cover_sources(source))", patcher)
            self.assertIn("clean_catalogue_runtime(strip_legacy_cover_sources(s))", patcher)
            return
        cleaned = clean_catalogue_runtime(source.read_text(encoding="utf-8"))
        self.assertEqual(cleaned, clean_catalogue_runtime(cleaned))
        for retired in (
            "cardMediaPreviewMarkup", "data-xbox-card-photo", "data-xbox-card-video",
            "sa-xbox-card-media-thumb", "Open trailer stream", "Open DASH stream",
            "window.subliGameDescriptionMaps", "catalogueFallbackTimestamp",
            "uniqueGameScreenshots",
        ):
            self.assertNotIn(retired, cleaned)
        self.assertIn("SUBLI_CINEMATIC_MEDIA_PLAYER_V3", cleaned)
        self.assertIn("data-xbox-hls-src", cleaned)
        self.assertIn("data-xbox-dash-src", cleaned)
        self.assertIn("destroyMicrosoftVideoPlayers(modal);", cleaned)

    def test_catalogue_interface_copy_covers_all_localized_catalogue_languages(self):
        source = Path(PATCH_UI.__file__).read_text(encoding="utf-8")
        self.assertIn("['de','fr','es','it','nl','pl','pt'].includes(catalogPageLocale)", source)
        self.assertIn("facetCopy.galleryOpen + ' ' + (index + 1)", source)
        for token in (
            "it:{plans:'Piano Game Pass'",
            "nl:{plans:'Game Pass-abonnement'",
            "pl:{plans:'Plan Game Pass'",
            "pt:{plans:'Plano Game Pass'",
            "it:{size:'Dimensione',age:'Età'}",
            "nl:{size:'Grootte',age:'Leeftijd'}",
            "pl:{size:'Rozmiar',age:'Wiek'}",
            "pt:{size:'Tamanho',age:'Idade'}",
            "galleryOpen:'Apri immagine della galleria'",
            "galleryOpen:'Galerijafbeelding openen'",
            "galleryOpen:'Otwórz obraz z galerii'",
            "galleryOpen:'Abrir imagem da galeria'",
        ):
            self.assertIn(token, source)

    def test_legacy_fallback_is_not_published_as_a_theme_asset(self):
        assets = PREPARE.EDITORIAL_ASSETS
        self.assertNotIn("xbox-catalogue-fallback.json", assets)
        audit = (ROOT / "docs" / "xbox-catalogue-fallback-audit.md").read_text(encoding="utf-8")
        self.assertIn("failas pašalintas", audit)
        self.assertFalse((ROOT / "data" / "editorial" / "xbox-catalogue-fallback.json").exists())

    def test_retired_regional_catalogue_snapshot_is_not_published_or_kept(self):
        self.assertNotIn("xbox-game-pass-ultimate-lt-catalog.json", PREPARE.EDITORIAL_ASSETS)
        self.assertFalse((ROOT / "data" / "editorial" / "xbox-game-pass-ultimate-lt-catalog.json").exists())

    def test_legacy_regional_cover_sources_are_removed_from_runtime(self):
        legacy = """    const regionalCoverIndexPromise = copy.lang === 'lt' && catalogueAssetBase
      ? requestJson(catalogueAssetBase + 'xbox-game-pass-ultimate-lt-catalog.json?v=old')
      : Promise.resolve([]);
        return Promise.all([
          Promise.resolve(data), regionalCoverIndexPromise,
          regionalDescriptionsPromise, regionalPlaytimeIndexPromise
        ]);
      .then(([data, coverIndex, regionalDescriptions, regionalPlaytime]) => {
        const coverByName = new Map();
        if (Array.isArray(coverIndex) && coverIndex.length) {
          coverIndex.forEach(source => {
            if (!source || !source.name) return;
            const cover = String(source.cover_url || source.regional_cover_url || '').trim();
            if (/^https:\/\//i.test(cover)) coverByName.set(regionalFold(source.name), cover);
          });
        }
        allGames.forEach(game => {
          if (!game || !game.name) return;
          const key = regionalFold(game.name);
          const curatedCover = coverByName.get(key) || regionalCleanCoverByName.get(key) || '';
          if (curatedCover) game.regional_cover_url = curatedCover;
          else delete game.regional_cover_url;
        });
        allGames.forEach(game => {
          const platformLabels = regionalPlatformLabelsForGame(game);
        });
        if (isLithuanianUltimatePage) {
          // This artwork already exists in the linked Subli weekend guide.
          const editorialCoverFallbacks = new Map([
            ['mouthwashing', 'https://cdn.akamai.steamstatic.com/steam/apps/2475490/library_600x900.jpg']
          ]);
          allGames.forEach(game => {
            if (!game || !game.name) return;
            const cover = gameCoverUrl(game);
            const fallbackCover = editorialCoverFallbacks.get(regionalFold(game.name));
            if (!cover && fallbackCover) { game.cover_url = fallbackCover; game.regional_cover_url = fallbackCover; }
          });
          // The source feed controls which games belong to Ultimate.
        }
          const basicCard = game => {
            const name = regionalEscape(game.name);
            const key = regionalFold(game.name);
            const cover = String(game.regional_cover_url || game.cover_url || regionalCleanCoverByName.get(key) || '').trim();
          };
          const covered = ultimate.filter(game => {
            const cover = String(game.regional_cover_url || game.cover_url || regionalCleanCoverByName.get(regionalFold(game.name)) || '');
            return /^https:\/\//i.test(cover);
          }).sort(byYear);
        }""";

        initial = "/* existing SellAuth styles */"
        patched = PATCH_UI.patch_styles(initial)
        self.assertIn("SUBLI_MOBILE_MODAL_DETAILS_V1", patched)
        self.assertIn("SUBLI_CARD_FACTS_V1", patched)
        self.assertIn(".sa-xbox-essential-controls .sa-xbox-platform-control", patched)
        self.assertIn(".sa-xbox-essential-controls .sa-xbox-duration-control", patched)
        self.assertNotIn("label:has([data-xbox-platform-filter])", patched)
        self.assertIn("SUBLI_FULL_COVER_ART_V1", patched)
        self.assertIn("object-fit:contain!important", patched)
        self.assertIn("object-position:center center!important", patched)
        self.assertIn("transform:none!important", patched)
        self.assertIn(".gpul-page .sa-regional-game-card .sa-regional-game-cover img", patched)
        self.assertIn(".sa-xbox-details-heading>strong", patched)
        self.assertIn(".sa-xbox-clock-track{fill:none!important", patched)
        self.assertIn(".sa-xbox-clock-hands{fill:none!important", patched)
        self.assertEqual(PATCH_UI.patch_styles(patched), patched)

    def test_patch_core_removes_external_catalogue_and_date_urls(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "xbox-catalogue-core.js"
            path.write_text(self.make_core(), encoding="utf-8")
            PREPARE.patch_core(path)
            result = path.read_text(encoding="utf-8")
            self.assertNotIn("raw.githubusercontent.com", result)
            self.assertNotIn("sausainias-dev.github.io", result)
            self.assertIn("new URL('xbox-essential.json'", result)
            self.assertIn("new URL('xbox-catalogue-added-dates.json'", result)

    def test_custom_js_uses_local_sell_auth_asset(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "custom.js"
            path.write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';",
                encoding="utf-8",
            )
            PREPARE.patch_custom_js(path)
            result = path.read_text(encoding="utf-8")
            self.assertNotIn("raw.githubusercontent.com", result)
            self.assertIn("new URL('xbox-essential.json', window.subliAssetBase", result)




    def test_localized_description_migration_removes_js_preloads_only_after_json_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            theme = Path(temp)
            assets = theme / "assets"
            layouts = theme / "layouts"
            assets.mkdir()
            layouts.mkdir()
            (assets / "xbox-catalogue-local-data-manifest.json").write_text(
                json.dumps({
                    "retired_sources_removed": [
                        "xbox-game-pass-ultimate-de-descriptions.js",
                        "xbox-game-pass-ultimate-fr-descriptions.js",
                        "xbox-game-pass-ultimate-es-descriptions.js",
                    ]
                }),
                encoding="utf-8",
            )
            template = """  const localizedMapUrls = {
    'xbox-game-pass-ultimate-spiele': "{{ 'xbox-game-pass-ultimate-de-descriptions.js' | assetUrl }}",
    'jeux-xbox-game-pass-ultimate': "{{ 'xbox-game-pass-ultimate-fr-descriptions.js' | assetUrl }}",
    'juegos-xbox-game-pass-ultimate': "{{ 'xbox-game-pass-ultimate-es-descriptions.js' | assetUrl }}"
  };
  const coreUrl = "{{ 'xbox-catalogue-core.js' | assetUrl }}";
  const localizedMapUrl = localizedMapUrls[path];
  if (!localizedMapUrl) return;
  const mapScript = document.createElement('script');
  mapScript.src = localizedMapUrl;
  mapScript.onload = loadCore;
  mapScript.onerror = loadCore;
  document.head.appendChild(mapScript);
})();"""
            master = layouts / "master.njk"
            master.write_text(template, encoding="utf-8")
            (assets / "xbox-catalogue-core.js").write_text(
                "const maps = ['xbox-game-pass-ultimate-de-descriptions.json', "
                "'xbox-game-pass-ultimate-fr-descriptions.json', "
                "'xbox-game-pass-ultimate-es-descriptions.json']; "
                "const cache = '?v=20261224-phase1-localized-maps-v1';",
                encoding="utf-8",
            )
            for lang in ("de", "fr", "es"):
                (assets / f"xbox-game-pass-ultimate-{lang}-descriptions.js").write_text(
                    "window.subliGameDescriptionMaps = {};", encoding="utf-8"
                )
                (assets / f"xbox-game-pass-ultimate-{lang}-descriptions.json").write_text(
                    json.dumps({"games": {"Example": {"description": f"{lang} description"}}}),
                    encoding="utf-8",
                )

            migration = PREPARE.patch_localized_description_preload(theme)
            validation = PREPARE.validate_localized_description_migration(theme, assets, migration)
            self.assertTrue(validation["valid"])
            self.assertEqual(validation["legacy_js_references"], 0)
            PREPARE.version_asset_references(theme)
            core_after_versioning = (assets / "xbox-catalogue-core.js").read_text(encoding="utf-8")
            locale_hashes = [
                hashlib.sha256((assets / f"xbox-game-pass-ultimate-{lang}-descriptions.json").read_bytes()).hexdigest()[:16]
                for lang in ("de", "fr", "es")
            ]
            expected_locale_version = hashlib.sha256("".join(locale_hashes).encode("ascii")).hexdigest()[:16]
            self.assertIn(expected_locale_version, core_after_versioning)
            self.assertNotIn("20261224-phase1-localized-maps-v1", core_after_versioning)
            PREPARE.validate_retired_theme_assets_unreferenced(theme)
            removed = PREPARE.remove_retired_theme_assets(assets)
            self.assertEqual(removed["removed_files"], 3)
            for lang in ("de", "fr", "es"):
                self.assertFalse((assets / f"xbox-game-pass-ultimate-{lang}-descriptions.js").exists())
                self.assertTrue((assets / f"xbox-game-pass-ultimate-{lang}-descriptions.json").is_file())
            migrated_template = master.read_text(encoding="utf-8")
            self.assertIn("SUBLI_LOCALIZED_JSON_MAPS_V1", migrated_template)
            self.assertNotIn("localizedMapUrls", migrated_template)

    def test_retired_theme_database_assets_are_removed_not_backed_up(self):
        with tempfile.TemporaryDirectory() as temp:
            theme = Path(temp)
            assets = theme / "assets"
            assets.mkdir()
            originals = {}
            for filename in PREPARE.RETIRED_THEME_ASSETS:
                if filename.endswith(".js"):
                    raw = (
                        "window.subliGameDescriptionMaps = window.subliGameDescriptionMaps || {};"
                        + "window.subliGameDescriptionMaps.de = {Legacy:{description:'old'}};"
                    ).encode("utf-8")
                else:
                    payload = {"games": [{"name": filename, "description": "legacy" * 200}]}
                    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                (assets / filename).write_bytes(raw)
                originals[filename] = len(raw)

            PREPARE.validate_retired_theme_assets_unreferenced(theme)
            result = PREPARE.remove_retired_theme_assets(assets)

            self.assertEqual(result["removed_files"], len(originals))
            self.assertEqual(result["deletions"], len(originals))
            self.assertEqual(result["bytes_saved"], sum(originals.values()))
            for filename in originals:
                self.assertFalse((assets / filename).exists(), filename)

            second = PREPARE.remove_retired_theme_assets(assets)
            self.assertEqual(second["removed_files"], 0)
            self.assertEqual(second["deletions"], 0)
            self.assertEqual(list(theme.rglob("*backup*")), [])

    def test_retired_theme_assets_are_not_referenced_by_active_theme_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            theme = Path(temp)
            assets = theme / "assets"
            assets.mkdir()
            (assets / "xbox-catalogue-fallback.json").write_text(
                '{"schema_version":1,"retired":true}', encoding="utf-8"
            )
            (theme / "assets" / "xbox-catalogue-publish-manifest.json").write_text(
                json.dumps({"retired_theme_assets": [{"file": "xbox-catalogue-fallback.json"}]}),
                encoding="utf-8",
            )
            PREPARE.validate_retired_theme_assets_unreferenced(theme)
            (theme / "page.njk").write_text(
                "{{ 'xbox-catalogue-fallback.json' | assetUrl }}", encoding="utf-8"
            )
            with self.assertRaisesRegex(RuntimeError, "still referenced"):
                PREPARE.validate_retired_theme_assets_unreferenced(theme)

    def test_active_dlc_provenance_no_longer_points_to_retired_catalogue_duplicates(self):
        payload = json.loads(
            (ROOT / "data" / "editorial" / "xbox-catalogue-dlc-index.json").read_text(encoding="utf-8")
        )
        sources = [
            source.get("file")
            for record in payload.get("records", [])
            for source in record.get("sources", [])
        ]
        self.assertNotIn("xbox-catalogue-fallback.json", sources)
        self.assertNotIn("xbox-game-pass-ultimate-lt-catalog.json", sources)


    def test_photo_webp_optimization_preserves_dimensions_and_skips_text_screenshots(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = Path(temp)
            photo = assets / "catalogue-hero.webp"
            photo_image = Image.effect_noise((640, 480), 100).convert("RGB")
            photo_image.save(photo, format="WEBP", quality=96, method=6)
            original_photo_size = photo.stat().st_size

            text_screenshot = assets / "xbox-game-pass-enter-password.webp"
            text_image = Image.new("RGB", (480, 900), "white")
            draw = ImageDraw.Draw(text_image)
            draw.text((24, 24), "Enter your password", fill="black")
            text_image.save(text_screenshot, format="WEBP", quality=96, method=6)
            original_text_bytes = text_screenshot.read_bytes()

            result = PREPARE.optimize_photo_webp_assets(assets, quality=75)

            self.assertEqual(result["optimized_photo_assets"], 1)
            self.assertGreater(result["bytes_saved"], 0)
            self.assertLess(photo.stat().st_size, original_photo_size)
            with Image.open(photo) as optimized:
                self.assertEqual(optimized.format, "WEBP")
                self.assertEqual(optimized.size, (640, 480))
            self.assertEqual(text_screenshot.read_bytes(), original_text_bytes)


    def test_photo_webp_optimizer_skips_mislabeled_or_invalid_image_files(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = Path(temp)
            broken = assets / "catalogue-background.webp"
            original = b"not-a-webp-payload"
            broken.write_bytes(original)

            result = PREPARE.optimize_photo_webp_assets(assets, quality=75)

            self.assertEqual(result["scanned_photo_assets"], 1)
            self.assertEqual(result["optimized_photo_assets"], 0)
            self.assertEqual(broken.read_bytes(), original)
            self.assertEqual(len(result["skipped_assets"]), 1)
            self.assertEqual(result["skipped_assets"][0]["file"], broken.name)
            self.assertIn("original retained", result["skipped_assets"][0]["reason"])


    def test_theme_storage_estimate_accounts_for_binary_base64_expansion(self):
        with tempfile.TemporaryDirectory() as temp:
            theme = Path(temp)
            assets = theme / "assets"
            assets.mkdir()
            (theme / "layouts").mkdir()
            (theme / "layouts" / "master.njk").write_text("abc", encoding="utf-8")
            Image.new("RGB", (32, 32), "blue").save(assets / "logo.webp", format="WEBP")

            estimate = PREPARE.estimate_theme_storage_bytes(theme)
            binary_size = (assets / "logo.webp").stat().st_size
            expected_overhead = 4 * ((binary_size + 2) // 3) - binary_size
            self.assertEqual(estimate["theme_file_count"], 2)
            self.assertEqual(estimate["theme_binary_bytes"], binary_size)
            self.assertEqual(estimate["theme_binary_base64_overhead_bytes"], expected_overhead)
            self.assertEqual(
                estimate["theme_serialized_estimate_bytes"],
                estimate["theme_raw_bytes"] + expected_overhead,
            )


    def test_chunked_catalogue_assets_preserve_all_game_data_and_respect_upload_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = Path(temp)
            games = [
                {"name": f"Game {index}", "plans": ["ultimate"], "description": "x" * 170}
                for index in range(12)
            ]
            payload = {
                "source": "Microsoft Xbox Game Pass public catalog",
                "updated_at": "2026-12-25T01:00:00+00:00",
                "service_counts": {"ultimate": len(games)},
                "games": games,
            }
            source_sha = hashlib.sha256(
                (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            ).hexdigest()
            result = PREPARE.write_chunked_catalogue_assets(
                payload, assets, source_sha, max_chunk_bytes=900
            )

            manifest = json.loads((assets / "xbox-essential.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["catalogue_asset_schema"], "sharded-v1")
            self.assertEqual(manifest["catalogue_chunk_game_count"], len(games))
            self.assertEqual(manifest["catalogue_payload_sha256"], source_sha)
            self.assertEqual(manifest["games"], [])
            self.assertGreater(len(result["chunks"]), 1)

            restored = []
            for descriptor in manifest["catalogue_chunks"]:
                shard_path = assets / descriptor["file"]
                raw = shard_path.read_bytes()
                self.assertLessEqual(len(raw), 900)
                self.assertEqual(hashlib.sha256(raw).hexdigest(), descriptor["sha256"])
                shard = json.loads(raw.decode("utf-8"))
                self.assertEqual(len(shard["games"]), descriptor["game_count"])
                restored.extend(shard["games"])
            self.assertEqual(restored, games)
            validation = PREPARE.validate_chunked_catalogue_assets(payload, assets, source_sha)
            self.assertTrue(validation["valid"])
            self.assertEqual(validation["game_count"], len(games))
            self.assertEqual(validation["chunk_count"], len(result["chunks"]))

            first_shard = assets / manifest["catalogue_chunks"][0]["file"]
            first_shard.write_text('{"games":[]}', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "byte count mismatch|SHA-256 mismatch"):
                PREPARE.validate_chunked_catalogue_assets(payload, assets, source_sha)

    def test_core_catalogue_loader_reassembles_local_shards_and_bumps_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "xbox-catalogue-core.js"
            path.write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';\n"
                "  const catalogueDeliveryEndpoints = [\n"
                "  { url: endpoint, label: 'microsoft-live' },\n"
                "  { url: endpointMirror, label: 'microsoft-cdn-mirror' }\n"
                "];\n"
                "async function refresh() { return await requestJson(delivery.url, { cache: 'default' }, 9000); }\n"
                "async function load() { return await requestJson(delivery.url, { cache: 'default' }, 9000); }\n"
                "const CATALOGUE_CACHE_KEY = 'microsoft-xbox-game-pass-v1';\n",
                encoding="utf-8",
            )
            PREPARE.patch_core(path)
            result = path.read_text(encoding="utf-8")
            self.assertIn("SUBLI_CATALOGUE_CHUNK_LOADER_V1", result)
            self.assertEqual(result.count("await requestCataloguePayload(delivery.url, {"), 2)
            self.assertIn("'microsoft-xbox-game-pass-v2'", result)
            self.assertNotIn("raw.githubusercontent.com", result)

    def test_custom_js_catalogue_refresh_reassembles_local_shards(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "custom.js"
            path.write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';\n"
                "const endpointMirror = 'https://cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync@main/xbox-essential.json';\n"
                "  const CHECK_KEY = 'subli-microsoft-catalogue-last-check-v1';\n"
                "async function fetchLatestFeed() {\n"
                "  const data = await subliFetchJsonWithTimeout(delivery, { cache: 'default' }, 9500);\n"
                "  return data;\n"
                "}\n",
                encoding="utf-8",
            )
            PREPARE.patch_custom_js(path)
            result = path.read_text(encoding="utf-8")
            self.assertIn("SUBLI_CATALOGUE_CHUNK_REFRESH_V1", result)
            self.assertEqual(result.count("await subliFetchCataloguePayload(delivery, {"), 1)
            self.assertIn("subli-microsoft-catalogue-last-check-v2", result)
            self.assertNotIn("raw.githubusercontent.com", result)


    def test_random_picks_template_reassembles_catalogue_shards(self):
        template = (
            '<section data-xgp-random data-live-url="{{ \'xbox-essential.json\' | assetUrl }}"></section>\n'
            '<script>\n'
            '  function fetchJson(url, timeoutMs) { return Promise.resolve({}); }\n'
            '  async function loadGames() {\n'
            '    var payload = await fetchJson(liveUrl, 15000);\n'
            '    return payload;\n'
            '  }\n'
            '  function platformLabels(platforms) { return platforms; }\n'
            '</script>\n'
        )
        patched = PREPARE.patch_random_pick_template(template, Path("custom-page-ka-zaisti-xbox-game-pass.njk"))
        self.assertIn("SUBLI_XGP_RANDOM_CHUNK_LOADER_V1", patched)
        self.assertIn("await fetchCatalogueJson(liveUrl, 15000)", patched)
        self.assertIn("new URL(descriptor.file, url)", patched)
        self.assertEqual(
            PREPARE.patch_random_pick_template(patched, Path("custom-page-ka-zaisti-xbox-game-pass.njk")),
            patched,
        )


    def test_localized_description_preload_is_replaced_with_json_core_loader(self):
        with tempfile.TemporaryDirectory() as temp:
            theme = Path(temp)
            (theme / "layouts").mkdir(parents=True)
            template = theme / "layouts" / "master.njk"
            template.write_text(
                """  const localizedMapUrls = {
    'xbox-game-pass-ultimate-spiele': "{{ 'xbox-game-pass-ultimate-de-descriptions.js' | assetUrl }}?v=old",
    'jeux-xbox-game-pass-ultimate': "{{ 'xbox-game-pass-ultimate-fr-descriptions.js' | assetUrl }}?v=old",
    'juegos-xbox-game-pass-ultimate': "{{ 'xbox-game-pass-ultimate-es-descriptions.js' | assetUrl }}?v=old"
  };
  const coreUrl = "{{ 'xbox-catalogue-core.js' | assetUrl }}?v=old";
  const loadCore = () => {
    if (window.__subliCatalogueCoreRequested) return;
    window.__subliCatalogueCoreRequested = true;
    const script = document.createElement('script');
    script.src = coreUrl;
    script.async = false;
    document.head.appendChild(script);
  };
  const localizedMapUrl = localizedMapUrls[path];
  if (!localizedMapUrl) {
    loadCore();
    return;
  }
  const mapScript = document.createElement('script');
  mapScript.src = localizedMapUrl;
  mapScript.async = false;
  mapScript.onload = loadCore;
  mapScript.onerror = loadCore;
  document.head.appendChild(mapScript);
})();""",
                encoding="utf-8",
            )
            result = PREPARE.patch_localized_description_preload(theme)
            patched = template.read_text(encoding="utf-8")
            self.assertEqual(result["patched_templates"], ["layouts/master.njk"])
            self.assertIn("SUBLI_LOCALIZED_JSON_MAPS_V1", patched)
            self.assertIn("xbox-catalogue-core.js", patched)
            self.assertNotIn("localizedMapUrls", patched)
            self.assertNotIn("xbox-game-pass-ultimate-de-descriptions.js", patched)
            self.assertNotIn("xbox-game-pass-ultimate-fr-descriptions.js", patched)
            self.assertNotIn("xbox-game-pass-ultimate-es-descriptions.js", patched)
            self.assertEqual(PREPARE.patch_localized_description_preload(theme)["patched_templates"], [])

    def test_nunjucks_feed_attributes_are_local_assets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            snippet = root / "upcoming.njk"
            snippet.write_text(
                '<section data-feed-url="https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/upcoming-game-pass-games.json?v=old"></section>\\n'
                '<section data-live-url="https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old"></section>\\n'
                '{% if _usesXboxFeed %}<link rel="preconnect" href="https://sausainias-dev.github.io" crossorigin />{% endif %}',
                encoding="utf-8",
            )
            PREPARE.patch_theme_templates(root)
            result = snippet.read_text(encoding="utf-8")
            expected_feed = 'data-feed-url="' + "{{ 'upcoming-game-pass-games.json' | assetUrl }}" + '"'
            expected_live = 'data-live-url="' + "{{ 'xbox-essential.json' | assetUrl }}" + '"'
            self.assertIn(expected_feed, result)
            self.assertIn(expected_live, result)
            self.assertNotIn("raw.githubusercontent.com", result)
            self.assertNotIn("sausainias-dev.github.io", result)

    def test_core_without_legacy_dates_initializer_is_supported(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "xbox-catalogue-core.js"
            path.write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';\n"
                "function loadCatalogue() { return fetch(endpoint); }\n",
                encoding="utf-8",
            )
            PREPARE.patch_core(path)
            result = path.read_text(encoding="utf-8")
            self.assertNotIn("raw.githubusercontent.com", result)
            self.assertIn("new URL('xbox-essential.json'", result)
            self.assertNotIn("addedDatesPromise", result)

    def test_core_endpoint_already_local_is_left_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "xbox-catalogue-core.js"
            original = (
                "const endpoint = new URL('xbox-essential.json', catalogueAssetBase || window.location.href).href;\n"
                "function loadCatalogue() { return fetch(endpoint); }\n"
            )
            path.write_text(original, encoding="utf-8")
            PREPARE.patch_core(path)
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_custom_js_endpoint_already_local_is_left_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "custom.js"
            original = "const endpoint = new URL('xbox-essential.json', window.subliAssetBase || window.location.href).href;\n"
            path.write_text(original, encoding="utf-8")
            PREPARE.patch_custom_js(path)
            self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_core_standalone_external_dates_url_is_redirected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "xbox-catalogue-core.js"
            path.write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';\n"
                "const dateEndpoint = 'https://sausainias-dev.github.io/xbox-essential-sync/xbox-essential-added-dates.json?v=old';\n",
                encoding="utf-8",
            )
            PREPARE.patch_core(path)
            result = path.read_text(encoding="utf-8")
            self.assertNotIn("sausainias-dev.github.io", result)
            self.assertIn("xbox-catalogue-added-dates.json", result)

    def test_patch_upcoming_scripts_reads_sibling_sell_auth_asset(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ("upcoming-game-pass-games.js", "upcoming-game-pass-games-lt.js"):
                path = Path(temp) / name
                path.write_text(self.make_upcoming(), encoding="utf-8")
                PREPARE.patch_upcoming(path)
                result = path.read_text(encoding="utf-8")
                self.assertNotIn("raw.githubusercontent.com", result)
                self.assertIn("new URL('upcoming-game-pass-games.json'", result)

    def test_prepare_copies_canonical_theme_assets_without_creating_backups(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            theme = root / "themes" / "123"
            assets = theme / "assets"
            (theme / "layouts").mkdir(parents=True)
            assets.mkdir(parents=True)
            (theme / "layouts" / "master.njk").write_text(
                '<link href="{{ \'subli-game-detail-cinematic.css\' | assetUrl }}?v=old" rel="stylesheet"/>\\n'
                '<script src="{{ \'custom.js\' | assetUrl }}?v=old"></script>\\n'
                '<script src="{{ \'xbox-catalogue-core.js\' | assetUrl }}?v=old"></script>',
                encoding="utf-8",
            )
            (assets / "keep-existing.css").write_text("body{}", encoding="utf-8")
            (assets / "xbox-catalogue-core.js").write_text(self.make_core(), encoding="utf-8")
            (assets / "custom.js").write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';",
                encoding="utf-8",
            )
            for name in ("upcoming-game-pass-games.js", "upcoming-game-pass-games-lt.js"):
                (assets / name).write_text(self.make_upcoming(), encoding="utf-8")

            (root / "theme-assets").mkdir()
            theme_css_source = root / "theme-assets" / "subli-game-detail-cinematic.css"
            theme_css_source.write_text("/* canonical cinematic theme css */\\n.sa-xbox-essential-page .sa-xbox-modal{display:grid}", encoding="utf-8")

            (root / "data").mkdir()
            editorial_dir = root / "data" / "editorial"
            editorial_dir.mkdir()
            (editorial_dir / "xbox-catalogue-gamepass-dlc.json").write_text(
                json.dumps({"source":"Microsoft Xbox Game Pass public catalog","count":0,"games":[]}),
                encoding="utf-8",
            )
            playtime_payload = {
                "games": [
                    {"name": "Example Game", "main_story_hours": 20, "completionist_hours": 55}
                ]
            }
            source_playtime = editorial_dir / "xbox-catalogue-playtime.json"
            source_playtime.write_text(json.dumps(playtime_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            (root / "xbox-essential.json").write_text(json.dumps({
                "updated_at": "2026-12-25T01:00:00+00:00",
                "games": [{"name": "Example Game"}],
                "local_catalogue": {"record_count": 1}
            }), encoding="utf-8")
            (root / "upcoming-game-pass-games.json").write_text(json.dumps({
                "updated_at": "2026-12-25T01:00:00+00:00",
                "games": [{"name": "Upcoming Game"}]
            }), encoding="utf-8")
            editorial_locales = editorial_dir / "locales"
            editorial_locales.mkdir(parents=True)
            for locale in ("lt", "en", "de"):
                (editorial_locales / f"{locale}.json").write_text(
                    json.dumps({"locale": locale}), encoding="utf-8"
                )

            with patch.object(PREPARE, "ROOT", root), patch.object(
                sys, "argv", ["prepare_sellauth_theme.py", "--theme-dir", str(theme)]
            ), patch.object(PREPARE, "patch_catalogue_theme") as patch_theme, contextlib.redirect_stdout(io.StringIO()):
                PREPARE.main()
                patch_theme.assert_called_once_with(theme)

            self.assertTrue((assets / "keep-existing.css").is_file())
            self.assertTrue((assets / "xbox-essential.json").is_file())
            self.assertTrue((assets / "upcoming-game-pass-games.json").is_file())
            self.assertEqual(
                (assets / "subli-game-detail-cinematic.css").read_text(encoding="utf-8"),
                theme_css_source.read_text(encoding="utf-8"),
            )
            catalogue_asset_manifest = json.loads((assets / "xbox-essential.json").read_text(encoding="utf-8"))
            self.assertEqual(catalogue_asset_manifest["catalogue_asset_schema"], "sharded-v1")
            self.assertEqual(catalogue_asset_manifest["catalogue_chunk_game_count"], 1)
            shard = assets / catalogue_asset_manifest["catalogue_chunks"][0]["file"]
            self.assertEqual(json.loads(shard.read_text(encoding="utf-8"))["games"][0]["name"], "Example Game")
            self.assertLessEqual((assets / "xbox-essential.json").stat().st_size, PREPARE.MAX_SELLAUTH_THEME_ASSET_BYTES)
            self.assertLessEqual(shard.stat().st_size, PREPARE.MAX_SELLAUTH_THEME_ASSET_BYTES)
            self.assertEqual(list(assets.glob("xbox-essential-*.json")), [])
            self.assertEqual(list(assets.glob("upcoming-game-pass-games-*.json")), [])
            self.assertEqual(
                (assets / "subli-game-detail-cinematic.css").read_text(encoding="utf-8"),
                theme_css_source.read_text(encoding="utf-8"),
            )
            self.assertTrue((assets / "xbox-catalogue-publish-manifest.json").is_file())
            compact_playtime = assets / "xbox-catalogue-playtime.json"
            self.assertEqual(json.loads(compact_playtime.read_text(encoding="utf-8")), playtime_payload)
            self.assertLess(compact_playtime.stat().st_size, source_playtime.stat().st_size)
            manifest_payload = json.loads((assets / "xbox-catalogue-publish-manifest.json").read_text(encoding="utf-8"))
            self.assertIn("GitHub main commit history", manifest_payload["rollback_source"])
            self.assertEqual(
                json.loads((theme / "locales" / "lt.json").read_text(encoding="utf-8"))["locale"],
                "lt",
            )
            self.assertEqual(
                json.loads((theme / "locales" / "en.json").read_text(encoding="utf-8"))["locale"],
                "en",
            )
            self.assertNotIn("raw.githubusercontent.com", (assets / "xbox-catalogue-core.js").read_text(encoding="utf-8"))
            self.assertNotIn("raw.githubusercontent.com", (assets / "upcoming-game-pass-games.js").read_text(encoding="utf-8"))

            catalogue_hash = hashlib.sha256((assets / "xbox-essential.json").read_bytes()).hexdigest()[:16]
            upcoming_hash = hashlib.sha256((assets / "upcoming-game-pass-games.json").read_bytes()).hexdigest()[:16]
            custom_hash = hashlib.sha256((assets / "custom.js").read_bytes()).hexdigest()[:16]
            core_hash = hashlib.sha256((assets / "xbox-catalogue-core.js").read_bytes()).hexdigest()[:16]
            theme_css_hash = hashlib.sha256((assets / "subli-game-detail-cinematic.css").read_bytes()).hexdigest()[:16]
            core_js = (assets / "xbox-catalogue-core.js").read_text(encoding="utf-8")
            upcoming_js = (assets / "upcoming-game-pass-games.js").read_text(encoding="utf-8")
            master = (theme / "layouts" / "master.njk").read_text(encoding="utf-8")
            self.assertIn("xbox-essential.json?v=" + catalogue_hash, core_js)
            self.assertIn("upcoming-game-pass-games.json?v=" + upcoming_hash, upcoming_js)
            self.assertIn("custom.js' | assetUrl }}?v=" + custom_hash, master)
            self.assertIn("xbox-catalogue-core.js' | assetUrl }}?v=" + core_hash, master)
            self.assertIn("subli-game-detail-cinematic.css' | assetUrl }}?v=" + theme_css_hash, master)


if __name__ == "__main__":
    unittest.main()
