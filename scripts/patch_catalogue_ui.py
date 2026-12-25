"""Patch a pulled SellAuth theme with advanced Game Pass filters and Microsoft media."""
from __future__ import annotations
from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from catalogue_runtime_cleanup import clean_catalogue_runtime, clean_catalogue_styles


def one(text: str, old: str, new: str, label: str) -> str:
    n = text.count(old)
    if n != 1:
        raise RuntimeError(f"{label}: expected one anchor, found {n}")
    return text.replace(old, new, 1)


def strip_legacy_cover_sources(source: str) -> str:
    """Remove obsolete regional catalogue snapshots and manually curated cover overrides."""
    s = source

    # This file was a stale 660-row regional copy of Microsoft catalogue facts.
    # The validated Microsoft storefront feed already contains the authoritative
    # cover_url values, so the browser must not fetch or merge the duplicate.
    promise_start = s.find("    const regionalCoverIndexPromise =")
    if promise_start >= 0:
        promise_end = s.find("    const regionalDescriptionFiles =", promise_start)
        if promise_end < 0:
            raise RuntimeError("Cannot safely remove the retired regional cover-index request.")
        s = s[:promise_start] + s[promise_end:]

    old_all = """        return Promise.all([
          Promise.resolve(data), regionalCoverIndexPromise,
          regionalDescriptionsPromise, regionalPlaytimeIndexPromise
        ]);"""
    new_all = """        return Promise.all([
          Promise.resolve(data), regionalDescriptionsPromise, regionalPlaytimeIndexPromise
        ]);"""
    if old_all in s:
        s = s.replace(old_all, new_all, 1)
    if "regionalCoverIndexPromise" in s:
        raise RuntimeError("The retired regional cover-index request is still referenced.")

    s = s.replace(
        "([data, coverIndex, regionalDescriptions, regionalPlaytime])",
        "([data, regionalDescriptions, regionalPlaytime])",
        1,
    )
    # Remove the title-keyed overlay that copied covers out of the regional snapshot.
    cover_map = s.find("        const coverByName = new Map();")
    if cover_map >= 0:
        first_loop = s.find("        allGames.forEach(game => {", cover_map)
        second_loop = s.find("        allGames.forEach(game => {", first_loop + 1)
        if first_loop < 0 or second_loop < 0:
            raise RuntimeError("Cannot safely remove the regional cover overlay.")
        s = s[:cover_map] + s[second_loop:]
    if "coverByName" in s:
        raise RuntimeError("The obsolete regional cover overlay remains in the runtime.")
    if "coverIndex" in s:
        raise RuntimeError("The retired regional cover-index payload is still referenced.")

    # Remove the last hand-entered third-party artwork fallback.
    fallback_map = s.find("          const editorialCoverFallbacks = new Map([")
    if fallback_map >= 0:
        comment = "          // This artwork already exists in the linked Subli weekend guide."
        start = s.rfind(comment, 0, fallback_map)
        if start < 0:
            start = fallback_map
        end = s.find("          // The source feed controls which games belong to Ultimate.", fallback_map)
        if end < 0:
            raise RuntimeError("Cannot safely remove the editorial artwork fallback.")
        s = s[:start] + s[end:]
    if "editorialCoverFallbacks" in s:
        raise RuntimeError("A hand-entered editorial cover fallback remains in the runtime.")

    # The dependency-light regional recovery renderer must use the same
    # Microsoft cover_url field as every other card.
    old_basic = """            const key = regionalFold(game.name);
            const cover = String(game.regional_cover_url || game.cover_url || regionalCleanCoverByName.get(key) || '').trim();"""
    if old_basic in s:
        s = s.replace(old_basic, "            const cover = String(game.cover_url || '').trim();", 1)

    covered_start = s.find("          const covered = ultimate.filter(game => {")
    if covered_start >= 0:
        covered_end_marker = "          }).sort(byYear);"
        covered_end = s.find(covered_end_marker, covered_start)
        if covered_end < 0:
            raise RuntimeError("Cannot safely remove the hand-curated regional cover check.")
        replacement = "          const covered = ultimate.filter(game => String(game.cover_url || '').startsWith('https://')).sort(byYear);"
        s = s[:covered_start] + replacement + s[covered_end + len(covered_end_marker):]

    forbidden = (
        "xbox-game-pass-ultimate-lt-catalog.json",
        "regionalCoverIndexPromise",
        "coverIndex",
        "coverByName",
        "editorialCoverFallbacks",
        "regionalCleanCoverByName",
        "regional_cover_url",
    )
    leftovers = [value for value in forbidden if value in s]
    if leftovers:
        raise RuntimeError("Legacy cover sources remain after patch: " + ", ".join(leftovers))
    return s

