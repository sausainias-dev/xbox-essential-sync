#!/usr/bin/env python3
"""Prune superseded catalogue runtime paths and unify modal HLS/DASH playback."""
from __future__ import annotations
import re


PLAYER = r'''  /* SUBLI_CINEMATIC_MEDIA_PLAYER_V3 */
  const MICROSOFT_HLS_JS = 'https://cdn.jsdelivr.net/npm/hls.js@1.7.5/dist/hls.min.js';
  const MICROSOFT_DASH_JS = 'https://cdn.dashjs.org/v5.3.0/modern/umd/dash.all.min.js';
  let microsoftHlsLibraryPromise = null;
  let microsoftDashLibraryPromise = null;

  function loadMicrosoftHlsLibrary() {
    if (window.Hls) return Promise.resolve(window.Hls);
    if (!microsoftHlsLibraryPromise) microsoftHlsLibraryPromise = new Promise(resolve => {
      const script = document.createElement('script');
      script.src = MICROSOFT_HLS_JS;
      script.async = true;
      script.crossOrigin = 'anonymous';
      script.onload = () => resolve(window.Hls || null);
      script.onerror = () => resolve(null);
      document.head.appendChild(script);
    });
    return microsoftHlsLibraryPromise;
  }

  function loadMicrosoftDashLibrary() {
    if (window.dashjs && typeof window.dashjs.MediaPlayer === 'function') return Promise.resolve(window.dashjs);
    if (!microsoftDashLibraryPromise) microsoftDashLibraryPromise = new Promise(resolve => {
      const script = document.createElement('script');
      script.src = MICROSOFT_DASH_JS;
      script.async = true;
      script.crossOrigin = 'anonymous';
      script.onload = () => resolve(window.dashjs && typeof window.dashjs.MediaPlayer === 'function' ? window.dashjs : null);
      script.onerror = () => resolve(null);
      document.head.appendChild(script);
    });
    return microsoftDashLibraryPromise;
  }

  const microsoftVideoMessages = {
    lt:{loading:'Ruošiamas vaizdo įrašas…',failed:'Šio anonso paleisti nepavyko šiame įrenginyje.'},
    en:{loading:'Preparing trailer…',failed:'This trailer could not be played on this device.'},
    de:{loading:'Trailer wird vorbereitet…',failed:'Dieser Trailer kann auf diesem Gerät nicht abgespielt werden.'},
    fr:{loading:'Préparation de la bande-annonce…',failed:'Cette bande-annonce ne peut pas être lue sur cet appareil.'},
    es:{loading:'Preparando el tráiler…',failed:'No se pudo reproducir este tráiler en este dispositivo.'},
    it:{loading:'Preparazione del trailer…',failed:'Impossibile riprodurre questo trailer su questo dispositivo.'},
    nl:{loading:'Trailer wordt voorbereid…',failed:'Deze trailer kan op dit apparaat niet worden afgespeeld.'},
    pl:{loading:'Przygotowywanie zwiastuna…',failed:'Nie można odtworzyć tego zwiastuna na tym urządzeniu.'},
    pt:{loading:'A preparar o trailer…',failed:'Não foi possível reproduzir este trailer neste dispositivo.'}
  };

  function microsoftVideoCopy(kind) {
    const locale = String(catalogPageLocale || facetLocale || 'en').toLowerCase();
    return (microsoftVideoMessages[locale] || microsoftVideoMessages.en)[kind] || microsoftVideoMessages.en.failed;
  }

  function videoActive(video) {
    return !!(video && video.isConnected && modal && !modal.hidden);
  }

  function videoStatus(video, message, show = true) {
    const node = video && video.closest('.sa-xbox-media-video')?.querySelector('[data-xbox-media-status]');
    if (!node) return;
    node.textContent = message || '';
    node.hidden = !show;
    node.dataset.state = show ? 'visible' : 'hidden';
  }

  function destroyMicrosoftVideoEngine(video) {
    if (video._subliHlsPlayer) {
      try { video._subliHlsPlayer.destroy(); } catch (_) {}
      video._subliHlsPlayer = null;
    }
    if (video._subliDashPlayer) {
      try { video._subliDashPlayer.reset(); } catch (_) {}
      video._subliDashPlayer = null;
    }
  }

  function clearMicrosoftVideoSource(video) {
    try { video.pause(); } catch (_) {}
    video.removeAttribute('src');
    if ('srcObject' in video) video.srcObject = null;
    try { video.load(); } catch (_) {}
  }

  function startMicrosoftNativeHls(video, hlsSource, dashSource) {
    if (!hlsSource || !videoActive(video) || typeof video.canPlayType !== 'function') return false;
    if (!video.canPlayType('application/vnd.apple.mpegurl') || video.dataset.xboxNativeHlsAttempted === 'true') return false;
    video.dataset.xboxNativeHlsAttempted = 'true';
    video.dataset.xboxPlayerMode = 'native-hls';
    video.addEventListener('error', () => {
      void fallbackMicrosoftVideo(video, dashSource, hlsSource, 'native-hls');
    }, {once:true});
    video.addEventListener('canplay', () => videoStatus(video, '', false), {once:true});
    video.src = hlsSource;
    video.load();
    return true;
  }

  async function startMicrosoftDash(video, source, hlsSource) {
    if (!source || !videoActive(video)) return false;
    if (video.dataset.xboxDashAttempted === 'true') return false;
    video.dataset.xboxDashAttempted = 'true';
    const dashjs = await loadMicrosoftDashLibrary();
    if (!dashjs || !videoActive(video)) return false;
    try {
      const player = dashjs.MediaPlayer().create();
      video._subliDashPlayer = player;
      video.dataset.xboxPlayerMode = 'dash';
      const events = dashjs.MediaPlayer.events || {};
      if (events.STREAM_INITIALIZED) {
        player.on(events.STREAM_INITIALIZED, () => videoStatus(video, '', false));
      }
      if (events.ERROR) {
        player.on(events.ERROR, () => {
          if (videoActive(video)) void fallbackMicrosoftVideo(video, source, hlsSource, 'dash');
        });
      }
      player.initialize(video, source, false);
      return true;
    } catch (_) {
      destroyMicrosoftVideoEngine(video);
      return false;
    }
  }

  async function fallbackMicrosoftVideo(video, dashSource, hlsSource, failedMode) {
    if (!videoActive(video) || video.dataset.xboxFallbackInProgress === 'true') return;
    video.dataset.xboxFallbackInProgress = 'true';
    destroyMicrosoftVideoEngine(video);
    clearMicrosoftVideoSource(video);

    if (failedMode !== 'dash' && dashSource && video.dataset.xboxDashAttempted !== 'true') {
      if (await startMicrosoftDash(video, dashSource, hlsSource)) {
        video.dataset.xboxFallbackInProgress = 'false';
        return;
      }
    }

    if (failedMode !== 'native-hls' && video.dataset.xboxNativeHlsAttempted !== 'true' &&
        startMicrosoftNativeHls(video, hlsSource, dashSource)) {
      video.dataset.xboxFallbackInProgress = 'false';
      return;
    }

    video.dataset.xboxFallbackInProgress = 'false';
    if (videoActive(video)) videoStatus(video, microsoftVideoCopy('failed'), true);
  }

  async function initializeMicrosoftHlsPlayers(container) {
    if (!container) return;
    const videos = Array.from(container.querySelectorAll('video[data-xbox-hls-src], video[data-xbox-dash-src]'));
    for (const video of videos) {
      if (video.dataset.xboxPlayerReady === 'true') continue;
      const hlsSource = safeGameMediaUrl(video.dataset.xboxHlsSrc);
      const dashSource = safeGameMediaUrl(video.dataset.xboxDashSrc);
      if (!hlsSource && !dashSource) continue;

      video.dataset.xboxPlayerReady = 'true';
      video.dataset.xboxFallbackInProgress = 'false';
      video.dataset.xboxDashAttempted = 'false';
      video.dataset.xboxNativeHlsAttempted = 'false';
      videoStatus(video, microsoftVideoCopy('loading'), true);

      if (hlsSource) {
        const HlsClient = await loadMicrosoftHlsLibrary();
        if (!videoActive(video)) continue;
        if (HlsClient && HlsClient.isSupported()) {
          try {
            const player = new HlsClient({enableWorker:true, lowLatencyMode:false});
            video._subliHlsPlayer = player;
            video.dataset.xboxPlayerMode = 'hls.js';
            if (HlsClient.Events && HlsClient.Events.MANIFEST_PARSED) {
              player.on(HlsClient.Events.MANIFEST_PARSED, () => videoStatus(video, '', false));
            }
            if (HlsClient.Events && HlsClient.Events.ERROR) {
              player.on(HlsClient.Events.ERROR, (_event, data) => {
                if (!data || !data.fatal || !videoActive(video)) return;
                const mediaError = HlsClient.ErrorTypes && data.type === HlsClient.ErrorTypes.MEDIA_ERROR;
                if (mediaError && !video._subliHlsMediaRecoveryAttempted && typeof player.recoverMediaError === 'function') {
                  video._subliHlsMediaRecoveryAttempted = true;
                  player.recoverMediaError();
                  return;
                }
                void fallbackMicrosoftVideo(video, dashSource, hlsSource, 'hls.js');
              });
            }
            player.loadSource(hlsSource);
            player.attachMedia(video);
            continue;
          } catch (_) {
            destroyMicrosoftVideoEngine(video);
          }
        }

        // Safari/iOS can play HLS natively even when HLS.js is unavailable.
        if (startMicrosoftNativeHls(video, hlsSource, dashSource)) continue;
      }

      if (dashSource && await startMicrosoftDash(video, dashSource, hlsSource)) continue;
      if (videoActive(video)) videoStatus(video, microsoftVideoCopy('failed'), true);
    }
  }

  function destroyMicrosoftVideoPlayers(container) {
    if (!container) return;
    container.querySelectorAll('video').forEach(video => {
      destroyMicrosoftVideoEngine(video);
      clearMicrosoftVideoSource(video);
      video.dataset.xboxPlayerReady = 'false';
      video.dataset.xboxFallbackInProgress = 'false';
      video.dataset.xboxDashAttempted = 'false';
      video.dataset.xboxNativeHlsAttempted = 'false';
      video.dataset.xboxPlayerMode = '';
      video._subliHlsMediaRecoveryAttempted = false;
    });
  }

'''


