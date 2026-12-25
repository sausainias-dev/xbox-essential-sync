#!/usr/bin/env python3
"""Prepare a pulled SellAuth theme with validated local catalogue assets.

The script updates canonical feeds, validates every generated shard and locale
map, and removes only explicitly audited legacy files after proving no active
theme source references them. Unknown remote-only files remain a hard failure.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from PIL import Image, UnidentifiedImageError

from patch_catalogue_ui import patch_catalogue_theme

ROOT = Path(__file__).resolve().parents[1]
EDITORIAL_ASSETS = (
    "xbox-catalogue-local-metadata.json",
    "xbox-catalogue-playtime.json",
    "xbox-catalogue-added-dates.json",
    "xbox-ea-play-verified-overlay.json",
    "xbox-catalogue-dlc-index.json",
    "xbox-catalogue-gamepass-dlc.json",
    "xbox-catalogue-data-contract.json",
    "xbox-catalogue-local-data-manifest.json",
    "xbox-game-pass-ultimate-lt-descriptions.json",
    "xbox-game-pass-ultimate-en-descriptions.json",
    "xbox-game-pass-ultimate-de-descriptions.json",
    "xbox-game-pass-ultimate-fr-descriptions.json",
    "xbox-game-pass-ultimate-es-descriptions.json",
    "xbox-game-pass-ultimate-pl-descriptions.json",
    "xbox-game-pass-ultimate-it-descriptions.json",
    "xbox-game-pass-ultimate-nl-descriptions.json",
    "xbox-game-pass-ultimate-pt-descriptions.json",
    "upcoming-game-pass-games-lt-descriptions.json",
    "upcoming-translations-en.json",
    "upcoming-translations-de.json",
    "upcoming-translations-fr.json",
    "upcoming-translations-es.json",
)


THEME_ASSETS = (
    "subli-game-detail-cinematic.css",
)


RETIRED_THEME_ASSETS = {
    "xbox-essential-20261225002310.json": {
        "replacement_asset": "xbox-essential.json",
        "reason": "Dated duplicate of the generated catalogue; the original is preserved in the pre-deploy theme backup.",
    },
    "xbox-catalogue-fallback.json": {
        "replacement_asset": "xbox-catalogue-local-metadata.json and xbox-catalogue-playtime.json",
        "reason": "Retired fallback catalogue; its locally owned fields were audited into dedicated domain files.",
    },
    "xbox-game-pass-ultimate-lt-catalog.json": {
        "replacement_asset": "xbox-game-pass-ultimate-lt-descriptions.json and dedicated local metadata",
        "reason": "Retired regional catalogue duplicate; translated descriptions and local fields have dedicated sources.",
    },
    "upcoming-game-pass-games-20261225002310.json": {
        "replacement_asset": "upcoming-game-pass-games.json",
        "reason": "Dated duplicate of the canonical upcoming feed.",
    },
    "upcoming-game-pass-games-20261225004710.json": {
        "replacement_asset": "upcoming-game-pass-games.json",
        "reason": "Dated duplicate of the canonical upcoming feed.",
    },
    "upcoming-game-pass-games-20261225005106.json": {
        "replacement_asset": "upcoming-game-pass-games.json",
        "reason": "Dated duplicate of the canonical upcoming feed.",
    },
    "xbox-game-pass-ultimate-de-descriptions.js": {
        "replacement_asset": "xbox-game-pass-ultimate-de-descriptions.json",
        "reason": "Legacy preloaded map; localized pages now load the fuller canonical JSON map.",
        "format": "js",
    },
    "xbox-game-pass-ultimate-fr-descriptions.js": {
        "replacement_asset": "xbox-game-pass-ultimate-fr-descriptions.json",
        "reason": "Legacy preloaded map; localized pages now load the fuller canonical JSON map.",
        "format": "js",
    },
    "xbox-game-pass-ultimate-es-descriptions.js": {
        "replacement_asset": "xbox-game-pass-ultimate-es-descriptions.json",
        "reason": "Legacy preloaded map; localized pages now load the fuller canonical JSON map.",
        "format": "js",
    },
}

MAX_THEME_CATALOGUE_CHUNK_BYTES = 3_000_000
MAX_SELLAUTH_THEME_ASSET_BYTES = 4_800_000
MAX_THEME_STORAGE_RAW_BYTES = 19_000_000
PHOTO_WEBP_MARKERS = ("hero", "background", "discover")


def write_chunked_catalogue_assets(
    catalogue: dict, assets_dir: Path, source_sha256: str,
    max_chunk_bytes: int = MAX_THEME_CATALOGUE_CHUNK_BYTES,
) -> dict:
    """Write a small catalogue manifest plus ordered, size-limited game shards."""
    games = catalogue.get("games")
    if not isinstance(games, list) or not games:
        raise SystemExit("Validated Microsoft catalogue has no game records.")

    prefix = '{"games":['
    suffix = "]}" + chr(10)
    wrapper_bytes = len((prefix + suffix).encode("utf-8"))
    groups: list[list[str]] = []
    current: list[str] = []
    current_bytes = wrapper_bytes

    for game in games:
        encoded = json.dumps(game, ensure_ascii=False, separators=(",", ":"))
        encoded_bytes = len(encoded.encode("utf-8"))
        extra = encoded_bytes + (1 if current else 0)
        if current and current_bytes + extra > max_chunk_bytes:
            groups.append(current)
            current = []
            current_bytes = wrapper_bytes
            extra = encoded_bytes
        if current_bytes + extra > max_chunk_bytes:
            raise SystemExit(
                "A single Microsoft game record exceeds the safe SellAuth asset size limit."
            )
        current.append(encoded)
        current_bytes += extra

    if current:
        groups.append(current)

    descriptors = []
    for index, entries in enumerate(groups, start=1):
        filename = f"xbox-catalogue-shard-{index:03d}.json"
        body = prefix + ",".join(entries) + suffix
        raw = body.encode("utf-8")
        if len(raw) > max_chunk_bytes:
            raise RuntimeError(f"Catalogue shard exceeds configured size: {filename}")
        (assets_dir / filename).write_bytes(raw)
        descriptors.append({
            "file": filename,
            "game_count": len(entries),
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })

    manifest = {key: value for key, value in catalogue.items() if key != "games"}
    manifest["games"] = []
    manifest["catalogue_asset_schema"] = "sharded-v1"
    manifest["catalogue_chunk_game_count"] = len(games)
    manifest["catalogue_payload_sha256"] = source_sha256
    manifest["catalogue_chunks"] = descriptors
    manifest_text = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")) + chr(10)
    manifest_raw = manifest_text.encode("utf-8")
    if len(manifest_raw) > max_chunk_bytes:
        raise RuntimeError("Catalogue manifest exceeds configured SellAuth asset size limit.")
    manifest_path = assets_dir / "xbox-essential.json"
    manifest_path.write_bytes(manifest_raw)

    return {
        "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
        "manifest_bytes": len(manifest_raw),
        "source_sha256": source_sha256,
        "source_bytes": len(json.dumps(catalogue, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
        "game_count": len(games),
        "chunks": descriptors,
    }





def validate_chunked_catalogue_assets(catalogue: dict, assets_dir: Path, source_sha256: str) -> dict:
    """Read back every generated shard and prove it reconstructs the source catalogue."""
    manifest_path = assets_dir / "xbox-essential.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Generated Xbox catalogue manifest is missing or invalid.") from exc

    if manifest.get("catalogue_asset_schema") != "sharded-v1":
        raise RuntimeError("Generated Xbox catalogue does not declare sharded-v1.")
    if manifest.get("catalogue_payload_sha256") != source_sha256:
        raise RuntimeError("Generated Xbox catalogue manifest points to a different source payload.")
    expected_games = catalogue.get("games")
    if not isinstance(expected_games, list) or not expected_games:
        raise RuntimeError("Source Xbox catalogue has no game records.")
    if manifest.get("catalogue_chunk_game_count") != len(expected_games):
        raise RuntimeError("Generated Xbox catalogue manifest has the wrong total game count.")
    if manifest.get("games") != []:
        raise RuntimeError("Sharded Xbox catalogue manifest unexpectedly contains inline games.")

    # Every non-game field in the source feed must survive in the lightweight manifest.
    for key, value in catalogue.items():
        if key != "games" and manifest.get(key) != value:
            raise RuntimeError(f"Xbox catalogue manifest metadata changed: {key}")

    descriptors = manifest.get("catalogue_chunks")
    if not isinstance(descriptors, list) or not descriptors:
        raise RuntimeError("Generated Xbox catalogue manifest has no shard descriptors.")

    reconstructed = []
    verified = []
    expected_names = set()
    for index, descriptor in enumerate(descriptors, start=1):
        if not isinstance(descriptor, dict):
            raise RuntimeError(f"Invalid Xbox catalogue shard descriptor #{index}.")
        filename = descriptor.get("file")
        if not isinstance(filename, str) or not re.fullmatch(r"xbox-catalogue-shard-\d{3}\.json", filename):
            raise RuntimeError(f"Invalid Xbox catalogue shard filename in descriptor #{index}.")
        if filename in expected_names:
            raise RuntimeError(f"Duplicate Xbox catalogue shard filename: {filename}")
        expected_names.add(filename)
        shard_path = assets_dir / filename
        if not shard_path.is_file():
            raise RuntimeError(f"Xbox catalogue shard is missing: {filename}")
        raw = shard_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if len(raw) != descriptor.get("bytes"):
            raise RuntimeError(f"Xbox catalogue shard byte count mismatch: {filename}")
        if digest != descriptor.get("sha256"):
            raise RuntimeError(f"Xbox catalogue shard SHA-256 mismatch: {filename}")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Xbox catalogue shard is not valid UTF-8 JSON: {filename}") from exc
        games = payload.get("games") if isinstance(payload, dict) else None
        if not isinstance(games, list) or len(games) != descriptor.get("game_count"):
            raise RuntimeError(f"Xbox catalogue shard game count mismatch: {filename}")
        reconstructed.extend(games)
        verified.append({
            "file": filename,
            "game_count": len(games),
            "bytes": len(raw),
            "sha256": digest,
        })

    if reconstructed != expected_games:
        raise RuntimeError("Reassembled Xbox catalogue shards do not exactly match the source games.")
    stale_shards = [
        path.name for path in assets_dir.glob("xbox-catalogue-shard-*.json")
        if path.name not in expected_names
    ]
    if stale_shards:
        raise RuntimeError("Unreferenced stale Xbox catalogue shard files are present: " + ", ".join(sorted(stale_shards)))

    return {
        "valid": True,
        "game_count": len(reconstructed),
        "chunk_count": len(verified),
        "chunks": verified,
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
    }


def validate_localized_description_migration(theme_dir: Path, assets_dir: Path, migration: dict) -> dict:
    """Require canonical localized JSON maps and no active references before deleting old JS maps."""
    legacy_names = (
        "xbox-game-pass-ultimate-de-descriptions.js",
        "xbox-game-pass-ultimate-fr-descriptions.js",
        "xbox-game-pass-ultimate-es-descriptions.js",
    )
    present_legacy = [name for name in legacy_names if (assets_dir / name).is_file()]
    migrated = migration.get("patched_templates", [])
    marker = "SUBLI_LOCALIZED_JSON_MAPS_V1"
    existing_migrations = [
        path.relative_to(theme_dir).as_posix()
        for path in theme_dir.rglob("*.njk")
        if marker in path.read_text(encoding="utf-8")
    ]
    validated_templates = migrated or existing_migrations

    # No old JS files means there is nothing destructive to migrate in this theme.
    if not present_legacy:
        return {
            "valid": True,
            "patched_templates": migrated,
            "json_locale_maps": ["de", "fr", "es"],
            "legacy_js_references": 0,
            "legacy_files_to_delete": [],
        }
    if not validated_templates:
        raise RuntimeError("Legacy localized JS maps exist but no localized catalogue template was migrated to canonical JSON maps.")

    for relative in validated_templates:
        template = theme_dir / relative
        if not template.is_file() or marker not in template.read_text(encoding="utf-8"):
            raise RuntimeError(f"Localized JSON migration marker is missing from {relative}.")

    core_path = assets_dir / "xbox-catalogue-core.js"
    if not core_path.is_file():
        raise RuntimeError("Xbox catalogue core is missing after localized JSON migration.")
    core = core_path.read_text(encoding="utf-8")
    for lang in ("de", "fr", "es"):
        filename = f"xbox-game-pass-ultimate-{lang}-descriptions.json"
        if filename not in core or not (assets_dir / filename).is_file():
            raise RuntimeError(f"Canonical localized description JSON is missing: {filename}")
        try:
            payload = json.loads((assets_dir / filename).read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Canonical localized description JSON is invalid: {filename}") from exc
        entries = payload.get("games") if isinstance(payload, dict) else None
        if not isinstance(entries, dict) or not any(
            isinstance(value, dict) and str(value.get("description") or "").strip()
            for value in entries.values()
        ):
            raise RuntimeError(f"Canonical localized description JSON has no descriptions: {filename}")

    # The old maps may not be referenced by any active template or runtime file.
    stale_references = []
    text_extensions = {".js", ".njk", ".css", ".html", ".json", ".liquid"}
    for source in theme_dir.rglob("*"):
        if not source.is_file() or source.suffix.lower() not in text_extensions:
            continue
        if source.name in {
            "xbox-catalogue-publish-manifest.json",
            "xbox-catalogue-local-data-manifest.json",
        }:
            # These manifests are audit/provenance metadata. They may record the
            # name of a retired source, but do not load or execute it at runtime.
            continue
        try:
            body = source.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for filename in legacy_names:
            if re.search(re.escape(filename) + r"(?![A-Za-z0-9_])", body):
                stale_references.append(f"{source.relative_to(theme_dir).as_posix()} -> {filename}")
    if stale_references:
        raise RuntimeError("Legacy localized JS maps are still referenced: " + "; ".join(stale_references))

    return {
        "valid": True,
        "patched_templates": migrated,
        "validated_templates": existing_migrations,
        "json_locale_maps": ["de", "fr", "es"],
        "legacy_js_references": 0,
        "legacy_files_to_delete": present_legacy,
    }



def compact_json(path: Path) -> tuple[str, str, dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return text, digest, payload


def compact_json_asset(path: Path) -> int:
    """Minify a JSON asset copy, preserving the decoded JSON value exactly."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    previous_size = path.stat().st_size
    path.write_text(compact, encoding="utf-8")
    return previous_size - len(compact.encode("utf-8"))