def patch_core(source: str) -> str:
    marker = "SUBLI_MICROSOFT_FILTERS_GALLERY_V1"
    if marker in source:
        return clean_catalogue_runtime(strip_legacy_cover_sources(source))
    s = source
    s = one(s,
        "  let games = [];\n  let planGames = [];\n  let uniquePlanGames = [];",
        "  let games = [];\n  let planGames = [];\n  let uniquePlanGames = [];\n  let gamepassDlc = [];\n  const FACET_GROUPS = ['plans','years','platforms','genres','modes','playtime','sizes','ratings'];\n  const facetState = Object.fromEntries(FACET_GROUPS.map(key => [key, []]));\n  const facetVisibilityKey = 'subli-xbox-filter-visibility-v1';\n  let visibleFacetGroups = new Set(FACET_GROUPS);\n  const facetOptions = Object.fromEntries(FACET_GROUPS.map(key => [key, new Map()]));",
        "filter state")

    helper = r"""  /* SUBLI_MICROSOFT_FILTERS_GALLERY_V1 */
  const facetLocale = isLithuanianUltimate || catalogPageLocale === 'lt' ? 'lt' : (['de','fr','es','it','nl','pl','pt'].includes(catalogPageLocale) ? catalogPageLocale : 'en');
  const facetText = {
    lt:{plans:'Game Pass planas',years:'Išleidimo metai',platforms:'Platformos',genres:'Žanrai',modes:'Žaidimo režimai',playtime:'Įveikimo trukmė',sizes:'Žaidimo dydis',ratings:'Amžiaus reitingas',customize:'Rodyti / slėpti filtrus',clear:'Išvalyti pasirinkimus',unknown:'Nenurodyta',galleryOpen:'Atidaryti galerijos vaizdą'},
    en:{plans:'Game Pass plan',years:'Release year',platforms:'Platforms',genres:'Genres',modes:'Game modes',playtime:'Playtime',sizes:'Install size',ratings:'Age rating',customize:'Show / hide filters',clear:'Clear selections',unknown:'Not specified',galleryOpen:'Open gallery image'},
    de:{plans:'Game-Pass-Tarif',years:'Erscheinungsjahr',platforms:'Plattformen',genres:'Genres',modes:'Spielmodi',playtime:'Spielzeit',sizes:'Installationsgröße',ratings:'Altersfreigabe',customize:'Filter anzeigen / ausblenden',clear:'Auswahl zurücksetzen',unknown:'Nicht angegeben',galleryOpen:'Galeriebild öffnen'},
    fr:{plans:'Offre Game Pass',years:'Année de sortie',platforms:'Plateformes',genres:'Genres',modes:'Modes de jeu',playtime:'Durée de jeu',sizes:'Taille d’installation',ratings:'Classification',customize:'Afficher / masquer les filtres',clear:'Effacer la sélection',unknown:'Non renseigné',galleryOpen:'Ouvrir la photo de la galerie'},
    es:{plans:'Plan de Game Pass',years:'Año de lanzamiento',platforms:'Plataformas',genres:'Géneros',modes:'Modos de juego',playtime:'Duración',sizes:'Tamaño de instalación',ratings:'Clasificación por edad',customize:'Mostrar / ocultar filtros',clear:'Borrar selección',unknown:'Sin especificar',galleryOpen:'Abrir imagen de la galería'},
    it:{plans:'Piano Game Pass',years:'Anno di uscita',platforms:'Piattaforme',genres:'Generi',modes:'Modalità di gioco',playtime:'Durata di gioco',sizes:'Dimensione di installazione',ratings:'Classificazione per età',customize:'Mostra / nascondi filtri',clear:'Azzera filtri',unknown:'Non specificato',galleryOpen:'Apri immagine della galleria'},
    nl:{plans:'Game Pass-abonnement',years:'Uitgavejaar',platforms:'Platforms',genres:'Genres',modes:'Spelmodi',playtime:'Speelduur',sizes:'Installatiegrootte',ratings:'Leeftijdsclassificatie',customize:'Filters tonen / verbergen',clear:'Filters wissen',unknown:'Niet vermeld',galleryOpen:'Galerijafbeelding openen'},
    pl:{plans:'Plan Game Pass',years:'Rok wydania',platforms:'Platformy',genres:'Gatunki',modes:'Tryby gry',playtime:'Czas gry',sizes:'Rozmiar instalacji',ratings:'Klasyfikacja wiekowa',customize:'Pokaż / ukryj filtry',clear:'Wyczyść filtry',unknown:'Nie podano',galleryOpen:'Otwórz obraz z galerii'},
    pt:{plans:'Plano Game Pass',years:'Ano de lançamento',platforms:'Plataformas',genres:'Géneros',modes:'Modos de jogo',playtime:'Duração',sizes:'Tamanho da instalação',ratings:'Classificação etária',customize:'Mostrar / ocultar filtros',clear:'Limpar filtros',unknown:'Não indicado',galleryOpen:'Abrir imagem da galeria'}
  };
  const facetCopy = facetText[facetLocale] || facetText.en;
  const facetToken = value => fold(String(value || '').replace(/[™®©]/g, '')).replace(/[^a-z0-9]+/g, ' ').trim().replace(/\s+/g, ' ');
  const facetKeys = {plans:'xf-plan',years:'xf-year',platforms:'xf-platform',genres:'xf-genre',modes:'xf-mode',playtime:'xf-playtime',sizes:'xf-size',ratings:'xf-rating'};
  const readFacetUrl = () => {
    const params = new URLSearchParams(window.location.search || '');
    FACET_GROUPS.forEach(group => { facetState[group] = [...new Set(params.getAll(facetKeys[group]).map(facetToken).filter(Boolean))].slice(0,40); });
  };
  const writeFacetUrl = mode => {
    try {
      const url = new URL(window.location.href);
      FACET_GROUPS.forEach(group => {
        url.searchParams.delete(facetKeys[group]);
        facetState[group].forEach(value => url.searchParams.append(facetKeys[group], value));
      });
      const next = url.pathname + (url.searchParams.toString() ? '?' + url.searchParams.toString() : '') + url.hash;
      if (next !== window.location.pathname + window.location.search + window.location.hash) window.history[(mode || 'replace') + 'State'](window.history.state, '', next);
    } catch (_) {}
  };
  const facetSource = () => filter === 'dlc' ? gamepassDlc : uniquePlanGames;
  const facetSize = game => {
    const bytes = Number(game && game.approximate_size_bytes || 0);
    if (!(bytes > 0)) return 'unknown';
    const gb = bytes / 1000000000;
    return gb < 10 ? 'under10' : gb < 30 ? '10to30' : gb < 60 ? '30to60' : gb < 100 ? '60to100' : 'over100';
  };
  const facetPlaytime = game => { const info = playtimeInfo(game); return info ? info.bucket : 'unknown'; };
  const facetRating = game => {
    const system = facetToken(game && game.content_rating_system || '');
    const rating = facetToken(game && game.content_rating_value || (game && game.content_rating_age != null ? String(game.content_rating_age) + '+' : ''));
    return rating ? system + '|' + rating : 'unknown';
  };
  const facetRatingLabel = game => {
    const system = String(game && game.content_rating_system || '').trim();
    const rating = String(game && game.content_rating_value || (game && game.content_rating_age != null ? String(game.content_rating_age) + '+' : '')).trim();
    return rating ? (system ? system + ' ' + rating : rating) : facetCopy.unknown;
  };
  const facetMatches = game => FACET_GROUPS.every(group => {
    const chosen = facetState[group];
    if (!chosen.length) return true;
    let values = [];
    if (group === 'plans') values = (Array.isArray(game.plans) ? game.plans : []).map(facetToken);
    else if (group === 'years') {
      const year = catalogueReleaseYear(game) || releaseYear(game) || game.year;
      values = year ? [facetToken(year)] : [];
    } else if (group === 'platforms') values = platformsOf(game).map(facetToken);
    else if (group === 'genres') values = genresOf(game).map(facetToken);
    else if (group === 'modes') values = modesOf(game).map(facetToken);
    else if (group === 'playtime') values = [facetToken(facetPlaytime(game))];
    else if (group === 'sizes') values = [facetToken(facetSize(game))];
    else if (group === 'ratings') values = [facetToken(facetRating(game))];
    return values.some(value => chosen.includes(value));
  });
  const loadFacetVisibility = () => {
    try {
      const saved = JSON.parse(localStorage.getItem(facetVisibilityKey) || 'null');
      if (saved && typeof saved === 'object') visibleFacetGroups = new Set(FACET_GROUPS.filter(key => saved[key] !== false));
    } catch (_) {}
  };
  const saveFacetVisibility = () => {
    try { localStorage.setItem(facetVisibilityKey, JSON.stringify(Object.fromEntries(FACET_GROUPS.map(key => [key, visibleFacetGroups.has(key)])))); } catch (_) {}
  };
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
      const planLabels = {essential:'Essential',pc:'PC Game Pass',premium:'Premium',ultimate:'Ultimate',ea_play:'EA Play',ubisoft_classics:'Ubisoft Classics'};
      (Array.isArray(game.plans) ? game.plans : []).forEach(value => add('plans',value,planLabels[value] || value));
      const year = catalogueReleaseYear(game) || releaseYear(game) || game.year;
      if (year) add('years',year,String(year));
      platformsOf(game).forEach(value => add('platforms',value,value));
      genresOf(game).forEach(value => add('genres',value,displayGenre(value)));
      modesOf(game).forEach(value => add('modes',value,localizeCatalogTag(value,'mode') || value));
      const play = facetPlaytime(game);
      const playLabels = {under3:'< 3 h','3to10':'3–10 h','10to20':'10–20 h','20to40':'20–40 h',over40:'> 40 h',unknown:facetCopy.unknown};
      add('playtime',play,playLabels[play] || play);
      const size = facetSize(game);
      const sizeLabels = {under10:'< 10 GB','10to30':'10–30 GB','30to60':'30–60 GB','60to100':'60–100 GB',over100:'> 100 GB',unknown:facetCopy.unknown};
      add('sizes',size,sizeLabels[size] || size);
      add('ratings',facetRating(game),facetRatingLabel(game));
    });
    FACET_GROUPS.forEach(group => { facetOptions[group] = maps[group]; });
    let panel = mobileFilterControls.querySelector('[data-xbox-facet-panel]');
    if (!panel) { panel = document.createElement('div'); panel.className = 'sa-xbox-facet-panel'; panel.dataset.xboxFacetPanel = 'true'; }
    panel.innerHTML = FACET_GROUPS.filter(group => visibleFacetGroups.has(group)).map(group => {
      let entries = [...maps[group].entries()];
      if (group === 'years') entries.sort((a,b) => Number(b[0]) - Number(a[0]));
      else entries.sort((a,b) => b[1].count - a[1].count || a[1].label.localeCompare(b[1].label,facetLocale,{numeric:true,sensitivity:'base'}));
      if (!entries.length) return '';
      const options = entries.map(([value,item]) => '<label class="sa-xbox-facet-option"><input type="checkbox" data-xbox-facet-group="' + group + '" value="' + esc(value) + '"' + (facetState[group].includes(value) ? ' checked' : '') + '><span>' + esc(item.label) + '</span><small>' + item.count + '</small></label>').join('');
      return '<details class="sa-xbox-facet-group"><summary>' + esc(facetCopy[group]) + (facetState[group].length ? ' <b>' + facetState[group].length + '</b>' : '') + '</summary><div class="sa-xbox-facet-options">' + options + '</div></details>';
    }).join('');
    let visibility = mobileFilterControls.querySelector('[data-xbox-facet-visibility]');
    if (!visibility) { visibility = document.createElement('details'); visibility.className = 'sa-xbox-facet-visibility'; visibility.dataset.xboxFacetVisibility = 'true'; }
    visibility.innerHTML = '<summary>' + esc(facetCopy.customize) + '</summary><div class="sa-xbox-facet-visibility-options">' + FACET_GROUPS.map(group => '<label><input type="checkbox" data-xbox-facet-visibility="' + group + '"' + (visibleFacetGroups.has(group) ? ' checked' : '') + '><span>' + esc(facetCopy[group]) + '</span></label>').join('') + '</div>';
    const list = root.querySelector('.sa-xbox-list-filter');
    if (list && list.parentElement !== mobileFilterControls) mobileFilterControls.appendChild(list);
    root.querySelectorAll('[data-xbox-filter="single"],[data-xbox-filter="multi"],[data-xbox-filter="coop"]').forEach(button => { button.hidden = true; });
    if (!visibility.isConnected) mobileFilterControls.appendChild(visibility);
    if (!panel.isConnected) mobileFilterControls.appendChild(panel);
    if (!mobileFilterControls.querySelector('[data-xbox-facet-clear]')) {
      const clear = document.createElement('button');
      clear.type = 'button'; clear.className = 'sa-xbox-facet-clear'; clear.dataset.xboxFacetClear = 'true'; clear.textContent = facetCopy.clear;
      mobileFilterControls.appendChild(clear);
    }
  }
  loadFacetVisibility();
  readFacetUrl();
  if (genre && genre !== 'all') {
    const legacyGenre = facetToken(genre);
    if (legacyGenre && !facetState.genres.includes(legacyGenre)) facetState.genres.push(legacyGenre);
    genre = 'all';
  }
  mobileFilterControls && mobileFilterControls.addEventListener('change', event => {
    const input = event.target;
    if (input.matches('[data-xbox-facet-group]')) {
      const group = input.dataset.xboxFacetGroup;
      const value = facetToken(input.value);
      const selected = new Set(facetState[group]);
      if (input.checked) selected.add(value); else selected.delete(value);
      facetState[group] = [...selected];
      visible = 24; renderFacetPanel(); render(); writeFacetUrl('push');
    } else if (input.matches('[data-xbox-facet-visibility]')) {
      if (input.checked) visibleFacetGroups.add(input.dataset.xboxFacetVisibility);
      else visibleFacetGroups.delete(input.dataset.xboxFacetVisibility);
      saveFacetVisibility(); renderFacetPanel();
    }
  });
  mobileFilterControls && mobileFilterControls.addEventListener('click', event => {
    if (event.target.closest('[data-xbox-facet-clear]')) {
      resetCatalogFilters();
    } else if (event.target.closest('[data-xbox-filter]')) queueMicrotask(renderFacetPanel);
  });

"""
    s = one(s, "  function renderGenres() {\n", helper + "  function renderGenres() {\n", "facet builder")
    s = one(s,
        "  const curatedSectionsVisible = () =>\n    filter === 'all' && genre === 'all' && !(search.value || '').trim() &&",
        "  const curatedSectionsVisible = () =>\n    filter === 'all' && genre === 'all' && FACET_GROUPS.every(group => !facetState[group].length) && !(search.value || '').trim() &&",
        "featured facet state")

    s = one(s,
        "    let output = uniquePlanGames.filter(game => {",
        "    const sourceGames = filter === 'dlc' ? gamepassDlc : uniquePlanGames;\n    let output = sourceGames.filter(game => {\n      if (!facetMatches(game)) return false;",
        "facet filtering")
    s = one(s,
        "    const scopedGames = platformScopedPlanGames();\n    const planTotal = uniquePlanGames.length;",
        "    const scopedGames = filter === 'dlc' ? gamepassDlc : platformScopedPlanGames();\n    const planTotal = (filter === 'dlc' ? gamepassDlc : uniquePlanGames).length;",
        "DLC status denominator")
    s = one(s,
        "      uniquePlanGames = uniqueGamesByIdentity(planGames);\n",
        "      uniquePlanGames = uniqueGamesByIdentity(planGames);\n      gamepassDlc = (Array.isArray(data.gamepass_dlc) ? data.gamepass_dlc : []).filter(game => game && Array.isArray(game.plans) && game.plans.includes(plan)).map(game => ({...game,is_dlc:true,entity_type:'dlc'}));\n      renderFacetPanel();\n",
        "Game Pass DLC load")
    s = one(s, "    const state = readFilterStateFromUrl();\n", "    const state = readFilterStateFromUrl();\n    readFacetUrl();\n    if (genre && genre !== 'all') { const legacyGenre = facetToken(genre); if (legacyGenre && !facetState.genres.includes(legacyGenre)) facetState.genres.push(legacyGenre); }\n    genre = 'all';\n    renderFacetPanel();\n", "facet popstate")
    s = one(s,
        "      ['xq', 'xlist', 'xgenre', 'xsort', 'xplatform', 'xplaytime'].forEach(key => params.delete(key));",
        "      ['xq', 'xlist', 'xgenre', 'xsort', 'xplatform', 'xplaytime', 'xf-plan', 'xf-year', 'xf-platform', 'xf-genre', 'xf-mode', 'xf-playtime', 'xf-size', 'xf-rating'].forEach(key => params.delete(key));",
        "facet URL clearing")
    s = one(s,
        "      if (durationFilter && durationFilter.value !== 'all') params.set('xplaytime', durationFilter.value);\n",
        "      if (durationFilter && durationFilter.value !== 'all') params.set('xplaytime', durationFilter.value);\n      FACET_GROUPS.forEach(group => facetState[group].forEach(value => params.append(({plans:'xf-plan',years:'xf-year',platforms:'xf-platform',genres:'xf-genre',modes:'xf-mode',playtime:'xf-playtime',sizes:'xf-size',ratings:'xf-rating'})[group],value)));\n",
        "facet URL writes")
    s = one(s,
        "    filter = 'all';\n    if (durationFilter) durationFilter.value = 'all';",
        "    filter = 'all';\n    FACET_GROUPS.forEach(group => { facetState[group] = []; });\n    if (durationFilter) durationFilter.value = 'all';",
        "facet reset")
    s = one(s,
        "    visible = 24;\n    render();\n    writeFilterStateToUrl('push');\n    closeMobileFilters();\n    search.focus();",
        "    visible = 24;\n    renderFacetPanel();\n    render();\n    writeFilterStateToUrl('push');\n    closeMobileFilters();\n    search.focus();",
        "facet reset UI")
    s = one(s,
        "    activeFiltersNode.replaceChildren();\n",
        "    FACET_GROUPS.forEach(group => facetState[group].forEach(value => active.push({label:facetCopy[group],value:(facetOptions[group].get(value) || {}).label || value,group:group,token:value})));\n    activeFiltersNode.replaceChildren();\n",
        "facet active labels")
    s = one(s,
        "      const chip = document.createElement('span');\n      chip.className = 'sa-xbox-active-filter-chip';\n      chip.textContent = item.value ? `${item.label}: ${item.value}` : item.label;\n      activeFiltersNode.appendChild(chip);",
        "      const chip = document.createElement(item.group ? 'button' : 'span');\n      chip.className = 'sa-xbox-active-filter-chip';\n      chip.textContent = item.value ? item.label + ': ' + item.value + (item.group ? ' ×' : '') : item.label;\n      if (item.group) { chip.type = 'button'; chip.dataset.xboxFacetRemove = item.group; chip.dataset.xboxFacetValue = item.token; }\n      activeFiltersNode.appendChild(chip);",
        "facet active chip buttons")
    s = one(s,
        "  function renderGenres() {\n",
        "  root.addEventListener('click', event => {\n    const chip = event.target.closest('[data-xbox-facet-remove]');\n    if (!chip) return;\n    const group = chip.dataset.xboxFacetRemove, value = chip.dataset.xboxFacetValue;\n    if (!FACET_GROUPS.includes(group)) return;\n    facetState[group] = facetState[group].filter(item => item !== value);\n    visible = 24; renderFacetPanel(); render(); writeFacetUrl('push');\n  });\n\n  const dismissMobileFilters = () => {\n    if (mobileFilterControls && mobileFilterControls.classList.contains('is-open')) closeMobileFilters();\n  };\n  document.addEventListener('keydown', event => {\n    if (event.key !== 'Escape' || !mobileFilterControls || !mobileFilterControls.classList.contains('is-open')) return;\n    event.preventDefault();\n    dismissMobileFilters();\n    mobileFiltersToggle && mobileFiltersToggle.focus();\n  });\n  document.addEventListener('click', event => {\n    const target = event.target instanceof Element ? event.target : null;\n    if (!target || !mobileFilterControls || !mobileFilterControls.classList.contains('is-open')) return;\n    if (mobileFilterControls.contains(target) || (mobileFiltersToggle && mobileFiltersToggle.contains(target))) return;\n    dismissMobileFilters();\n  }, true);\n\n  function renderGenres() {\n",
        "facet chip removal handler and mobile dismiss")

    # Microsoft is the only artwork source, including regional landing shelves.
    cover_start = s.find("  function gameCoverUrl(game) {")
    cover_end = s.find("\n\n  function imageMarkup(game) {", cover_start)
    if cover_start < 0 or cover_end < 0:
        raise RuntimeError("Cannot locate the core cover URL renderer.")
    api_cover = """  function gameCoverUrl(game) {
    const candidates = [
      game && game.cover_url,
      game && game.image_hero_url,
      game && game.image_titled_hero_url
    ].map(value => String(value || '').trim());
    return candidates.find(value => /^https:\\/\\//i.test(value)) || '';
  }"""
    s = s[:cover_start] + api_cover + s[cover_end:]

    regional_start = s.find("  const regionalCleanCoverByName = new Map([")
    regional_fn = s.find("  function regionalCoverUrl(game) {", regional_start)
    regional_end = s.find("\n  function regionalPartnerLogo(name) {", regional_fn)
    if regional_start < 0 or regional_fn < 0 or regional_end < 0:
        raise RuntimeError("Cannot locate the legacy hand-curated regional cover map.")
    regional_cover = """  function regionalCoverUrl(game) {
    const cover = String(game && game.cover_url || '').trim();
    return /^https:\\/\\//i.test(cover) ? cover : '';
  }"""
    s = s[:regional_start] + regional_cover + s[regional_end:]

    media_start = s.find("  function gameMediaMarkup(game) {")
    media_end = s.find("  function openGame(game, trigger = null) {", media_start)
    if media_start < 0 or media_end < 0:
        raise RuntimeError("Cannot locate Microsoft media modal renderer.")
    media = r"""  function gameMediaMarkup(game) {
    const images = [], seenImages = new Set();
    const addImage = (value, label) => {
      const raw = value && typeof value === 'object' ? (value.url || value.URL || value.URI) : value;
      const url = safeGameMediaUrl(raw);
      if (!url || seenImages.has(url)) return;
      seenImages.add(url);
      images.push({url:url,label:label || game.name || ''});
    };
    addImage(game.image_hero_url, game.name);
    addImage(game.image_titled_hero_url, game.name);
    (Array.isArray(game.images) ? game.images : []).forEach(item => {
      const kind = String(item && (item.kind || item.type || item.ImageType || item.image_type) || '').toLowerCase();
      if (item && !['poster','tile','image_poster','image_tile'].includes(kind)) addImage(item.url || item.URL || item.URI, item.kind || item.type || game.name);
    });
    (Array.isArray(game.screenshot_urls) ? game.screenshot_urls : []).forEach(url => addImage(url, game.name));
    const galleryItems = images.slice(0,10);
    const gallery = galleryItems.length
      ? '<section class="sa-xbox-media-gallery"><div class="sa-xbox-media-gallery-grid">' + galleryItems.map((item,index) =>
          '<button type="button" class="sa-xbox-media-gallery-item" data-xbox-gallery-open="' + index + '" aria-label="' + esc(facetCopy.galleryOpen + ' ' + (index + 1)) + '"><img loading="lazy" src="' + esc(item.url) + '" alt="' + esc(item.label) + '"></button>'
        ).join('') + '</div><div class="sa-xbox-gallery-lightbox" data-xbox-gallery-lightbox hidden aria-hidden="true" role="dialog" aria-modal="true" aria-label="' + esc(game.name || 'Game gallery') + '"><button type="button" data-xbox-gallery-close class="sa-xbox-gallery-lightbox-close" aria-label="Close">×</button><button type="button" data-xbox-gallery-prev class="sa-xbox-gallery-lightbox-nav" aria-label="Previous">‹</button><figure><img data-xbox-gallery-lightbox-image alt=""><figcaption data-xbox-gallery-lightbox-caption></figcaption></figure><button type="button" data-xbox-gallery-next class="sa-xbox-gallery-lightbox-nav" aria-label="Next">›</button></div></section>'
      : '';
    const trailers = Array.isArray(game.trailers) ? game.trailers : [];
    const videos = [], seenVideos = new Set();
    trailers.forEach(item => {
      if (!item || typeof item !== 'object') return;
      const url = safeGameMediaUrl(item.url || item.URL || item.URI);
      if (!url || seenVideos.has(url)) return;
      seenVideos.add(url);
      const label = String(item.title || item.type || 'Trailer').slice(0,120);
      const id = youtubeVideoId(url);
      if (id && /^[A-Za-z0-9_-]{6,}$/.test(id)) {
        videos.push('<div class="sa-xbox-media-video"><h3>' + esc(label) + '</h3><iframe loading="lazy" src="https://www.youtube-nocookie.com/embed/' + encodeURIComponent(id) + '" title="' + esc(game.name) + ' – ' + esc(label) + '" referrerpolicy="strict-origin-when-cross-origin" allow="accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture; web-share" allowfullscreen></iframe></div>');
      } else if (/\.m3u8(?:$|[?#])/i.test(url)) {
        const poster = safeGameMediaUrl(item.thumbnail_url || item.PreviewImageURL);
        videos.push('<div class="sa-xbox-media-video"><h3>' + esc(label) + '</h3><video controls preload="none" playsinline data-xbox-hls-src="' + esc(url) + '"' + (poster ? ' poster="' + esc(poster) + '"' : '') + '></video><p class="sa-xbox-media-link"><a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">Open trailer stream</a></p>' + (item.dash_url ? '<p class="sa-xbox-media-link"><a href="' + esc(safeGameMediaUrl(item.dash_url)) + '" target="_blank" rel="noopener noreferrer">Open DASH stream</a></p>' : '') + '</div>');
      } else if (/\.(mp4|webm|ogg)(?:$|[?#])/i.test(url)) {
        videos.push('<div class="sa-xbox-media-video"><h3>' + esc(label) + '</h3><video controls preload="metadata" playsinline src="' + esc(url) + '"></video></div>');
      } else {
        videos.push('<p class="sa-xbox-media-link"><a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(label) + '</a></p>');
      }
    });
    return gallery + (videos.length ? '<section class="sa-xbox-media-section sa-xbox-media-videos">' + videos.join('') + '</section>' : '');
  }

"""
    s = s[:media_start] + media + s[media_end:]

    size_helper = """  function formatMicrosoftSize(value) {
    const bytes = Number(value || 0);
    if (!(bytes > 0)) return '';
    const gb = bytes / 1000000000;
    return gb >= 1 ? gb.toFixed(gb >= 10 ? 0 : 1) + ' GB' : (bytes / 1000000).toFixed(0) + ' MB';
  }
  function microsoftRatingLabel(game) {
    const system = String(game && game.content_rating_system || '').trim();
    const rating = String(game && (game.content_rating_value || (game.content_rating_age != null ? String(game.content_rating_age) + '+' : '')) || '').trim();
    return rating ? (system ? system + ' ' + rating : rating) : '';
  }
  function safeXboxStoreUrl(value) {
    const url = String(value || '').trim();
    return /^https:\/\/www\\.xbox\\.com\//i.test(url) ? url : '';
  }
  function baseGameMarkup(game) {
    const name = String(game && game.base_game_name || '').trim();
    if (!name) return '';
    const safeUrl = safeXboxStoreUrl(game && game.base_game_url);
    const value = safeUrl
      ? '<a href="' + esc(safeUrl) + '" target="_blank" rel="noopener noreferrer">' + esc(name) + '</a>'
      : esc(name);
    return '<div class="sa-xbox-detail-row"><span>' + esc(label('Base game','Pagrindinis žaidimas')) + '</span><strong>' + value + '</strong></div>';
  }
  function relatedGameMarkup(game) {
    const items = Array.isArray(game && game.related_games) ? game.related_games : [];
    const links = items.map(item => {
      const name = String(item && item.name || '').trim();
      if (!name) return '';
      const url = safeXboxStoreUrl(item && item.url);
      return url
        ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(name) + '</a>'
        : esc(name);
    }).filter(Boolean);
    return links.length
      ? '<div class="sa-xbox-detail-row"><span>' + esc(label('Related games','Susiję žaidimai')) + '</span><strong>' + links.join(' · ') + '</strong></div>'
      : '';
  }
  function relatedDlcMarkup(game) {
    if (!game || game.is_dlc === true || game.entity_type === 'dlc') return '';
    const ids = [game.product_id].concat(Array.isArray(game.source_product_ids) ? game.source_product_ids : [])
      .map(value => String(value || '').trim().toUpperCase()).filter(Boolean);
    if (!ids.length) return '';
    const related = gamepassDlc.filter(item =>
      item && item.base_game_product_id && ids.includes(String(item.base_game_product_id).trim().toUpperCase())
    );
    const links = related.map(item => {
      const name = String(item.name || '').trim();
      if (!name) return '';
      const destination = String(item.url || item.name || '').trim();
      return '<a href="' + esc(safeXboxStoreUrl(item.url) || '#') + '" data-xbox-open="' + esc(destination) + '">' + esc(name) + '</a>';
    }).filter(Boolean);
    return links.length
      ? '<div class="sa-xbox-detail-row"><span>' + esc(label('Available DLC','Papildomas turinys')) + '</span><strong>' + links.join(' · ') + '</strong></div>'
      : '';
  }
  const MICROSOFT_HLS_JS = 'https://cdn.jsdelivr.net/npm/hls.js@1.7.5/dist/hls.min.js';
  let microsoftHlsLibraryPromise = null;
  function loadMicrosoftHlsLibrary() {
    if (window.Hls) return Promise.resolve(window.Hls);
    if (!microsoftHlsLibraryPromise) {
      microsoftHlsLibraryPromise = new Promise(resolve => {
        const script = document.createElement('script');
        script.src = MICROSOFT_HLS_JS;
        script.async = true;
        script.crossOrigin = 'anonymous';
        script.onload = () => resolve(window.Hls || null);
        script.onerror = () => resolve(null);
        document.head.appendChild(script);
      });
    }
    return microsoftHlsLibraryPromise;
  }
  async function initializeMicrosoftHlsPlayers(container) {
    if (!container) return;
    const videos = Array.from(container.querySelectorAll('video[data-xbox-hls-src]:not([data-xbox-hls-ready])'));
    for (const video of videos) {
      const source = safeGameMediaUrl(video.dataset.xboxHlsSrc);
      if (!source) continue;
      video.dataset.xboxHlsReady = 'true';
      // Safari/iOS has native HLS support. Other browsers use HLS.js; explicit
      // stream links remain available if the library cannot be loaded.
      if (video.canPlayType('application/vnd.apple.mpegurl')) {
        video.src = source;
        continue;
      }
      const HlsClient = await loadMicrosoftHlsLibrary();
      if (HlsClient && HlsClient.isSupported()) {
        const player = new HlsClient({enableWorker:true});
        player.loadSource(source);
        player.attachMedia(video);
        video._subliHlsPlayer = player;
      } else {
        video.dataset.xboxHlsReady = 'unsupported';
      }
    }
  }

"""
    s = one(s, "  function openGame(game, trigger = null) {\n", size_helper + "  function openGame(game, trigger = null) {\n", "modal metadata helpers")
    s = one(s,
        "      playtimeMarkup +\n      mediaMarkup +",
        "      playtimeMarkup +\n      mediaMarkup +\n      detailRow(label('Install size','Žaidimo dydis'), formatMicrosoftSize(game.approximate_size_bytes)) +\n      detailRow(label('Age rating','Amžiaus reitingas'), microsoftRatingLabel(game)) +\n      baseGameMarkup(game) +\n      relatedGameMarkup(game) +\n      relatedDlcMarkup(game) +",
        "modal size rating base game")
    gallery_events = """  let activeGalleryIndex = 0;
  root.addEventListener('error', event => {
    const image = event.target;
    if (!image || image.tagName !== 'IMG') return;
    const cardTile = image.closest('.sa-xbox-card-media-thumb');
    if (cardTile) {
      // Keep the video play tile when its preview image fails; remove only
      // the broken still-image tile so the card never shows an empty box.
      if (cardTile.classList.contains('sa-xbox-card-media-thumb--video')) {
        image.remove();
      } else {
        const cardMedia = cardTile.closest('.sa-xbox-card-media');
        cardTile.remove();
        if (cardMedia && !cardMedia.querySelector('.sa-xbox-card-media-thumb')) cardMedia.remove();
      }
      return;
    }
    const tile = image.closest('.sa-xbox-media-gallery-item');
    if (!tile) return;
    const gallery = tile.closest('.sa-xbox-media-gallery');
    tile.remove();
    if (gallery && !gallery.querySelector('.sa-xbox-media-gallery-item')) gallery.remove();
  }, true);
  root.addEventListener('click', event => {
    const button = event.target.closest('[data-xbox-gallery-open]');
    const dialog = root.querySelector('[data-xbox-gallery-lightbox]');
    const close = event.target.closest('[data-xbox-gallery-close]');
    const previous = event.target.closest('[data-xbox-gallery-prev]');
    const next = event.target.closest('[data-xbox-gallery-next]');
    const items = dialog ? Array.from(dialog.parentElement.querySelectorAll('[data-xbox-gallery-open]')) : [];
    const show = index => {
      if (!items.length || !dialog) return;
      activeGalleryIndex = (index + items.length) % items.length;
      const image = items[activeGalleryIndex].querySelector('img');
      const target = dialog.querySelector('[data-xbox-gallery-lightbox-image]');
      if (image && target) { target.src = image.currentSrc || image.src; target.alt = image.alt || ''; }
      const caption = dialog.querySelector('[data-xbox-gallery-lightbox-caption]');
      if (caption) caption.textContent = (activeGalleryIndex + 1) + ' / ' + items.length;
    };
    if (button) {
      event.preventDefault(); event.stopPropagation(); show(Number(button.dataset.xboxGalleryOpen) || 0);
      if (dialog) { dialog.hidden = false; dialog.setAttribute('aria-hidden','false'); dialog.querySelector('[data-xbox-gallery-close]')?.focus(); }
    } else if (close || (dialog && event.target === dialog)) {
      if (dialog) { dialog.hidden = true; dialog.setAttribute('aria-hidden','true'); }
      items[activeGalleryIndex]?.focus();
    } else if (previous) show(activeGalleryIndex - 1);
    else if (next) show(activeGalleryIndex + 1);
  });
  document.addEventListener('keydown', event => {
    const dialog = root.querySelector('[data-xbox-gallery-lightbox]');
    if (!dialog || dialog.hidden) return;
    if (event.key === 'Escape') {
      dialog.hidden = true; dialog.setAttribute('aria-hidden','true');
      root.querySelector('[data-xbox-gallery-open="' + activeGalleryIndex + '"]')?.focus();
    }
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      const items = Array.from(dialog.parentElement.querySelectorAll('[data-xbox-gallery-open]'));
      if (!items.length) return;
      event.preventDefault();
      activeGalleryIndex = (activeGalleryIndex + (event.key === 'ArrowRight' ? 1 : -1) + items.length) % items.length;
      const image = items[activeGalleryIndex].querySelector('img');
      const target = dialog.querySelector('[data-xbox-gallery-lightbox-image]');
      if (image && target) { target.src = image.currentSrc || image.src; target.alt = image.alt || ''; }
      const caption = dialog.querySelector('[data-xbox-gallery-lightbox-caption]');
      if (caption) caption.textContent = (activeGalleryIndex + 1) + ' / ' + items.length;
    }
  });

"""
    anchor = "  root.addEventListener('click', event => {\n    const open = event.target.closest('[data-xbox-open]');"
    s = one(s, anchor, gallery_events + anchor, "gallery event handlers")
    old_open = "      let game = games.find(item => item.url === open.dataset.xboxOpen || item.name === open.dataset.xboxOpen);"
    new_open = "      let game = games.find(item => item.url === open.dataset.xboxOpen || item.name === open.dataset.xboxOpen) || gamepassDlc.find(item => item.url === open.dataset.xboxOpen || item.name === open.dataset.xboxOpen);"
    s = one(s, old_open, new_open, "DLC modal lookup")
    s = one(s,
        "      if (game) openGame(game, open);\n",
        "      if (game) {\n        openGame(game, open);\n        initializeMicrosoftHlsPlayers(modal);\n      }\n",
        "initialize HLS players after modal opens")
    s = one(s,
        "  function card(game) {\n",
        r"""  function cardMediaPreviewMarkup(game) {
    const labels = {
      lt:{photos:'Nuotraukos',video:'Video'},
      en:{photos:'Photos',video:'Video'},
      de:{photos:'Bilder',video:'Video'},
      fr:{photos:'Photos',video:'Vidéo'},
      es:{photos:'Fotos',video:'Vídeo'},
      it:{photos:'Foto',video:'Video'},
      nl:{photos:'Afbeeldingen',video:'Video'},
      pl:{photos:'Zdjęcia',video:'Wideo'},
      pt:{photos:'Fotografias',video:'Vídeo'}
    }[facetLocale] || {photos:'Photos',video:'Video'};
    const photos = [], seen = new Set([gameCoverUrl(game)]);
    const addPhoto = value => {
      const raw = value && typeof value === 'object' ? (value.url || value.URL || value.URI) : value;
      const url = safeGameMediaUrl(raw);
      if (!url || seen.has(url)) return;
      seen.add(url);
      photos.push(url);
    };
    (Array.isArray(game && game.screenshot_urls) ? game.screenshot_urls : []).forEach(addPhoto);
    if (photos.length < 2) {
      (Array.isArray(game && game.images) ? game.images : []).forEach(item => {
        const kind = String(item && (item.kind || item.type || item.ImageType || item.image_type) || '').toLowerCase();
        if (!/(poster|tile|cover)/.test(kind)) addPhoto(item);
      });
    }
    const trailers = (Array.isArray(game && game.trailers) ? game.trailers : [])
      .filter(item => item && safeGameMediaUrl(item.url));
    const photoTiles = photos.slice(0,2).map((url,index) =>
      '<span class="sa-xbox-card-media-thumb" data-xbox-card-photo><img loading="lazy" decoding="async" src="' +
      esc(url) + '" alt="' + esc((game.name || '') + ' ' + labels.photos + ' ' + (index + 1)) + '"></span>'
    ).join('');
    const video = trailers[0];
    const videoThumb = video ? safeGameMediaUrl(video.thumbnail_url || video.PreviewImageURL || video.PreviewImageUrl) : '';
    const videoTile = video
      ? '<span class="sa-xbox-card-media-thumb sa-xbox-card-media-thumb--video" data-xbox-card-video>' +
        (videoThumb ? '<img loading="lazy" decoding="async" src="' + esc(videoThumb) + '" alt="' + esc((game.name || '') + ' ' + labels.video) + '">' : '') +
        '<span class="sa-xbox-card-video-play" aria-hidden="true">▶</span><span class="sa-xbox-card-video-label">' + esc(labels.video) + '</span></span>'
      : '';
    if (!photoTiles && !videoTile) return '';
    return '<div class="sa-xbox-card-media" data-xbox-card-media data-xbox-card-photo-count="' +
      photos.length + '" data-xbox-card-video-count="' + trailers.length + '"><div class="sa-xbox-card-media-strip">' +
      photoTiles + videoTile + '</div></div>';
  }

  function cardFactsMarkup(game) {
    const size = formatMicrosoftSize(game && game.approximate_size_bytes);
    const rating = microsoftRatingLabel(game);
    const age = game && game.content_rating_age !== null && game.content_rating_age !== undefined &&
      String(game.content_rating_age).trim() !== '' && Number.isFinite(Number(game.content_rating_age))
      ? String(Math.max(0, Math.round(Number(game.content_rating_age)))) + '+'
      : '';
    const ratingValue = [rating, age && !new RegExp('(^|\\D)' + age.replace('+','\\+') + '($|\\D)').test(rating) ? age : ''].filter(Boolean).join(' · ');
    const labels = {
      lt:{size:'Dydis',age:'Amžius'},
      en:{size:'Size',age:'Age'},
      de:{size:'Größe',age:'Alter'},
      fr:{size:'Taille',age:'Âge'},
      es:{size:'Tamaño',age:'Edad'},
      it:{size:'Dimensione',age:'Età'},
      nl:{size:'Grootte',age:'Leeftijd'},
      pl:{size:'Rozmiar',age:'Wiek'},
      pt:{size:'Tamanho',age:'Idade'}
    }[facetLocale] || {size:'Size',age:'Age'};
    if (!size && !ratingValue) return '';
    return '<div class="sa-xbox-card-facts" data-xbox-card-facts>' +
      (size ? '<span class="sa-xbox-card-fact sa-xbox-card-fact--size" data-xbox-card-fact-size><small>' + esc(labels.size) +
        '</small><strong>' + esc(size) + '</strong></span>' : '') +
      (ratingValue ? '<span class="sa-xbox-card-fact sa-xbox-card-fact--rating" data-xbox-card-fact-rating><small>' + esc(labels.age) +
        '</small><strong>' + esc(ratingValue) + '</strong></span>' : '') +
      '</div>';
  }

  function card(game) {
""",
        "Microsoft media and facts on game cards")
    cover_body = """      <div class="sa-xbox-game-cover">${imageMarkup(game)}${badgesMarkup(game)}</div>
        <div class="sa-xbox-game-body">"""
    cover_body_replacement = """      <div class="sa-xbox-game-cover">${imageMarkup(game)}${badgesMarkup(game)}</div>
        ${cardMediaPreviewMarkup(game)}
        <div class="sa-xbox-game-body">"""
    if s.count(cover_body) != 2:
        raise RuntimeError("Expected card/miniCard cover anchors to occur exactly twice.")
    s = s.replace(cover_body, cover_body_replacement)

    year_description = """          <div class="sa-xbox-game-year">${catalogueReleaseYear(game) ? esc(catalogueReleaseYear(game)) : ''}</div>
          ${localizedCardDescriptionMarkup(game)}"""
    year_description_replacement = """          <div class="sa-xbox-game-year">${catalogueReleaseYear(game) ? esc(catalogueReleaseYear(game)) : ''}</div>
          ${cardFactsMarkup(game)}
          ${localizedCardDescriptionMarkup(game)}"""
    if s.count(year_description) != 2:
        raise RuntimeError("Expected card/miniCard year anchors to occur exactly twice.")
    s = s.replace(year_description, year_description_replacement)

    return clean_catalogue_runtime(strip_legacy_cover_sources(s))