def optimize_facet_index(source: str) -> str:
    """Cache facet option/count maps per games/DLC collection instead of rebuilding them on every repaint."""
    if "function buildFacetIndex()" in source:
        return source

    pattern = re.compile(
        r"    const maps = Object\.fromEntries\(FACET_GROUPS\.map\(key => \[key, new Map\(\)\]\)\);\n"
        r"    const add = \(group, value, label\) => \{[\s\S]*?"
        r"    FACET_GROUPS\.forEach\(group => \{ facetOptions\[group\] = maps\[group\]; \}\);\n"
    )
    source, count = pattern.subn("    const maps = buildFacetIndex();\n", source, count=1)
    if count == 0:
        return source

    anchor = "  function renderFacetPanel() {\n"
    if source.count(anchor) != 1:
        raise RuntimeError("Facet index optimization could not find a unique renderFacetPanel() anchor.")

    builder = r"""  const facetIndexCache = new Map();
  const facetIndexSources = new Map();
  const facetPlanLabels = {essential:'Essential',pc:'PC Game Pass',premium:'Premium',ultimate:'Ultimate',ea_play:'EA Play',ubisoft_classics:'Ubisoft Classics'};
  const facetPlaytimeLabels = {under3:'< 3 h','3to10':'3–10 h','10to20':'10–20 h','20to40':'20–40 h',over40:'> 40 h',unknown:facetCopy.unknown};
  const facetSizeLabels = {under10:'< 10 GB','10to30':'10–30 GB','30to60':'30–60 GB','60to100':'60–100 GB',over100:'> 100 GB',unknown:facetCopy.unknown};
  function buildFacetIndex() {
    const cacheKey = filter === 'dlc' ? 'dlc' : 'games';
    const games = facetSource();
    const cached = facetIndexCache.get(cacheKey);
    if (cached && facetIndexSources.get(cacheKey) === games) return cached;
    const maps = Object.fromEntries(FACET_GROUPS.map(key => [key, new Map()]));
    const add = (group, value, label) => {
      const token = facetToken(value);
      if (!token) return;
      const item = maps[group].get(token) || {label:String(label || value),count:0};
      item.count += 1;
      maps[group].set(token,item);
    };
    games.forEach(game => {
      (Array.isArray(game.plans) ? game.plans : []).forEach(value => add('plans',value,facetPlanLabels[value] || value));
      const year = catalogueReleaseYear(game) || releaseYear(game) || game.year;
      if (year) add('years',year,String(year));
      platformsOf(game).forEach(value => add('platforms',value,value));
      genresOf(game).forEach(value => add('genres',value,displayGenre(value)));
      modesOf(game).forEach(value => add('modes',value,localizeCatalogTag(value,'mode') || value));
      const play = facetPlaytime(game);
      add('playtime',play,facetPlaytimeLabels[play] || play);
      const size = facetSize(game);
      add('sizes',size,facetSizeLabels[size] || size);
      add('ratings',facetRating(game),facetRatingLabel(game));
    });
    FACET_GROUPS.forEach(group => { facetOptions[group] = maps[group]; });
    facetIndexCache.set(cacheKey,maps);
    facetIndexSources.set(cacheKey,games);
    return maps;
  }

"""
    source = source.replace(anchor, builder + anchor, 1)
    return source