def replace_one(text: str, pattern: str, replacement: str, label: str) -> str:
    updated, count = re.subn(pattern, replacement, text, count=1, flags=re.MULTILINE)
    if count == 1:
        return updated
    if replacement in text:
        return text
    raise RuntimeError(f"Could not safely patch {label}: expected exactly one matching source expression.")


def find_js_statement_end(text: str, expression_start: int) -> int:
    """Find a top-level JavaScript semicolon, respecting nested expressions."""
    paren = brace = bracket = 0
    quote = None
    escaped = False
    line_comment = False
    block_comment = False
    template_expr_depth = 0
    i = expression_start

    while i < len(text):
        char = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""

        if line_comment:
            if char == "\n":
                line_comment = False
            i += 1
            continue
        if block_comment:
            if char == "*" and nxt == "/":
                block_comment = False
                i += 2
            else:
                i += 1
            continue
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            elif quote == "`" and char == "$" and nxt == "{":
                template_expr_depth += 1
                brace += 1
                i += 2
                continue
            i += 1
            continue

        if char == "/" and nxt == "/":
            line_comment = True
            i += 2
            continue
        if char == "/" and nxt == "*":
            block_comment = True
            i += 2
            continue
        if char in ("'", '"', "`"):
            quote = char
            escaped = False
        elif char == "(":
            paren += 1
        elif char == ")":
            paren -= 1
        elif char == "{":
            brace += 1
        elif char == "}":
            brace -= 1
            if template_expr_depth and brace < template_expr_depth:
                template_expr_depth = 0
        elif char == "[":
            bracket += 1
        elif char == "]":
            bracket -= 1
        elif char == ";" and paren == 0 and brace == 0 and bracket == 0:
            return i + 1

        i += 1

    raise RuntimeError("Could not locate the end of the added-dates JavaScript expression.")