def patch_styles(css: str) -> str:
    marker = "/* Microsoft media gallery and compact advanced filters */"
    additions = """
/* Microsoft media gallery and compact advanced filters */
.sa-xbox-essential-page .sa-xbox-essential-toolbar{position:relative;align-items:center}
.sa-xbox-essential-page .sa-xbox-mobile-filter-toggle{display:inline-flex!important;align-items:center;gap:8px;cursor:pointer}
.sa-xbox-essential-page .sa-xbox-essential-controls{display:none;position:absolute;z-index:90;top:calc(100% + 10px);right:0;width:min(680px,calc(100vw - 32px));max-height:min(78vh,720px);overflow:auto;padding:18px;border:1px solid rgba(255,255,255,.12);border-radius:18px;background:#111720;box-shadow:0 24px 70px rgba(0,0,0,.5);grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.sa-xbox-essential-page .sa-xbox-essential-controls.is-open{display:grid}
.sa-xbox-essential-page .sa-xbox-essential-controls .sa-xbox-platform-control,.sa-xbox-essential-page .sa-xbox-essential-controls .sa-xbox-duration-control{display:none!important}
.sa-xbox-essential-page .sa-xbox-list-filter{display:flex;flex-wrap:wrap;gap:8px;grid-column:1/-1}
.sa-xbox-essential-page .sa-xbox-list-filter .sa-xbox-filter-label{width:100%;font-size:11px;opacity:.65}
.sa-xbox-essential-page .sa-xbox-list-filter .sa-xbox-filter{font-size:12px;padding:8px 11px}
.sa-xbox-essential-page .sa-xbox-facet-panel{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;grid-column:1/-1}
.sa-xbox-essential-page .sa-xbox-facet-group{min-width:0;border:1px solid rgba(255,255,255,.1);border-radius:12px;background:rgba(255,255,255,.025)}
.sa-xbox-essential-page .sa-xbox-facet-group>summary,.sa-xbox-essential-page .sa-xbox-facet-visibility>summary{display:flex;justify-content:space-between;align-items:center;padding:11px 12px;cursor:pointer;font-size:12px;font-weight:700;list-style:none}
.sa-xbox-essential-page .sa-xbox-facet-group>summary::-webkit-details-marker,.sa-xbox-essential-page .sa-xbox-facet-visibility>summary::-webkit-details-marker{display:none}
.sa-xbox-essential-page .sa-xbox-facet-options{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px;padding:4px 10px 11px;max-height:210px;overflow:auto}
.sa-xbox-essential-page .sa-xbox-facet-option,.sa-xbox-essential-page .sa-xbox-facet-visibility-options label{display:flex;align-items:center;gap:7px;min-width:0;padding:5px 3px;font-size:12px;cursor:pointer}
.sa-xbox-essential-page .sa-xbox-facet-option span{overflow:hidden;text-overflow:ellipsis}
.sa-xbox-essential-page .sa-xbox-facet-option small{margin-left:auto;opacity:.55;font-variant-numeric:tabular-nums}
.sa-xbox-essential-page .sa-xbox-facet-option input,.sa-xbox-essential-page .sa-xbox-facet-visibility-options input{accent-color:#74d7b3;flex:0 0 auto}
.sa-xbox-essential-page .sa-xbox-facet-visibility{grid-column:1/-1;border-top:1px solid rgba(255,255,255,.1);padding-top:7px}
.sa-xbox-essential-page .sa-xbox-facet-visibility-options{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;padding:6px 10px}
.sa-xbox-essential-page .sa-xbox-facet-clear{grid-column:1/-1;justify-self:start;border:1px solid rgba(255,255,255,.14);border-radius:10px;padding:8px 12px;background:transparent;color:inherit;font-size:12px;cursor:pointer}
.sa-xbox-essential-page .sa-xbox-genres{display:none!important}
.sa-xbox-essential-page .sa-xbox-media-gallery{margin:18px 0}
.sa-xbox-essential-page .sa-xbox-media-gallery-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.sa-xbox-essential-page .sa-xbox-media-gallery-item{display:block;overflow:hidden;padding:0;border:1px solid rgba(255,255,255,.12);border-radius:12px;background:#0b1118;cursor:zoom-in;aspect-ratio:16/9}
.sa-xbox-essential-page .sa-xbox-media-gallery-item img{width:100%;height:100%;object-fit:cover;display:block;transition:transform .25s ease}
.sa-xbox-essential-page .sa-xbox-media-gallery-item:hover img{transform:scale(1.05)}
.sa-xbox-essential-page .sa-xbox-gallery-lightbox[hidden]{display:none}
.sa-xbox-essential-page .sa-xbox-gallery-lightbox{position:fixed;inset:0;z-index:9999;display:grid;grid-template-columns:52px minmax(0,1fr) 52px;align-items:center;justify-items:center;gap:10px;padding:36px;background:rgba(2,7,12,.94);backdrop-filter:blur(16px)}
.sa-xbox-essential-page .sa-xbox-gallery-lightbox figure{grid-column:2;margin:0;max-width:min(1100px,80vw);text-align:center}
.sa-xbox-essential-page .sa-xbox-gallery-lightbox figure img{display:block;max-width:min(80vw,1100px);max-height:78vh;object-fit:contain}
.sa-xbox-essential-page .sa-xbox-gallery-lightbox figure figcaption{padding:9px;color:#c5d0dc;font-size:12px}
.sa-xbox-essential-page .sa-xbox-gallery-lightbox-close{position:absolute;top:20px;right:24px;width:42px;height:42px;border:1px solid rgba(255,255,255,.24);border-radius:50%;background:#17212b;color:white;font-size:26px;cursor:pointer}
.sa-xbox-essential-page .sa-xbox-gallery-lightbox-nav{width:44px;height:44px;border:1px solid rgba(255,255,255,.2);border-radius:50%;background:#17212b;color:white;font-size:28px;cursor:pointer}
.sa-xbox-essential-page .sa-xbox-media-video iframe,.sa-xbox-essential-page .sa-xbox-media-video video{display:block;width:100%;aspect-ratio:16/9;border:0;border-radius:14px;background:#05080c}
@media(max-width:700px){
 .sa-xbox-essential-page .sa-xbox-essential-controls{position:fixed;top:auto;right:12px;bottom:12px;left:12px;width:auto;max-height:min(64vh,520px);padding:12px;border-radius:18px;grid-template-columns:1fr;overscroll-behavior:contain}
 .sa-xbox-essential-page .sa-xbox-facet-panel{grid-template-columns:1fr}
 .sa-xbox-essential-page .sa-xbox-facet-options{grid-template-columns:repeat(2,minmax(0,1fr))}
 .sa-xbox-essential-page .sa-xbox-facet-visibility-options{grid-template-columns:repeat(2,minmax(0,1fr))}
 .sa-xbox-essential-page .sa-xbox-media-gallery-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
 .sa-xbox-essential-page .sa-xbox-gallery-lightbox{grid-template-columns:36px minmax(0,1fr) 36px;padding:8px}
 .sa-xbox-essential-page .sa-xbox-gallery-lightbox figure img{max-width:calc(100vw - 96px);max-height:76vh}
}
@media(prefers-reduced-motion:reduce){.sa-xbox-essential-page .sa-xbox-media-gallery-item img{transition:none!important}}
"""
    if marker not in css:
        css = css.rstrip() + "\n" + additions + "\n"

    detail_marker = "/* SUBLI_MOBILE_MODAL_DETAILS_V1 */"
    if detail_marker not in css:
        detail_improvements = """
/* SUBLI_MOBILE_MODAL_DETAILS_V1 */
/* Keep the modal profile heading and game-information title visually distinct. */
.sa-xbox-essential-page .sa-xbox-details-heading{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 12px;margin:18px 0 14px;line-height:1.35}
.sa-xbox-essential-page .sa-xbox-details-heading>span{display:block;font-size:10px;font-weight:700;letter-spacing:.13em;opacity:.68}
.sa-xbox-essential-page .sa-xbox-details-heading>strong{display:block;font-size:16px;line-height:1.35}
/* Explicit SVG strokes prevent the clock icon from rendering as a filled black disc. */
.sa-xbox-essential-page .sa-xbox-playtime{display:grid;grid-template-columns:44px minmax(0,1fr);align-items:center;gap:12px;padding:14px 16px}
.sa-xbox-essential-page .sa-xbox-playtime-icon{display:grid;place-items:center;width:44px;height:44px;min-width:44px;flex:0 0 44px;border-radius:50%;color:#83d9b8;background:rgba(131,217,184,.12)}
.sa-xbox-essential-page .sa-xbox-playtime-icon svg{display:block;width:40px;height:40px;overflow:visible}
.sa-xbox-essential-page .sa-xbox-clock-track{fill:none!important;stroke:rgba(255,255,255,.2)!important;stroke-width:4!important}
.sa-xbox-essential-page .sa-xbox-clock-progress{fill:none!important;stroke:currentColor!important;stroke-width:4!important;stroke-linecap:round!important;stroke-dasharray:112 151!important;transform:rotate(-90deg);transform-origin:32px 32px}
.sa-xbox-essential-page .sa-xbox-clock-hands{fill:none!important;stroke:currentColor!important;stroke-width:4!important;stroke-linecap:round!important;stroke-linejoin:round!important}
.sa-xbox-essential-page .sa-xbox-clock-pin{fill:currentColor!important;stroke:none!important}
.sa-xbox-essential-page .sa-xbox-playtime-copy{display:grid;gap:3px;min-width:0}
.sa-xbox-essential-page .sa-xbox-playtime-kicker{font-size:10px;line-height:1.35;letter-spacing:.1em;opacity:.7}
.sa-xbox-essential-page .sa-xbox-playtime-copy small{font-size:12px;line-height:1.4;opacity:.78}
.sa-xbox-essential-page .sa-xbox-playtime-copy strong{font-size:18px;line-height:1.25}
@media(max-width:700px){
 .sa-xbox-essential-page .sa-xbox-details-heading{gap:4px 10px;margin:16px 0 12px}
 .sa-xbox-essential-page .sa-xbox-details-heading>span{font-size:9px}
 .sa-xbox-essential-page .sa-xbox-details-heading>strong{font-size:14px}
 .sa-xbox-essential-page .sa-xbox-playtime{grid-template-columns:40px minmax(0,1fr);gap:10px;padding:12px}
 .sa-xbox-essential-page .sa-xbox-playtime-icon{width:40px;height:40px;min-width:40px}
 .sa-xbox-essential-page .sa-xbox-playtime-icon svg{width:36px;height:36px}
}
"""
        css = css.rstrip() + "\n" + detail_improvements + "\n"

    card_marker = "SUBLI_CARD_MICROSOFT_MEDIA_FACTS_V1"
    if card_marker not in css:
        card_improvements = """
/* SUBLI_CARD_MICROSOFT_MEDIA_FACTS_V1 — one filter surface + API media on cards. */
.sa-xbox-essential-page .sa-xbox-essential-controls label:has([data-xbox-platform-filter]),
.sa-xbox-essential-page .sa-xbox-essential-controls label:has([data-xbox-duration-filter]),
.sa-xbox-essential-page .sa-xbox-essential-controls .sa-xbox-platform-control,
.sa-xbox-essential-page .sa-xbox-essential-controls .sa-xbox-duration-control{display:none!important}
.sa-xbox-essential-page .sa-xbox-game-card .sa-xbox-card-media,
.sa-xbox-essential-page .sa-xbox-feature-card .sa-xbox-card-media{display:block;min-width:0;padding:7px 10px 0;background:transparent}
.sa-xbox-essential-page .sa-xbox-card-media-strip{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:5px}
.sa-xbox-essential-page .sa-xbox-card-media-thumb{position:relative;display:block;min-width:0;overflow:hidden;aspect-ratio:16/9;border:1px solid rgba(147,171,221,.18);border-radius:8px;background:linear-gradient(145deg,#243957,#101a2d)}
.sa-xbox-essential-page .sa-xbox-card-media-thumb img{display:block;width:100%;height:100%;object-fit:cover}
.sa-xbox-essential-page .sa-xbox-card-media-thumb--video{background:linear-gradient(145deg,rgba(43,75,123,.95),rgba(17,26,47,.98))}
.sa-xbox-essential-page .sa-xbox-card-video-play{position:absolute;inset:0;display:grid;place-items:center;color:#fff;font-size:17px;text-shadow:0 2px 8px rgba(0,0,0,.7)}
.sa-xbox-essential-page .sa-xbox-card-video-label{position:absolute;right:4px;bottom:4px;padding:2px 5px;border:1px solid rgba(255,255,255,.25);border-radius:5px;background:rgba(5,12,24,.82);color:#fff;font-size:9px;font-weight:800;line-height:1.2}
.sa-xbox-essential-page .sa-xbox-game-card .sa-xbox-card-facts,
.sa-xbox-essential-page .sa-xbox-feature-card .sa-xbox-card-facts{display:flex;flex-wrap:wrap;gap:5px;min-width:0}
.sa-xbox-essential-page .sa-xbox-card-fact{display:inline-flex;align-items:center;gap:4px;max-width:100%;min-width:0;padding:4px 7px;border:1px solid rgba(135,164,218,.18);border-radius:7px;background:rgba(93,126,185,.10);color:#dbe7ff;font-size:.62rem;line-height:1.25}
.sa-xbox-essential-page .sa-xbox-card-fact small{color:#9eafd0;font-size:.58rem;font-weight:700}
.sa-xbox-essential-page .sa-xbox-card-fact strong{font-size:.64rem;font-weight:850;overflow-wrap:anywhere}
@media(max-width:680px){
 .sa-xbox-essential-page .sa-xbox-game-card .sa-xbox-card-media,
 .sa-xbox-essential-page .sa-xbox-feature-card .sa-xbox-card-media{padding:6px 8px 0}
 .sa-xbox-essential-page .sa-xbox-card-media-strip{gap:4px}
 .sa-xbox-essential-page .sa-xbox-card-facts{gap:4px}
 .sa-xbox-essential-page .sa-xbox-card-fact{padding:4px 5px;font-size:.58rem}
 .sa-xbox-essential-page .sa-xbox-card-fact small{font-size:.54rem}
 .sa-xbox-essential-page .sa-xbox-card-fact strong{font-size:.58rem}
}
"""
        css = css.rstrip() + "\n" + card_improvements + "\n"


    cover_marker = "/* SUBLI_FULL_COVER_ART_V1 */"
    if cover_marker not in css:
        cover_improvements = """
/* SUBLI_FULL_COVER_ART_V1 */
/* Keep every Microsoft poster fully visible on catalogue and regional cards. */
.sa-xbox-essential-page .sa-xbox-game-card .sa-xbox-game-cover img,
.sa-xbox-essential-page .sa-xbox-feature-card .sa-xbox-game-cover img,
.gpul-page .sa-regional-game-card .sa-regional-game-cover img {
  display:block;
  width:100%!important;
  height:100%!important;
  max-width:100%;
  object-fit:contain!important;
  object-position:center center!important;
  transform:none!important;
  filter:none!important;
}
.sa-xbox-essential-page .sa-xbox-game-card:hover .sa-xbox-game-cover img,
.sa-xbox-essential-page .sa-xbox-feature-card:hover .sa-xbox-game-cover img,
.gpul-page .sa-regional-game-card:hover .sa-regional-game-cover img {
  transform:none!important;
  filter:none!important;
}
"""
        css = css.rstrip() + "\n" + cover_improvements + "\n"

    return clean_catalogue_styles(css)


def patch_catalogue_theme(theme_dir: Path) -> None:
    assets = theme_dir / "assets"
    core_path = assets / "xbox-catalogue-core.js"
    css_path = assets / "custom.css"
    templates = list(theme_dir.rglob("custom-page.njk"))
    if not core_path.is_file() or not css_path.is_file() or len(templates) != 1:
        raise RuntimeError("SellAuth theme does not match the reviewed Xbox catalogue structure.")
    core = core_path.read_text(encoding="utf-8")
    core_path.write_text(patch_core(core), encoding="utf-8")
    css_path.write_text(patch_styles(css_path.read_text(encoding="utf-8")), encoding="utf-8")
    if "SUBLI_MICROSOFT_FILTERS_GALLERY_V1" not in core_path.read_text(encoding="utf-8"):
        raise RuntimeError("Advanced filters / Microsoft media patch was not applied.")
    if "Microsoft media gallery and compact advanced filters" not in css_path.read_text(encoding="utf-8"):
        raise RuntimeError("Microsoft media gallery styles are missing.")