def clean_catalogue_runtime(source: str) -> str:
    """Idempotently remove retired catalogue code and improve detail media playback."""
    if ("SUBLI_CATALOGUE_RUNTIME_CLEANUP_V1" in source and
            "SUBLI_CINEMATIC_MEDIA_PLAYER_V3" in source and
            "SUBLI_CATALOGUE_COVER_FALLBACK_RUNTIME_V1" in source):
        return optimize_facet_index(source)

    source, _ = re.subn(r"\n  function catalogueFallbackTimestamp\(game\) \{.*?\n  \}\n\n(?=  function getPlanSourceOrder)", "\n", source, count=1, flags=re.S)
    source, _ = re.subn(r"\n  function uniqueGameScreenshots\(values\) \{.*?\n  \}\n\n", "\n", source, count=1, flags=re.S)

    main_legacy = r'''    // The map script is loaded by master.njk before this core script. Prefer it
    // to fetch(): script delivery works even on theme/CDN hosts that do not send
    // the CORS headers required for a cross-origin JSON fetch.
    const preloaded = window.subliGameDescriptionMaps && window.subliGameDescriptionMaps[lang];
    if (hasDescriptions(preloaded)) {
      root.dataset.localizedDescriptionMapSource = 'preloaded-script';
      return Promise.resolve(preloaded);
    }

'''
    source = source.replace(main_legacy, "    // Canonical locale copy is loaded from the JSON domain files.\n\n", 1)
    regional_legacy = r'''      const preloadedLocalizedMap = window.subliGameDescriptionMaps && window.subliGameDescriptionMaps[copy.lang];
      if (['de', 'fr', 'es'].includes(copy.lang) &&
          preloadedLocalizedMap && typeof preloadedLocalizedMap === 'object') {
        return Promise.resolve(normalizeDescriptionPayload(preloadedLocalizedMap));
      }
'''
    source = source.replace(regional_legacy, '', 1)

    start = source.find("  function cardMediaPreviewMarkup(game) {")
    if start >= 0:
        end = source.find("  function cardFactsMarkup(game) {", start)
        if end < 0: raise RuntimeError("Card media renderer end anchor missing.")
        source = source[:start] + source[end:]
    source = source.replace("        ${cardMediaPreviewMarkup(game)}\n", '')

    # Replace the obsolete HLS-only renderer. An already refactored player uses
    # the richer localized HLS/DASH implementation and is deliberately retained.
    stream_start = source.find("      } else if (/\\.m3u8(?:$|[?#])/i.test(url)) {")
    if stream_start >= 0:
        stream_end = source.find("      } else if (/\\.(mp4|webm|ogg)", stream_start)
        if stream_end < 0: raise RuntimeError("HLS stream renderer end anchor missing.")
        stream_branch = r'''      } else if (/\.(m3u8|mpd)(?:$|[?#])/i.test(url) || /^(hls|dash)$/i.test(String(item.type || ''))) {
        const isDash = /\.mpd(?:$|[?#])/i.test(url) || /^dash$/i.test(String(item.type || ''));
        const hls = isDash ? safeGameMediaUrl(item.hls_url || item.HlsUrl) : url;
        const dash = isDash ? url : safeGameMediaUrl(item.dash_url || item.DashUrl);
        const sources = (hls ? ' data-xbox-hls-src="' + esc(hls) + '"' : '') +
          (dash ? ' data-xbox-dash-src="' + esc(dash) + '"' : '');
        videos.push('<article class="sa-xbox-media-video" data-xbox-media-player><h3>' + esc(label) +
          '</h3><div class="sa-xbox-media-video-frame"><video controls preload="none" playsinline' + sources +
          (poster ? ' poster="' + esc(poster) + '"' : '') + '></video></div><p class="sa-xbox-media-status" data-xbox-media-status role="status" aria-live="polite" hidden></p></article>');
'''
        source = source[:stream_start] + stream_branch + source[stream_end:]

    # Unknown stream formats are intentionally omitted instead of exposed as raw links.
    source = re.sub(
        r"\n      \} else \{\n        videos\.push\('<p class=\"sa-xbox-media-link\"><a href=\"' \+ esc\(url\).*?\n      \}",
        "\n      }",
        source,
        count=1,
        flags=re.S,
    )

    # Keep an already improved localized HLS/DASH player. Replace only the
    # original HLS-only player from older theme revisions.
    if "SUBLI_CINEMATIC_MEDIA_PLAYER_V3" not in source:
        player_start = source.find("  const MICROSOFT_HLS_JS =")
        if player_start >= 0:
            player_end = source.find("  function openGame(game, trigger = null)", player_start)
            if player_end < 0: raise RuntimeError("HLS player block end anchor missing.")
            source = source[:player_start] + PLAYER + source[player_end:]
        else:
            raise RuntimeError("Neither old nor refactored media player block exists.")

    close_start = source.find("  function closeGame() {")
    close_end = source.find("\n  }", close_start) if close_start >= 0 else -1
    if close_start < 0 or close_end < 0: raise RuntimeError("closeGame() not found for media cleanup.")
    if "destroyMicrosoftVideoPlayers(modal);" not in source[close_start:close_end]:
        source = source[:close_start] + source[close_start:close_end].replace(
            "  function closeGame() {\n", "  function closeGame() {\n    destroyMicrosoftVideoPlayers(modal);\n", 1
        ) + source[close_end:]

    # Keep gallery image recovery; remove only the retired card-thumbnail branch.
    error_anchor = source.find("  let activeGalleryIndex")
    error_start = source.find("  root.addEventListener('error', event => {\\n", error_anchor)
    gallery_error = r'''  /* SUBLI_CATALOGUE_COVER_FALLBACK_RUNTIME_V1 */
  root.addEventListener('error', event => {
    const image = event.target;
    if (!image || image.tagName !== 'IMG') return;

    // A failed Microsoft artwork URL must never leave an empty card or modal.
    // Replace the broken image with a deterministic, accessible title treatment.
    const cover = image.closest('.sa-xbox-game-cover, .sa-xbox-modal-cover');
    if (cover) {
      if (cover.querySelector('[data-xbox-cover-fallback]')) {
        image.remove();
        return;
      }
      const owner = cover.closest('[data-xbox-open], .sa-xbox-modal-card, .sa-xbox-feature-card');
      const titleNode = owner && owner.querySelector('.sa-xbox-game-title, [data-xbox-modal-title]');
      const title = String(image.alt || (titleNode && titleNode.textContent) || '').trim();
      const initials = title
        .split(/\\s+/)
        .filter(Boolean)
        .slice(0, 2)
        .map(word => Array.from(word)[0] || '')
        .join('')
        .toLocaleUpperCase() || 'XB';

      image.remove();
      cover.classList.add('sa-xbox-game-cover--fallback');

      const fallback = document.createElement('span');
      fallback.className = 'sa-xbox-cover-fallback';
      fallback.dataset.xboxCoverFallback = 'true';
      fallback.setAttribute('role', 'img');
      fallback.setAttribute('aria-label', title || 'Xbox game artwork unavailable');

      const mark = document.createElement('span');
      mark.className = 'sa-xbox-cover-fallback-mark';
      mark.setAttribute('aria-hidden', 'true');
      mark.textContent = initials;

      const caption = document.createElement('span');
      caption.className = 'sa-xbox-cover-fallback-title';
      caption.setAttribute('aria-hidden', 'true');
      caption.textContent = title || 'Xbox Game Pass';

      fallback.append(mark, caption);
      cover.appendChild(fallback);
      return;
    }

    const tile = image.closest('.sa-xbox-media-gallery-item');
    if (!tile) return;
    const gallery = tile.closest('.sa-xbox-media-gallery');
    tile.remove();
    if (gallery && !gallery.querySelector('.sa-xbox-media-gallery-item')) gallery.remove();
  }, true);
'''
    if error_start >= 0:
        error_end = source.find("  root.addEventListener('click', event => {\\n", error_start)
        if error_end < 0:
            raise RuntimeError("Gallery click handler not found after image-error listener.")
        source = source[:error_start] + gallery_error + source[error_end:]
    else:
        if error_anchor < 0:
            raise RuntimeError("Gallery anchor is missing; cannot install resilient cover handling.")
        click_start = source.find("  root.addEventListener('click', event => {\\n", error_anchor)
        if click_start < 0:
            raise RuntimeError("Gallery click handler is missing; cannot install resilient cover handling.")
        source = source[:click_start] + gallery_error + source[click_start:]


    source = optimize_facet_index(source)
    if "SUBLI_CATALOGUE_RUNTIME_CLEANUP_V1" not in source:
        source = source.replace("/* Subli.one Xbox & partner game catalog\\n", "/* Subli.one Xbox & partner game catalog\\n * SUBLI_CATALOGUE_RUNTIME_CLEANUP_V1\\n", 1)
    forbidden = (
        "cardMediaPreviewMarkup", "data-xbox-card-photo", "data-xbox-card-video", "sa-xbox-card-media-thumb",
        "Open trailer stream", "Open DASH stream", "window.subliGameDescriptionMaps",
        "catalogueFallbackTimestamp", "uniqueGameScreenshots",
    )
    for value in forbidden:
        if value in source: raise RuntimeError("Obsolete Xbox catalogue runtime reference remains: " + value)
    for value in ("SUBLI_CINEMATIC_MEDIA_PLAYER_V3", "data-xbox-hls-src", "data-xbox-dash-src", "loadMicrosoftDashLibrary", "fallbackMicrosoftVideo", "startMicrosoftNativeHls", "destroyMicrosoftVideoPlayers"):
        if value not in source: raise RuntimeError("Required Xbox media runtime feature missing: " + value)
    return source