def patch_core(core_path: Path) -> None:
    text = core_path.read_text(encoding="utf-8")
    endpoint_pattern = r"const endpoint\s*=\s*['\"]https://raw[.]githubusercontent[.]com/sausainias-dev/xbox-essential-sync/main/xbox-essential[.]json[^'\"]*['\"]\s*;"
    endpoint_replacement = "const endpoint = new URL('xbox-essential.json', catalogueAssetBase || window.location.href).href;"
    text, endpoint_count = re.subn(endpoint_pattern, endpoint_replacement, text, count=1)
    if endpoint_count == 0:
        endpoint_declaration = re.search(r"(?m)^\s*(?:const|let|var)\s+endpoint\s*=", text)
        if endpoint_declaration and "xbox-essential.json" not in text[endpoint_declaration.start():endpoint_declaration.start() + 1200]:
            raise RuntimeError("SellAuth catalogue core has an unknown endpoint; refusing to publish.")

    declaration = re.search(r"(?m)^(\s*)(?:const|let|var)\s+addedDatesPromise\s*=", text)
    if declaration:
        indent = declaration.group(1)
        statement_start = declaration.start()
        expression_start = declaration.end()
        statement_end = find_js_statement_end(text, expression_start)
        replacement = (
            indent + "const addedDatesPromise = catalogueAssetBase\n"
            + indent + "  ? requestJson(new URL('xbox-catalogue-added-dates.json', catalogueAssetBase).href, { cache: 'force-cache' }, 9000)\n"
            + indent + "      .catch(() => ({ games: {} }))\n"
            + indent + "  : Promise.resolve({ games: {} });"
        )
        text = text[:statement_start] + replacement + text[statement_end:]
    else:
        external_dates = re.compile(
            r"(['\"])https://sausainias-dev[.]github[.]io/xbox-essential-sync/xbox-essential-added-dates[.]json(?:\?[^'\"]*)?\1"
        )
        text = external_dates.sub(
            "new URL('xbox-catalogue-added-dates.json', catalogueAssetBase || window.location.href).href",
            text,
        )

    if "sausainias-dev.github.io/xbox-essential-sync/xbox-essential-added-dates.json" in text:
        raise RuntimeError("External GitHub Pages data URL remains in catalogue core.")
    if "raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json" in text:
        raise RuntimeError("External GitHub catalogue URL remains in catalogue core.")

    delivery_anchor = "  const catalogueDeliveryEndpoints = ["
    loader_marker = "SUBLI_CATALOGUE_CHUNK_LOADER_V1"
    if delivery_anchor in text or loader_marker in text:
        loader = r"""  /* SUBLI_CATALOGUE_CHUNK_LOADER_V1 */
  async function requestCataloguePayload(url, options = {}, timeoutMs = 15000) {
    const payload = await requestJson(url, options, timeoutMs);
    const descriptors = payload && payload.catalogue_chunks;
    if (!Array.isArray(descriptors) || !descriptors.length) return payload;
    const groups = await Promise.all(descriptors.map(async (descriptor, index) => {
      if (!descriptor || typeof descriptor.file !== 'string' ||
          !/^xbox-catalogue-shard-\d+\.json$/.test(descriptor.file)) {
        throw new Error('Invalid Microsoft catalogue shard descriptor');
      }
      const chunkUrl = new URL(descriptor.file, url);
      if (descriptor.sha256) chunkUrl.searchParams.set('v', String(descriptor.sha256).slice(0, 16));
      const chunk = await requestJson(chunkUrl.href, options, timeoutMs);
      if (!chunk || !Array.isArray(chunk.games) || chunk.games.length !== Number(descriptor.game_count)) {
        throw new Error('Microsoft catalogue shard ' + (index + 1) + ' failed validation');
      }
      return chunk.games;
    }));
    const games = groups.flat();
    if (games.length !== Number(payload.catalogue_chunk_game_count)) {
      throw new Error('Microsoft catalogue shards do not match the manifest game count');
    }
    const complete = { ...payload, games };
    delete complete.catalogue_chunks;
    delete complete.catalogue_chunk_game_count;
    delete complete.catalogue_payload_sha256;
    delete complete.catalogue_asset_schema;
    return complete;
  }

"""
        if loader_marker not in text:
            if text.count(delivery_anchor) != 1:
                raise RuntimeError("Could not safely locate catalogue delivery endpoints for shard loader.")
            text = text.replace(delivery_anchor, loader + delivery_anchor, 1)
        if text.count("await requestCataloguePayload(delivery.url, {") == 0:
            text, replaced = re.subn(
                r"await requestJson\(delivery\.url,\s*\{",
                "await requestCataloguePayload(delivery.url, {",
                text,
            )
            if replaced != 2:
                raise RuntimeError("Expected both catalogue delivery paths to use the shard-aware loader.")
        if text.count("await requestCataloguePayload(delivery.url, {") != 2:
            raise RuntimeError("Both catalogue delivery paths must use the shard-aware loader.")
        text = text.replace(
            "'microsoft-xbox-game-pass-v1'",
            "'microsoft-xbox-game-pass-v2'",
        )

    core_path.write_text(text, encoding="utf-8")


