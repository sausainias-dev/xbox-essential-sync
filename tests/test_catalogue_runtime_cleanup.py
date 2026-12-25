from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import catalogue_runtime_cleanup as CLEANUP


NODE_HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(0, 'utf8');

function makeRuntime(hlsSupported, initialNativeSupport) {
  const events = {STREAM_INITIALIZED:'streamInitialized', ERROR:'error'};
  const dashPlayer = {
    handlers: {},
    source: '',
    resetCount: 0,
    on(name, callback) { this.handlers[name] = callback; },
    initialize(video, source) {
      this.video = video;
      this.source = source;
      setTimeout(() => this.handlers[events.STREAM_INITIALIZED]?.(), 0);
    },
    reset() { this.resetCount += 1; },
    fail() { this.handlers[events.ERROR]?.({error:'mock-dash-error'}); }
  };
  function dashFactory() { return {create:() => dashPlayer}; }
  dashFactory.events = events;

  class FakeHls {
    constructor() {
      this.handlers = {};
      this.destroyCount = 0;
      this.loadedSource = '';
      FakeHls.instance = this;
    }
    static isSupported() { return hlsSupported; }
    on(name, callback) { this.handlers[name] = callback; }
    loadSource(source) { this.loadedSource = source; }
    attachMedia(video) { this.video = video; }
    recoverMediaError() { this.recoveryCalled = true; }
    destroy() { this.destroyCount += 1; }
    failNetwork() {
      this.handlers[FakeHls.Events.ERROR]?.('error', {fatal:true,type:'network'});
    }
  }
  FakeHls.Events = {MANIFEST_PARSED:'manifestParsed', ERROR:'error'};
  FakeHls.ErrorTypes = {MEDIA_ERROR:'media'};

  const status = {hidden:true,textContent:'',dataset:{}};
  const video = {
    isConnected:true,
    dataset:{
      xboxHlsSrc:'https://media.example.test/trailer.m3u8',
      xboxDashSrc:'https://media.example.test/trailer.mpd'
    },
    listeners:{},
    src:'',
    canPlayTypeResult:initialNativeSupport,
    canPlayType() { return this.canPlayTypeResult; },
    closest() { return {querySelector:() => status}; },
    addEventListener(name, callback) {
      (this.listeners[name] ||= []).push(callback);
    },
    fire(name) {
      for (const callback of [...(this.listeners[name] || [])]) callback({type:name});
      if (name === 'error') this.listeners[name] = [];
    },
    pause() { this.paused = true; },
    removeAttribute(name) { if (name === 'src') this.src = ''; },
    load() { this.loadCount = (this.loadCount || 0) + 1; }
  };
  const container = {querySelectorAll:() => [video]};
  const context = {
    window:{Hls:FakeHls,dashjs:{MediaPlayer:dashFactory}},
    document:{head:{appendChild() { throw new Error('CDN script should not load in this harness'); }}},
    modal:{hidden:false},
    catalogPageLocale:'lt',
    facetLocale:'lt',
    safeGameMediaUrl(value) { return /^https:\/\//i.test(String(value || '')) ? String(value) : ''; },
    setTimeout,
    clearTimeout,
    console
  };
  vm.createContext(context);
  vm.runInContext(
    source + '\nglobalThis.__api = {initializeMicrosoftHlsPlayers,destroyMicrosoftVideoPlayers};',
    context
  );
  return {context,video,status,container,dashPlayer,FakeHls};
}

async function main() {
  // Scenario 1: a fatal HLS.js network error switches to DASH.
  const hlsRuntime = makeRuntime(true, '');
  await hlsRuntime.context.__api.initializeMicrosoftHlsPlayers(hlsRuntime.container);
  assert.equal(hlsRuntime.video.dataset.xboxPlayerMode, 'hls.js');
  assert.equal(hlsRuntime.FakeHls.instance.loadedSource, 'https://media.example.test/trailer.m3u8');
  hlsRuntime.FakeHls.instance.failNetwork();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(hlsRuntime.FakeHls.instance.destroyCount, 1);
  assert.equal(hlsRuntime.dashPlayer.source, 'https://media.example.test/trailer.mpd');
  assert.equal(hlsRuntime.video.dataset.xboxPlayerMode, 'dash');
  assert.equal(hlsRuntime.status.hidden, true, 'DASH STREAM_INITIALIZED should clear the loading status');
  hlsRuntime.context.__api.destroyMicrosoftVideoPlayers(hlsRuntime.container);
  assert.equal(hlsRuntime.dashPlayer.resetCount, 1);
  assert.equal(hlsRuntime.video.dataset.xboxPlayerReady, 'false');
  assert.equal(hlsRuntime.video.src, '');

  // Scenario 2: DASH failure gets one native-HLS fallback, then a localized error.
  const dashRuntime = makeRuntime(false, '');
  await dashRuntime.context.__api.initializeMicrosoftHlsPlayers(dashRuntime.container);
  assert.equal(dashRuntime.video.dataset.xboxPlayerMode, 'dash');
  dashRuntime.video.canPlayTypeResult = 'maybe';
  dashRuntime.dashPlayer.fail();
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(dashRuntime.dashPlayer.resetCount, 1);
  assert.equal(dashRuntime.video.dataset.xboxPlayerMode, 'native-hls');
  assert.equal(dashRuntime.video.src, 'https://media.example.test/trailer.m3u8');
  dashRuntime.video.fire('error');
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.match(dashRuntime.status.textContent, /Šio anonso paleisti nepavyko/);
  assert.equal(dashRuntime.dashPlayer.resetCount, 1, 'fallback must not loop back to DASH');
  console.log('HLS_TO_DASH_AND_DASH_TO_NATIVE_FALLBACK_PASSED');
}

main().catch(error => {
  console.error(error && error.stack || error);
  process.exitCode = 1;
});
"""


class CatalogueRuntimePlaybackTests(unittest.TestCase):
    def test_hls_dash_fallback_and_teardown_are_exercised(self):
        result = subprocess.run(
            ["node", "-e", NODE_HARNESS],
            input=CLEANUP.PLAYER,
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f"Node playback harness failed.\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}",
        )
        self.assertIn("HLS_TO_DASH_AND_DASH_TO_NATIVE_FALLBACK_PASSED", result.stdout)

    def test_runtime_cleanup_upgrades_v2_player_and_is_idempotent(self):
        legacy = """/* Subli.one Xbox & partner game catalog
  function catalogueFallbackTimestamp(game) {
    return game.updated_at || '';
  }

  function getPlanSourceOrder() { return []; }

  function loadLocalizedDescriptions(lang) {
    // The map script is loaded by master.njk before this core script. Prefer it
    // to fetch(): script delivery works even on theme/CDN hosts that do not send
    // the CORS headers required for a cross-origin JSON fetch.
    const preloaded = window.subliGameDescriptionMaps && window.subliGameDescriptionMaps[lang];
    if (hasDescriptions(preloaded)) {
      root.dataset.localizedDescriptionMapSource = 'preloaded-script';
      return Promise.resolve(preloaded);
    }

  }
  function uniqueGameScreenshots(values) {
    return values || [];
  }


  function gameMediaMarkup(game) { return ''; }
  function cardMediaPreviewMarkup(game) { return ''; }
  function cardFactsMarkup(game) { return ''; }
  function closeGame() {
    modal.hidden = true;
  }
  let activeGalleryIndex = 0;
  root.addEventListener('error', event => {
    const image = event.target;
    if (!image || image.tagName !== 'IMG') return;
    const tile = image.closest('.sa-xbox-media-gallery-item');
    if (!tile) return;
    tile.remove();
  }, true);
  root.addEventListener('click', event => {
    const button = event.target.closest('[data-xbox-gallery-open]');
    if (button) event.preventDefault();
  });
  const MICROSOFT_HLS_JS = 'https://cdn.jsdelivr.net/npm/hls.js@1.7.5/dist/hls.min.js';
  function openGame(game, trigger = null) {}
*/"""
        cleaned = CLEANUP.clean_catalogue_runtime(legacy)
        self.assertIn("SUBLI_CATALOGUE_RUNTIME_CLEANUP_V1", cleaned)
        self.assertIn("SUBLI_CINEMATIC_MEDIA_PLAYER_V3", cleaned)
        self.assertNotIn("window.subliGameDescriptionMaps", cleaned)
        self.assertNotIn("cardMediaPreviewMarkup", cleaned)
        self.assertNotIn("uniqueGameScreenshots", cleaned)
        second = CLEANUP.clean_catalogue_runtime(cleaned)
        self.assertEqual(second, cleaned)


    def test_existing_v3_runtime_is_upgraded_with_cover_fallback_without_replacing_player(self):
        existing_v3 = """/* Subli.one Xbox & partner game catalog
 * SUBLI_CATALOGUE_RUNTIME_CLEANUP_V1
  function closeGame() {
    modal.hidden = true;
  }
  let activeGalleryIndex = 0;
  root.addEventListener('error', event => {
    const image = event.target;
    if (!image || image.tagName !== 'IMG') return;
    const tile = image.closest('.sa-xbox-media-gallery-item');
    if (!tile) return;
    const gallery = tile.closest('.sa-xbox-media-gallery');
    tile.remove();
    if (gallery && !gallery.querySelector('.sa-xbox-media-gallery-item')) gallery.remove();
  }, true);
  root.addEventListener('click', event => {
    const target = event.target;
    if (target) target.dataset.tested = 'true';
  });
  /* SUBLI_CINEMATIC_MEDIA_PLAYER_V3 */
  const MICROSOFT_HLS_JS = 'https://cdn.jsdelivr.net/npm/hls.js@1.7.5/dist/hls.min.js';
  const MICROSOFT_DASH_JS = 'https://cdn.dashjs.org/v5.3.0/modern/umd/dash.all.min.js';
  const playerMarkupContract = 'data-xbox-hls-src data-xbox-dash-src';
  function loadMicrosoftDashLibrary() {}
  function fallbackMicrosoftVideo() {}
  function startMicrosoftNativeHls() {}
  function destroyMicrosoftVideoPlayers() {}
  function openGame(game, trigger = null) {}
*/"""
        upgraded = CLEANUP.clean_catalogue_runtime(existing_v3)
        self.assertIn("SUBLI_CATALOGUE_COVER_FALLBACK_RUNTIME_V1", upgraded)
        self.assertIn("data-xbox-cover-fallback", upgraded)
        self.assertIn("SUBLI_CINEMATIC_MEDIA_PLAYER_V3", upgraded)
        self.assertEqual(upgraded.count("SUBLI_CINEMATIC_MEDIA_PLAYER_V3"), 1)
        self.assertIn("destroyMicrosoftVideoPlayers(modal);", upgraded)
        self.assertEqual(upgraded, CLEANUP.clean_catalogue_runtime(upgraded))


if __name__ == "__main__":
    unittest.main()