def clean_catalogue_styles(css: str) -> str:
    """Remove CSS rules exclusively used by retired card media thumbnails."""
    rule = re.compile(r"(?m)^[ \t]*([^{}]+)\{[^{}]*\}[ \t]*\n?")
    for match in reversed(list(rule.finditer(css))):
        selector = match.group(1)
        if any(token in selector for token in (".sa-xbox-card-media", ".sa-xbox-card-media-strip", ".sa-xbox-card-media-thumb", ".sa-xbox-card-video-play", ".sa-xbox-card-video-label")):
            css = css[:match.start()] + css[match.end():]
    if "sa-xbox-card-media-strip" in css or "sa-xbox-card-media-thumb" in css:
        raise RuntimeError("Obsolete card media-strip CSS could not be fully removed.")
    if "SUBLI_CATALOGUE_CARD_MEDIA_REMOVED_V1" not in css:
        css = css.rstrip() + "\n\n/* SUBLI_CATALOGUE_CARD_MEDIA_REMOVED_V1 */\n"
    if "SUBLI_CATALOGUE_COVER_FALLBACK_V1" not in css:
        css = css.rstrip() + """

/* SUBLI_CATALOGUE_COVER_FALLBACK_V1 — resilient cover art when an external image is unavailable. */
.sa-xbox-essential-page .sa-xbox-game-cover--fallback,
.sa-xbox-essential-page .sa-xbox-modal-cover.sa-xbox-game-cover--fallback {
  position:relative;
  display:grid;
  place-items:center;
  overflow:hidden;
  isolation:isolate;
  background:
    radial-gradient(ellipse at 50% 26%,rgba(83,126,219,.28),transparent 52%),
    radial-gradient(ellipse at 82% 82%,rgba(122,76,197,.20),transparent 48%),
    linear-gradient(145deg,#17263e 0%,#10192c 58%,#0b1120 100%);
}
.sa-xbox-essential-page .sa-xbox-cover-fallback {
  position:absolute;
  inset:0;
  display:grid;
  align-content:center;
  justify-items:center;
  gap:clamp(7px,2vw,14px);
  padding:clamp(9px,3vw,24px);
  overflow:hidden;
  text-align:center;
}
.sa-xbox-essential-page .sa-xbox-cover-fallback::before,
.sa-xbox-essential-page .sa-xbox-cover-fallback::after {
  position:absolute;
  z-index:-1;
  content:"";
  width:72%;
  aspect-ratio:1;
  border:1px solid rgba(160,190,255,.14);
  border-radius:50%;
  box-shadow:0 0 0 18px rgba(160,190,255,.025),0 0 0 38px rgba(160,190,255,.02);
}
.sa-xbox-essential-page .sa-xbox-cover-fallback::after {
  width:42%;
  border-color:rgba(184,157,255,.16);
  box-shadow:0 0 0 14px rgba(184,157,255,.025);
}
.sa-xbox-essential-page .sa-xbox-cover-fallback-mark {
  display:grid;
  place-items:center;
  width:clamp(48px,24%,104px);
  aspect-ratio:1;
  border:1px solid rgba(191,211,255,.30);
  border-radius:24%;
  background:linear-gradient(145deg,rgba(86,132,221,.34),rgba(99,66,167,.22));
  box-shadow:0 12px 38px rgba(0,0,0,.24),inset 0 1px rgba(255,255,255,.10);
  color:#e7efff;
  font-size:clamp(20px,7vw,42px);
  font-weight:900;
  letter-spacing:.04em;
}
.sa-xbox-essential-page .sa-xbox-cover-fallback-title {
  display:-webkit-box;
  width:min(100%,26ch);
  overflow:hidden;
  color:#dce7ff;
  font-size:clamp(9px,2.4vw,14px);
  font-weight:800;
  line-height:1.35;
  text-shadow:0 2px 12px rgba(0,0,0,.48);
  -webkit-box-orient:vertical;
  -webkit-line-clamp:2;
}
"""
    return css