def patch_upcoming(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    pattern = r"  const endpoint = root\.dataset\.feedUrl \|\|\s*'https://raw[.]githubusercontent[.]com/sausainias-dev/xbox-essential-sync/main/upcoming-game-pass-games[.]json[^']*';"
    replacement = (
        "  const currentUpcomingScript = document.currentScript || "
        "Array.from(document.scripts || []).reverse().find(script => "
        "/upcoming-game-pass-games(?:-lt)?\\.js(?:[?#]|$)/i.test(script.src || ''));\n"
        "  const endpoint = currentUpcomingScript && currentUpcomingScript.src\n"
        "    ? new URL('upcoming-game-pass-games.json', currentUpcomingScript.src).href\n"
        "    : new URL('/assets/upcoming-game-pass-games.json', window.location.origin).href;"
    )
    text, count = re.subn(pattern, replacement, text, count=1)
    if count == 0:
        endpoint_declaration = re.search(r"(?m)^\s*const endpoint\s*=", text)
        if endpoint_declaration and "upcoming-game-pass-games.json" not in text[endpoint_declaration.start():endpoint_declaration.start() + 1600]:
            raise RuntimeError(f"Unknown Upcoming feed endpoint in {path.name}; refusing to publish.")
    if "raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/upcoming-game-pass-games.json" in text:
        raise RuntimeError(f"External GitHub upcoming feed remains in {path.name}.")
    path.write_text(text, encoding="utf-8")


def patch_custom_js(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    pattern = r"const endpoint\s*=\s*['\"]https://raw[.]githubusercontent[.]com/sausainias-dev/xbox-essential-sync/main/xbox-essential[.]json[^'\"]*['\"]\s*;"
    replacement = "const endpoint = new URL('xbox-essential.json', window.subliAssetBase || window.location.href).href;"
    text, count = re.subn(pattern, replacement, text, count=1)
    if count == 0:
        endpoint_declaration = re.search(r"(?m)^\s*(?:const|let|var)\s+endpoint\s*=", text)
        if endpoint_declaration and "xbox-essential.json" not in text[endpoint_declaration.start():endpoint_declaration.start() + 1200]:
            raise RuntimeError("SellAuth custom.js has an unknown catalogue endpoint; refusing to publish.")
    if "raw.githubusercontent.com/sausainias-dev/xbox-essential-sync/main/xbox-essential.json" in text:
        raise RuntimeError("External GitHub catalogue refresh URL remains in custom.js.")

    check_key = "  const CHECK_KEY = 'subli-microsoft-catalogue-last-check-v1';"
    loader_marker = "SUBLI_CATALOGUE_CHUNK_REFRESH_V1"
    if check_key in text or loader_marker in text:
        loader = r"""  /* SUBLI_CATALOGUE_CHUNK_REFRESH_V1 */
  async function subliFetchCataloguePayload(url, options, timeoutMs) {
    const payload = await subliFetchJsonWithTimeout(url, options, timeoutMs);
    const descriptors = payload && payload.catalogue_chunks;
    if (!Array.isArray(descriptors) || !descriptors.length) return payload;
    const groups = await Promise.all(descriptors.map(async (descriptor, index) => {
      if (!descriptor || typeof descriptor.file !== 'string' ||
          !/^xbox-catalogue-shard-\d+\.json$/.test(descriptor.file)) {
        throw new Error('Invalid Microsoft catalogue shard descriptor');
      }
      const chunkUrl = new URL(descriptor.file, url);
      if (descriptor.sha256) chunkUrl.searchParams.set('v', String(descriptor.sha256).slice(0, 16));
      const chunk = await subliFetchJsonWithTimeout(chunkUrl.href, options, timeoutMs);
      if (!chunk || !Array.isArray(chunk.games) || chunk.games.length !== Number(descriptor.game_count)) {
        throw new Error('Microsoft catalogue shard ' + (index + 1) + ' failed validation');
      }
      return chunk.games;
    }));
    const games = groups.flat();
    if (games.length !== Number(payload.catalogue_chunk_game_count)) {
      throw new Error('Microsoft catalogue shards do not match the manifest game count');
    }
    const complete = { ...payload, games };
    delete complete.catalogue_chunks;
    delete complete.catalogue_chunk_game_count;
    delete complete.catalogue_payload_sha256;
    delete complete.catalogue_asset_schema;
    return complete;
  }

"""
        if loader_marker not in text:
            if check_key not in text:
                raise RuntimeError("Could not safely locate the catalogue auto-refresh loader.")
            text = text.replace(
                check_key,
                loader + "  const CHECK_KEY = 'subli-microsoft-catalogue-last-check-v2';",
                1,
            )
        else:
            text = text.replace(check_key, "  const CHECK_KEY = 'subli-microsoft-catalogue-last-check-v2';")
        if text.count("await subliFetchCataloguePayload(delivery, {") == 0:
            text, replaced = re.subn(
                r"await subliFetchJsonWithTimeout\(delivery,\s*\{",
                "await subliFetchCataloguePayload(delivery, {",
                text,
            )
            if replaced != 1:
                raise RuntimeError("Could not switch the catalogue auto-refresh to the shard-aware loader.")
        if text.count("await subliFetchCataloguePayload(delivery, {") != 1:
            raise RuntimeError("The catalogue auto-refresh must use the shard-aware loader.")
    path.write_text(text, encoding="utf-8")


def patch_random_pick_template(text: str, path: Path) -> str:
    """Teach the editorial random-picks block to read the same sharded feed."""
    if "data-xgp-random" not in text:
        return text
    marker = "SUBLI_XGP_RANDOM_CHUNK_LOADER_V1"
    if marker in text:
        return text
    anchor = "  function platformLabels(platforms) {"
    call = "var payload = await fetchJson(liveUrl, 15000);"
    if text.count(anchor) != 1 or text.count(call) != 1:
        raise RuntimeError(f"Could not safely patch random-picks catalogue loader in {path}.")
    helper = r"""  /* SUBLI_XGP_RANDOM_CHUNK_LOADER_V1 */
  async function fetchCatalogueJson(url, timeoutMs) {
    var payload = await fetchJson(url, timeoutMs);
    var descriptors = payload && payload.catalogue_chunks;
    if (!Array.isArray(descriptors) || !descriptors.length) return payload;
    var groups = await Promise.all(descriptors.map(async function (descriptor, index) {
      if (!descriptor || typeof descriptor.file !== 'string' ||
          !/^xbox-catalogue-shard-\d+\.json$/.test(descriptor.file)) {
        throw new Error('Invalid Microsoft catalogue shard descriptor');
      }
      var chunkUrl = new URL(descriptor.file, url);
      if (descriptor.sha256) chunkUrl.searchParams.set('v', String(descriptor.sha256).slice(0, 16));
      var chunk = await fetchJson(chunkUrl.href, timeoutMs);
      if (!chunk || !Array.isArray(chunk.games) || chunk.games.length !== Number(descriptor.game_count)) {
        throw new Error('Microsoft catalogue shard ' + (index + 1) + ' failed validation');
      }
      return chunk.games;
    }));
    var games = groups.reduce(function (all, group) { return all.concat(group); }, []);
    if (games.length !== Number(payload.catalogue_chunk_game_count)) {
      throw new Error('Microsoft catalogue shards do not match the manifest game count');
    }
    var complete = Object.assign({}, payload, { games: games });
    delete complete.catalogue_chunks;
    delete complete.catalogue_chunk_game_count;
    delete complete.catalogue_payload_sha256;
    delete complete.catalogue_asset_schema;
    return complete;
  }

"""
    text = text.replace(anchor, helper + anchor, 1)
    text = text.replace(call, "var payload = await fetchCatalogueJson(liveUrl, 15000);", 1)
    return text


def patch_localized_description_preload(theme_dir: Path) -> dict:
    """Use canonical DE/FR/ES JSON maps instead of duplicated preloaded JS maps."""
    marker = "SUBLI_LOCALIZED_JSON_MAPS_V1"
    pattern = re.compile(
        r"  const localizedMapUrls = \{[\s\S]*?"
        r"  document\.head\.appendChild\(mapScript\);\n\}\)\(\);"
    )
    patched_files = []
    for path in theme_dir.rglob("*.njk"):
        text = path.read_text(encoding="utf-8")
        if marker in text:
            continue
        match = pattern.search(text)
        if not match:
            continue
        block = match.group(0)
        core_match = re.search(r"  const coreUrl = ([^;]+);", block)
        if not core_match:
            raise RuntimeError(
                f"Localized description loader in {path} has no catalogue core URL; refusing to remove JS maps."
            )
        replacement = (
            "  /* SUBLI_LOCALIZED_JSON_MAPS_V1 */\n"
            "  // DE/FR/ES descriptions are fetched from the canonical JSON assets by the core.\n"
            "  // This removes older duplicate JS maps while retaining the richer localized text.\n"
            "  const coreUrl = " + core_match.group(1) + ";\n"
            "  const loadCore = () => {\n"
            "    if (window.__subliCatalogueCoreRequested) return;\n"
            "    window.__subliCatalogueCoreRequested = true;\n"
            "    const script = document.createElement('script');\n"
            "    script.src = coreUrl;\n"
            "    script.async = false;\n"
            "    document.head.appendChild(script);\n"
            "  };\n"
            "  loadCore();\n"
            "})();"
        )
        text = text[:match.start()] + replacement + text[match.end():]
        path.write_text(text, encoding="utf-8")
        patched_files.append(path.relative_to(theme_dir).as_posix())
    return {"patched_templates": patched_files, "json_locale_maps": ["de", "fr", "es"]}


def patch_theme_templates(theme_dir: Path) -> None:
    for path in theme_dir.rglob("*.njk"):
        text = path.read_text(encoding="utf-8")
        original = text

        feed_replacement = 'data-feed-url="' + "{{ 'upcoming-game-pass-games.json' | assetUrl }}" + '"'
        live_replacement = 'data-live-url="' + "{{ 'xbox-essential.json' | assetUrl }}" + '"'

        text = re.sub(
            r'data-feed-url="https://raw[.]githubusercontent[.]com/sausainias-dev/xbox-essential-sync/main/upcoming-game-pass-games[.]json[^"]*"',
            lambda _match: feed_replacement,
            text,
        )
        text = re.sub(
            r'data-live-url="https://raw[.]githubusercontent[.]com/sausainias-dev/xbox-essential-sync/main/xbox-essential[.]json[^"]*"',
            lambda _match: live_replacement,
            text,
        )
        text = patch_random_pick_template(text, path)
        # GitHub Pages preconnect is unnecessary when feeds are SellAuth-local.
        text = re.sub(
            r"\s*\{% if _usesXboxFeed %\}.*?<link rel=\"preconnect\" href=\"https://sausainias-dev[.]github[.]io\" crossorigin\s*/>.*?\{% endif %\}\s*",
            "",
            text,
            flags=re.DOTALL,
        )
        if "raw.githubusercontent.com/sausainias-dev/xbox-essential-sync" in text:
            raise RuntimeError(f"External GitHub data URL remains in SellAuth template: {path}")
        if text != original:
            path.write_text(text, encoding="utf-8")


def version_asset_references(theme_dir: Path) -> None:
    """Use content hashes for JSON/JS asset URLs so unchanged files stay cached."""
    assets_dir = theme_dir / "assets"
    sources = list(theme_dir.rglob("*.js")) + list(theme_dir.rglob("*.njk"))

    json_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        for path in assets_dir.rglob("*.json")
    }
    locale_map_names = [
        f"xbox-game-pass-ultimate-{lang}-descriptions.json"
        for lang in ("de", "fr", "es")
    ]
    locale_map_version = None
    if all(name in json_hashes for name in locale_map_names):
        locale_map_version = hashlib.sha256(
            "".join(json_hashes[name] for name in locale_map_names).encode("ascii")
        ).hexdigest()[:16]

    def replace_asset_url(text: str, filename: str, digest: str) -> str:
        # Nunjucks assetUrl expression, with or without an existing version.
        expression = re.escape("{{ '" + filename + "' | assetUrl }}")
        pattern = re.compile("(" + expression + r")(?:\?v=[^\"'\s]*)?")
        text = pattern.sub(lambda match: match.group(1) + "?v=" + digest, text)

        # JavaScript strings that build a URL relative to the current theme asset base.
        url_pattern = re.compile(r"(new URL\(\s*['\"])" + re.escape(filename) + r"(['\"]\s*,)")
        text = url_pattern.sub(lambda match: match.group(1) + filename + "?v=" + digest + match.group(2), text)

        # Existing relative filename?v=... references in JS and Nunjucks.
        query_pattern = re.compile(
            r"(" + re.escape(filename) + r"\?v=)[^'\"\s)]+"
        )
        text = query_pattern.sub(lambda match: match.group(1) + digest, text)
        return text

    for source in sources:
        text = source.read_text(encoding="utf-8")
        original = text
        for filename, digest in json_hashes.items():
            text = replace_asset_url(text, filename, digest)
        if locale_map_version:
            text = text.replace(
                "20261224-phase1-localized-maps-v1",
                locale_map_version,
            )
        if text != original:
            source.write_text(text, encoding="utf-8")

    # CSS files are versioned too: the Xbox catalogue stylesheet changes
    # whenever the Microsoft gallery or filter-panel presentation is updated.
    css_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        for path in assets_dir.rglob("*.css")
    }
    for source in theme_dir.rglob("*.njk"):
        text = source.read_text(encoding="utf-8")
        original = text
        for filename, digest in css_hashes.items():
            expression = re.escape("{{ '" + filename + "' | assetUrl }}")
            pattern = re.compile("(" + expression + r")(?:\?v=[^\"'\s]*)?")
            text = pattern.sub(lambda match: match.group(1) + "?v=" + digest, text)
        if text != original:
            source.write_text(text, encoding="utf-8")

    # Script URLs in templates are versioned from the final script content,
    # after their JSON dependencies already have their own hashes.
    script_hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()[:16]
        for path in assets_dir.rglob("*.js")
    }
    for source in theme_dir.rglob("*.njk"):
        text = source.read_text(encoding="utf-8")
        original = text
        for filename, digest in script_hashes.items():
            expression = re.escape("{{ '" + filename + "' | assetUrl }}")
            pattern = re.compile("(" + expression + r")(?:\?v=[^\"'\s]*)?")
            text = pattern.sub(lambda match: match.group(1) + "?v=" + digest, text)
        if text != original:
            source.write_text(text, encoding="utf-8")



