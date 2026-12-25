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


class SellAuthPublisherTests(unittest.TestCase):
    def make_core(self):
        return """const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';
  // jsDelivr serves the exact same repository file.
  const endpointMirror = 'https://cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync@main/xbox-essential.json?v=old';
  const catalogueDeliveryEndpoints = [
    { url: endpoint, label: 'microsoft-live' },
    { url: endpointMirror, label: 'microsoft-cdn-mirror' }
  ];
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

    def test_sellauth_cli_guard_fails_before_deletion_when_remote_file_is_missing_locally(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sync-theme.js"
            path.write_text(
                "  // Deleted locally\n"
                "  for (const file in remoteFiles) {\n"
                "    if (!localFiles[file]) {\n"
                "      deletes.push(file);\n"
                "    }\n"
                "  }\n"
                "  // Upload changed/new\n"
                "  for (const file of uploads) {\n"
                "    await api.updateFile(file);\n"
                "  }\n",
                encoding="utf-8",
            )
            PATCH_CLI.patch_cli(path)
            patched = path.read_text(encoding="utf-8")
            self.assertIn("remote SellAuth file is missing locally", patched)
            self.assertNotIn("deletes.push(file)", patched)
            self.assertIn("// Upload changed/new", patched)

    def test_sellauth_cli_guard_refuses_unknown_cli_source(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sync-theme.js"
            path.write_text("export function syncTheme() { return true; }", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "changed"):
                PATCH_CLI.patch_cli(path)

    def test_patch_core_removes_external_catalogue_and_date_urls(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "xbox-catalogue-core.js"
            path.write_text(self.make_core(), encoding="utf-8")
            PREPARE.patch_core(path)
            result = path.read_text(encoding="utf-8")
            self.assertNotIn("raw.githubusercontent.com", result)
            self.assertNotIn("sausainias-dev.github.io", result)
            self.assertNotIn("cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync", result)
            self.assertNotIn("endpointMirror", result)
            self.assertIn("sellauth-theme-asset", result)
            self.assertIn("new URL('xbox-essential.json'", result)
            self.assertIn("new URL('xbox-catalogue-added-dates.json'", result)

    def test_custom_js_uses_local_sell_auth_asset(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "custom.js"
            path.write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';\n"
                "const endpointMirror = 'https://cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync@main/xbox-essential.json?v=old';\n"
                "for (const delivery of [endpoint, endpointMirror]) { fetch(delivery); }",
                encoding="utf-8",
            )
            PREPARE.patch_custom_js(path)
            result = path.read_text(encoding="utf-8")
            self.assertNotIn("raw.githubusercontent.com", result)
            self.assertNotIn("cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync", result)
            self.assertNotIn("endpointMirror", result)
            self.assertIn("for (const delivery of [endpoint])", result)
            self.assertIn("new URL('xbox-essential.json', window.subliAssetBase", result)


    def test_patch_dlc_catalogue_connects_separate_feed_filter_and_parent_game_modal(self):
        core = """    const list = Array.isArray(data.games) ? data.games : null;
    if (!list || !list.length || list.some(game => !game || !String(game.name || '').trim() || !Array.isArray(game.plans))) return false;
  let games = [];
  let planGames = [];
  let uniquePlanGames = [];
  const platformScopedPlanGames = () => {
    const selected = platformFilter ? platformFilter.value : 'all';
    return uniquePlanGames.filter(game => platformMatches(game, selected));
  };
      const count = option.value === 'all'
        ? uniquePlanGames.length
        : uniquePlanGames.filter(game => platformMatches(game, option.value)).length;
  const uniqueGamesByIdentity = items => {
    const seen = new Set();
    return items.filter(game => {
      const key = gameIdentity(game);
      if (!key || key === '|') return true;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  };
      games = Array.isArray(data) ? data : (data.games || []);
      root.dataset.catalogueMembershipSource = 'microsoft-live-only';
      planGames = games.filter(inPlan);
      uniquePlanGames = uniqueGamesByIdentity(planGames);
    let output = uniquePlanGames.filter(game => {
    const planTotal = uniquePlanGames.length;
    root.querySelectorAll('[data-xbox-filter]').forEach(b =>
      b.classList.toggle('is-active', b.dataset.xboxFilter === value)
    );
    render();
    root.querySelector('[data-xbox-genre="all"]')?.classList.add('is-active');
    genreList?.querySelectorAll('[data-xbox-genre]')?.forEach(button => button.classList.remove('is-active'));
    visible = 24;
      let game = games.find(item => item.url === open.dataset.xboxOpen || item.name === open.dataset.xboxOpen);
    const localizedDetailLabels = {
      de:{'Main story':'Hauptgeschichte','Campaign chapters':'Kampagnenkapitel','Genres':'Genres','Game modes':'Spielmodi','Game style':'Spielstil','Developer':'Entwickler','Publisher':'Publisher','Platforms':'Plattformen','Available on':'Verfügbar in','Added':'Hinzugefügt','Leaves':'Wird entfernt','Content type':'Inhaltstyp'},
      fr:{'Main story':'Histoire principale','Campaign chapters':'Chapitres de campagne','Genres':'Genres','Game modes':'Modes de jeu','Game style':'Style de jeu','Developer':'Développeur','Publisher':'Éditeur','Platforms':'Plateformes','Available on':'Disponible avec','Added':'Ajouté','Leaves':'Retiré','Content type':'Type de contenu'},
      es:{'Main story':'Historia principal','Campaign chapters':'Capítulos de campaña','Genres':'Géneros','Game modes':'Modos de juego','Game style':'Estilo de jeu','Developer':'Desarrollador','Publisher':'Editor','Platforms':'Plataformas','Available on':'Disponible en','Added':'Añadido','Leaves':'Se retira','Content type':'Tipo de contenido'}
    };
    details.innerHTML =
      (isDlcGame(game) ? detailRow(label('Content type','Turinio tipas'), 'DLC') : '') +
      detailRow(label('Genres','Žanrai'), genresOf(game).map(displayGenre)) +
      detailRow(label('Game modes','Žaidimo režimai'), modesOf(game)) +
      'main_story_hours','main_story_hours_display','main_story_hours_type',
      'main_story_hours_estimate_type','playtime_estimate_type','is_dlc',
      'estimated_playtime_min_hours','estimated_playtime_max_hours',
      'estimated_average_playtime_hours','early_access_initial_content_hours',
      'main_plus_extras_hours','main_plus_extras_hours_type','main_plus_extras_hours_estimate_type',
      'completionist_hours','completionist_hours_type','completionist_hours_estimate_type',
      'cover_url','description','description_en'
          'main_plus_extras_hours','main_plus_extras_hours_type',
          'completionist_hours','completionist_hours_type','estimated_playtime_min_hours',
          'estimated_playtime_max_hours','estimated_average_playtime_hours','is_dlc'
  function setFilter(value) {
    filter = value;
    visible = 24;
    root.querySelectorAll('[data-xbox-filter]').forEach(b =>
      b.classList.toggle('is-active', b.dataset.xboxFilter === value)
    );
    render();
  }
  function resetCatalogFilters() {
    search.value = '';
    genre = 'all';
    filter = 'all';
    if (durationFilter) durationFilter.value = 'all';
    if (platformFilter) platformFilter.value = 'all';
    root.querySelectorAll('[data-xbox-filter]').forEach(button =>
      button.classList.toggle('is-active', button.dataset.xboxFilter === 'all')
    );
    root.querySelector('[data-xbox-genre="all"]')?.classList.add('is-active');
    genreList?.querySelectorAll('[data-xbox-genre]')?.forEach(button => button.classList.remove('is-active'));
    visible = 24;
  }
"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "xbox-catalogue-core.js"
            path.write_text(core, encoding="utf-8")
            PREPARE.patch_dlc_catalogue(path)
            result = path.read_text(encoding="utf-8")
            self.assertIn("uniquePlanDlcGames = uniqueDlcGamesByProductId(dlcGames.filter(inPlan))", result)
            self.assertIn("filter === 'dlc' ? uniquePlanDlcGames : uniquePlanGames", result)
            self.assertIn("dlcGames.find(item => item.url === open.dataset.xboxOpen", result)
            self.assertIn("baseGameMarkup +", result)
            self.assertIn("Pagrindinis žaidimas", result)
            self.assertIn("configurePlatformControls();", result)
            self.assertIn("configureDurationControls();", result)
            self.assertIn("renderGenres();", result)
            self.assertNotIn("'cover_url','description','description_en'", result)
            self.assertNotIn("'playtime_estimate_type','is_dlc'", result)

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

    def test_prepare_adds_local_feeds_minifies_editorial_json_and_preserves_old_backups(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            theme = root / "themes" / "123"
            assets = theme / "assets"
            (theme / "layouts").mkdir(parents=True)
            assets.mkdir(parents=True)
            (theme / "layouts" / "master.njk").write_text(
                '<script src="{{ \'custom.js\' | assetUrl }}?v=old"></script>\\n'
                '<script src="{{ \'xbox-catalogue-core.js\' | assetUrl }}?v=old"></script>',
                encoding="utf-8",
            )
            (assets / "keep-existing.css").write_text("body{}", encoding="utf-8")
            (assets / "xbox-essential-legacy-backup.json").write_text('{"games":[]}', encoding="utf-8")
            (assets / "upcoming-game-pass-games-legacy-backup.json").write_text('{"games":[]}', encoding="utf-8")
            (assets / "xbox-catalogue-core.js").write_text(self.make_core(), encoding="utf-8")
            (assets / "custom.js").write_text(
                "const endpoint = 'https://raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json?v=old';",
                encoding="utf-8",
            )
            for name in ("upcoming-game-pass-games.js", "upcoming-game-pass-games-lt.js"):
                (assets / name).write_text(self.make_upcoming(), encoding="utf-8")

            (root / "data").mkdir()
            editorial_dir = root / "data" / "editorial"
            editorial_dir.mkdir()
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
            ), patch.object(PREPARE, "patch_dlc_catalogue"), contextlib.redirect_stdout(io.StringIO()):
                PREPARE.main()

            self.assertTrue((assets / "keep-existing.css").is_file())
            self.assertTrue((assets / "xbox-essential.json").is_file())
            self.assertTrue((assets / "upcoming-game-pass-games.json").is_file())
            immutable_catalogues = list(assets.glob("xbox-essential-*.json"))
            immutable_upcoming = list(assets.glob("upcoming-game-pass-games-*.json"))
            self.assertEqual([x.name for x in immutable_catalogues], ["xbox-essential-legacy-backup.json"])
            self.assertEqual([x.name for x in immutable_upcoming], ["upcoming-game-pass-games-legacy-backup.json"])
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
            core_js = (assets / "xbox-catalogue-core.js").read_text(encoding="utf-8")
            upcoming_js = (assets / "upcoming-game-pass-games.js").read_text(encoding="utf-8")
            master = (theme / "layouts" / "master.njk").read_text(encoding="utf-8")
            self.assertIn("xbox-essential.json?v=" + catalogue_hash, core_js)
            self.assertIn("upcoming-game-pass-games.json?v=" + upcoming_hash, upcoming_js)
            self.assertIn("custom.js' | assetUrl }}?v=" + custom_hash, master)
            self.assertIn("xbox-catalogue-core.js' | assetUrl }}?v=" + core_hash, master)


if __name__ == "__main__":
    unittest.main()