def optimize_photo_webp_assets(assets_dir: Path, quality: int = 75) -> dict:
    """Re-encode only photographic WebP heroes/backgrounds; keep paths and dimensions."""
    if not 50 <= quality <= 90:
        raise ValueError("Photo WebP quality must be between 50 and 90.")

    optimized = []
    skipped = []
    bytes_saved = 0
    scanned = 0
    for path in sorted(assets_dir.rglob("*.webp")):
        name = path.name.lower()
        is_photo = (
            any(marker in name for marker in PHOTO_WEBP_MARKERS)
            or name.endswith(("-pc.webp", "-console.webp"))
        )
        if not is_photo:
            continue

        scanned += 1
        original = path.read_bytes()
        try:
            image_context = Image.open(io.BytesIO(original))
        except (UnidentifiedImageError, OSError) as exc:
            skipped.append({
                "file": path.relative_to(assets_dir).as_posix(),
                "reason": f"unreadable image payload ({type(exc).__name__}); original retained",
                "bytes": len(original),
            })
            continue

        with image_context as image:
            if image.format != "WEBP" or image.mode not in ("RGB", "L") or getattr(image, "n_frames", 1) != 1:
                skipped.append({
                    "file": path.relative_to(assets_dir).as_posix(),
                    "reason": f"unsupported image format/mode/frames ({image.format}/{image.mode}/{getattr(image, 'n_frames', 1)}); original retained",
                    "bytes": len(original),
                })
                continue
            original_size = image.size
            options = {"format": "WEBP", "quality": quality, "method": 6}
            for metadata_key in ("icc_profile", "exif", "xmp"):
                metadata = image.info.get(metadata_key)
                if metadata:
                    options[metadata_key] = metadata
            buffer = io.BytesIO()
            image.save(buffer, **options)

        compressed = buffer.getvalue()
        if len(compressed) >= len(original):
            skipped.append({
                "file": path.relative_to(assets_dir).as_posix(),
                "reason": "re-encoding did not reduce size; original retained",
                "bytes": len(original),
            })
            continue
        try:
            with Image.open(io.BytesIO(compressed)) as check:
                if check.format != "WEBP" or check.size != original_size:
                    raise RuntimeError(f"Optimized WebP failed format/dimension validation: {path}")
                check.verify()
        except (UnidentifiedImageError, OSError) as exc:
            raise RuntimeError(f"Optimized WebP failed integrity validation: {path}") from exc

        path.write_bytes(compressed)
        saved = len(original) - len(compressed)
        bytes_saved += saved
        optimized.append({
            "file": path.relative_to(assets_dir).as_posix(),
            "before_bytes": len(original),
            "after_bytes": len(compressed),
            "saved_bytes": saved,
            "dimensions": list(original_size),
        })

    return {
        "scanned_photo_assets": scanned,
        "optimized_photo_assets": len(optimized),
        "bytes_saved": bytes_saved,
        "quality": quality,
        "skipped_assets": skipped,
        "files": optimized,
    }


def remove_retired_theme_assets(assets_dir: Path) -> dict:
    """Delete only the explicitly audited, unreferenced legacy theme assets."""
    removed = []
    bytes_saved = 0
    for filename, metadata in RETIRED_THEME_ASSETS.items():
        path = assets_dir / filename
        if not path.is_file():
            continue
        before = path.stat().st_size
        path.unlink()
        removed.append({
            "file": filename,
            "before_bytes": before,
            "bytes_saved": before,
            "replacement_asset": metadata["replacement_asset"],
        })
        bytes_saved += before

    return {
        "removed_files": len(removed),
        "bytes_saved": bytes_saved,
        "files": removed,
        "deletions": len(removed),
    }

def validate_retired_theme_assets_unreferenced(theme_dir: Path) -> None:
    """Refuse to retire a legacy asset while active theme code references its filename."""
    retired_names = tuple(RETIRED_THEME_ASSETS)
    text_extensions = {".js", ".njk", ".css", ".html", ".json", ".liquid"}
    for source in theme_dir.rglob("*"):
        if not source.is_file() or source.suffix.lower() not in text_extensions:
            continue
        # These manifests record source ownership and retirement history.
        # They are data/provenance documents, not runtime consumers of old assets.
        if source.name in retired_names or source.name in {
            "xbox-catalogue-publish-manifest.json",
            "xbox-catalogue-local-data-manifest.json",
        }:
            continue
        try:
            content = source.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for filename in retired_names:
            if re.search(re.escape(filename) + r"(?![A-Za-z0-9_])", content):
                matching_lines = [
                    f"{line_number}: {line[:500]}"
                    for line_number, line in enumerate(content.splitlines(), start=1)
                    if filename in line
                ][:5]
                raise RuntimeError(
                    f"Refusing to retire {filename}: it is still referenced by "
                    f"{source.relative_to(theme_dir)}. Matching lines: {matching_lines}"
                )


def estimate_theme_storage_bytes(theme_dir: Path) -> dict:
    """Estimate SellAuth's serialized theme footprint, including binary Base64 expansion."""
    files = [path for path in theme_dir.rglob("*") if path.is_file()]
    raw_bytes = sum(path.stat().st_size for path in files)
    binary_extensions = {
        ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico",
        ".woff", ".woff2", ".ttf", ".otf",
    }
    binary_bytes = sum(
        path.stat().st_size for path in files
        if path.suffix.lower() in binary_extensions
    )
    base64_bytes = 4 * ((binary_bytes + 2) // 3)
    overhead = base64_bytes - binary_bytes
    return {
        "theme_file_count": len(files),
        "theme_raw_bytes": raw_bytes,
        "theme_binary_bytes": binary_bytes,
        "theme_binary_base64_overhead_bytes": overhead,
        "theme_serialized_estimate_bytes": raw_bytes + overhead,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme-dir", required=True, type=Path)
    args = parser.parse_args()

    theme_dir = args.theme_dir
    assets = theme_dir / "assets"
    if not (theme_dir / "layouts" / "master.njk").is_file() or not assets.is_dir():
        raise SystemExit(f"SellAuth theme was not pulled completely: {theme_dir}")

    theme_asset_dir = ROOT / "theme-assets"
    copied_theme_assets = []
    for name in THEME_ASSETS:
        source = theme_asset_dir / name
        if not source.is_file():
            raise SystemExit(f"Canonical SellAuth theme asset is missing: {source}")
        shutil.copy2(source, assets / name)
        copied_theme_assets.append(name)

    editorial_dir = ROOT / "data" / "editorial"
    copied_editorial = []
    required_editorial_assets = ("xbox-catalogue-gamepass-dlc.json",)
    missing_required = [name for name in required_editorial_assets if not (editorial_dir / name).is_file()]
    if missing_required:
        raise SystemExit(
            "Required Microsoft Game Pass DLC feed is missing: " + ", ".join(missing_required)
        )

    for name in EDITORIAL_ASSETS:
        source = editorial_dir / name
        if source.is_file():
            shutil.copy2(source, assets / name)
            copied_editorial.append(name)

    # The source-of-truth files remain pretty-printed in Git for review.
    # Minify only the SellAuth copies to reduce the theme's 20 MB storage usage.
    bytes_saved = 0
    for name in copied_editorial:
        if name.endswith(".json"):
            bytes_saved += compact_json_asset(assets / name)

    # Interface locale files live outside assets/ in SellAuth themes. Git is the
    # authority after the one-time importer, so restore those files on every push.
    editorial_locales = editorial_dir / "locales"
    theme_locales = theme_dir / "locales"
    copied_locales = []
    if editorial_locales.is_dir():
        theme_locales.mkdir(parents=True, exist_ok=True)
        for source in sorted(editorial_locales.glob("*.json")):
            shutil.copy2(source, theme_locales / source.name)
            copied_locales.append(source.name)
            bytes_saved += compact_json_asset(theme_locales / source.name)

    catalogue_path = ROOT / "xbox-essential.json"
    upcoming_path = ROOT / "upcoming-game-pass-games.json"
    if not catalogue_path.is_file() or not upcoming_path.is_file():
        raise SystemExit("Validated local catalogue output files are missing.")

    catalogue_text, catalogue_sha, catalogue = compact_json(catalogue_path)
    upcoming_text, upcoming_sha, upcoming = compact_json(upcoming_path)
    updated_at = catalogue.get("updated_at") or datetime.now(timezone.utc).isoformat()
    digits = re.sub(r"[^0-9]", "", str(updated_at))[:14] or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    version = digits.ljust(14, "0")

    # Keep every Microsoft fact and media field intact while respecting SellAuth's
    # 5 MB per-file upload limit. The theme receives a tiny manifest and ordered shards.
    catalogue_assets = write_chunked_catalogue_assets(catalogue, assets, catalogue_sha)
    (assets / "upcoming-game-pass-games.json").write_text(upcoming_text, encoding="utf-8")

    photo_optimization = optimize_photo_webp_assets(assets)
    patch_core(assets / "xbox-catalogue-core.js")
    patch_upcoming(assets / "upcoming-game-pass-games.js")
    patch_upcoming(assets / "upcoming-game-pass-games-lt.js")
    patch_custom_js(assets / "custom.js")
    patch_theme_templates(theme_dir)
    localized_json_migration = patch_localized_description_preload(theme_dir)
    patch_catalogue_theme(theme_dir)
    validate_retired_theme_assets_unreferenced(theme_dir)
    shard_validation = validate_chunked_catalogue_assets(catalogue, assets, catalogue_sha)
    localized_json_validation = validate_localized_description_migration(
        theme_dir, assets, localized_json_migration
    )
    retired_asset_cleanup = remove_retired_theme_assets(assets)
    version_asset_references(theme_dir)

    storage_estimate = estimate_theme_storage_bytes(theme_dir)
    largest_theme_files = sorted(
        (
            {
                "file": path.relative_to(theme_dir).as_posix(),
                "bytes": path.stat().st_size,
            }
            for path in theme_dir.rglob("*")
            if path.is_file()
        ),
        key=lambda item: item["bytes"],
        reverse=True,
    )[:30]
    print(json.dumps({
        "theme_storage_preflight": storage_estimate,
        "retired_asset_cleanup": retired_asset_cleanup,
        "largest_theme_files": largest_theme_files,
    }, ensure_ascii=False, indent=2))
    if storage_estimate["theme_raw_bytes"] > MAX_THEME_STORAGE_RAW_BYTES:
        raise RuntimeError(
            "SellAuth theme raw files exceed the safe 19 MB upload budget: "
            f"{storage_estimate['theme_raw_bytes']:,} bytes "
            f"(binary_base64_overhead={storage_estimate['theme_binary_base64_overhead_bytes']:,} is informational; "
            "binary files use the official multipart upload path). "
            f"Audited legacy assets removed: {retired_asset_cleanup['bytes_saved']:,} bytes. "
            "See the theme_storage_preflight report above for the largest remaining files."
        )

    oversized_assets = [
        path.relative_to(assets).as_posix()
        for path in assets.rglob("*")
        if path.is_file() and path.stat().st_size > MAX_SELLAUTH_THEME_ASSET_BYTES
    ]
    if oversized_assets:
        raise RuntimeError(
            "SellAuth asset(s) exceed the safe 5 MB upload limit: " + ", ".join(oversized_assets)
        )

    # Final hard gate: all browser catalogue feeds must resolve to theme assets.
    for source in list(theme_dir.rglob("*.js")) + list(theme_dir.rglob("*.njk")):
        body = source.read_text(encoding="utf-8")
        if "raw.githubusercontent.com/sausainias-dev/xbox-essential-sync" in body:
            raise RuntimeError(f"External GitHub catalogue URL remains in SellAuth theme: {source}")
        if "sausainias-dev.github.io/xbox-essential-sync" in body:
            raise RuntimeError(f"External GitHub Pages catalogue URL remains in SellAuth theme: {source}")

    manifest = {
        "schema_version": 1,
        "catalogue_source": "Subli.one persistent local catalogue",
        "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "catalogue": {
            "file": "xbox-essential.json",
            "sha256": catalogue_sha,
            "manifest_sha256": catalogue_assets["manifest_sha256"],
            "asset_schema": "sharded-v1",
            "game_count": len(catalogue.get("games", [])),
            "chunk_count": len(catalogue_assets["chunks"]),
            "chunks": catalogue_assets["chunks"],
            "record_count": catalogue.get("local_catalogue", {}).get("record_count"),
        },
        "upcoming": {
            "file": "upcoming-game-pass-games.json",
            "sha256": upcoming_sha,
            "game_count": len(upcoming.get("games", [])),
        },
        "editorial_assets_copied": copied_editorial,
        "theme_assets_copied": copied_theme_assets,
        "retired_theme_assets": retired_asset_cleanup,
        "retired_asset_delete_allowlist": sorted(item["file"] for item in retired_asset_cleanup["files"]),
        "localized_json_migration": localized_json_migration,
        "localized_json_validation": localized_json_validation,
        "shard_validation": shard_validation,
        "interface_locales_copied": copied_locales,
        "rollback_source": "GitHub main commit history for xbox-essential.json and upcoming-game-pass-games.json",
        "retention_policy": "No backup copies of retired assets are retained; only explicitly allowlisted, unreferenced legacy files are removed. Unknown remote-only files stop the publish. Catalogue rollback uses Git history.",
    }
    (assets / "xbox-catalogue-publish-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    validate_retired_theme_assets_unreferenced(theme_dir)

    print(json.dumps({
        "theme_dir": str(theme_dir),
        "version": version,
        "catalogue_games": len(catalogue.get("games", [])),
        "upcoming_games": len(upcoming.get("games", [])),
        "catalogue_source_bytes": catalogue_assets["source_bytes"],
        "catalogue_manifest_bytes": catalogue_assets["manifest_bytes"],
        "catalogue_chunk_count": len(catalogue_assets["chunks"]),
        "catalogue_chunks": catalogue_assets["chunks"],
        "largest_theme_asset_bytes": max((path.stat().st_size for path in assets.rglob("*") if path.is_file()), default=0),
        "photo_optimization": photo_optimization,
        "retired_asset_cleanup": retired_asset_cleanup,
        "theme_storage_estimate": storage_estimate,
        "upcoming_bytes": len(upcoming_text.encode("utf-8")),
        "editorial_assets_copied": copied_editorial,
        "interface_locales_copied": copied_locales,
        "immutable_snapshots_added": 0,
        "rollback_source": "GitHub main commit history",
        "editorial_json_bytes_saved": bytes_saved,
        "theme_assets_bytes": sum(path.stat().st_size for path in assets.rglob("*") if path.is_file()),
        "remote_data_feeds": "disabled; all catalogue JSON is read from SellAuth theme assets",
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
