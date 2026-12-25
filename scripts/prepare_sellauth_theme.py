#!/usr/bin/env python3
"""Prepare a pulled SellAuth theme with validated local catalogue assets.

The script adds/updates local assets and feed URLs, never removes theme files,
minifies JSON copies without changing data, and relies on Git history for
immutable rollback versions rather than duplicating multi-megabyte snapshots.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
EDITORIAL_ASSETS = (
    "xbox-catalogue-local-metadata.json",
    "xbox-catalogue-playtime.json",
    "xbox-catalogue-fallback.json",
    "xbox-catalogue-added-dates.json",
    "xbox-ea-play-verified-overlay.json",
    "xbox-catalogue-dlc-index.json",
    "xbox-catalogue-data-contract.json",
    "xbox-catalogue-local-data-manifest.json",
    "xbox-game-pass-ultimate-lt-catalog.json",
    "xbox-game-pass-ultimate-lt-descriptions.json",
    "xbox-game-pass-ultimate-en-descriptions.json",
    "xbox-game-pass-ultimate-de-descriptions.json",
    "xbox-game-pass-ultimate-fr-descriptions.json",
    "xbox-game-pass-ultimate-es-descriptions.json",
    "xbox-game-pass-ultimate-pl-descriptions.json",
    "xbox-game-pass-ultimate-it-descriptions.json",
    "xbox-game-pass-ultimate-nl-descriptions.json",
    "xbox-game-pass-ultimate-pt-descriptions.json",
    "xbox-game-pass-ultimate-de-descriptions.js",
    "xbox-game-pass-ultimate-es-descriptions.js",
    "xbox-game-pass-ultimate-fr-descriptions.js",
    "upcoming-game-pass-games-lt-descriptions.json",
    "upcoming-translations-en.json",
    "upcoming-translations-de.json",
    "upcoming-translations-fr.json",
    "upcoming-translations-es.json",
)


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
        # A previously published/local-first theme is already valid. If it
        # declares an endpoint, require it to point at the local catalogue.
        endpoint_declaration = re.search(r"(?m)^\s*(?:const|let|var)\s+endpoint\s*=", text)
        if endpoint_declaration and "xbox-essential.json" not in text[endpoint_declaration.start():endpoint_declaration.start() + 1200]:
            raise RuntimeError("SellAuth catalogue core has an unknown endpoint; refusing to publish.")

    # Some SellAuth theme revisions do not contain the historical dates loader.
    # If it exists, replace the whole initializer. If a standalone obsolete URL
    # exists, redirect that expression to the local theme asset. Absence of both
    # is valid; the final external-feed hard gate still checks the entire theme.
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

    # The active theme previously tried a jsDelivr copy of the GitHub feed if
    # the SellAuth-local asset was unavailable. The catalogue must now have one
    # delivery origin: the current SellAuth theme asset.
    text = re.sub(
        r"(?m)^\s*// jsDelivr serves the exact same repository file\.\n"
        r"\s*// It is a delivery mirror,\n"
        r"\s*// not a second source of catalogue data or a separate membership authority\.\n",
        "",
        text,
    )
    text = re.sub(
        r"(?m)^\s*const endpointMirror\s*=\s*['\"]https://cdn[.]jsdelivr[.]net/gh/sausainias-dev/xbox-essential-sync@main/xbox-essential[.]json[^'\"]*['\"]\s*;\s*\n?",
        "",
        text,
    )
    text, delivery_count = re.subn(
        r"const catalogueDeliveryEndpoints\s*=\s*\[\s*"
        r"\{\s*url:\s*endpoint,\s*label:\s*['\"][^'\"]+['\"]\s*\},\s*"
        r"\{\s*url:\s*endpointMirror,\s*label:\s*['\"][^'\"]+['\"]\s*\}\s*\];",
        "const catalogueDeliveryEndpoints = [\n    { url: endpoint, label: 'sellauth-theme-asset' }\n  ];",
        text,
        count=1,
    )
    if "endpointMirror" in text or "cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync" in text:
        raise RuntimeError("External jsDelivr catalogue mirror remains in catalogue core.")
    core_path.write_text(text, encoding="utf-8")




def patch_dlc_catalogue(core_path: Path) -> None:
    """Connect the separate Microsoft Durable DLC feed to the existing DLC filter/modal."""
    text = core_path.read_text(encoding="utf-8")

    def replace_once(old: str, new: str, label: str) -> None:
        nonlocal text
        count = text.count(old)
        if count == 1:
            text = text.replace(old, new, 1)
        elif count == 0 and new in text:
            return
        else:
            raise RuntimeError(
                f"Could not safely patch DLC catalogue {label}: expected one source expression, found {count}."
            )

    replace_once(
        "    const list = Array.isArray(data.games) ? data.games : null;\n"
        "    if (!list || !list.length || list.some(game => !game || !String(game.name || '').trim() || !Array.isArray(game.plans))) return false;",
        "    const list = Array.isArray(data.games) ? data.games : null;\n"
        "    if (!list || !list.length || list.some(game => !game || !String(game.name || '').trim() || !Array.isArray(game.plans))) return false;\n"
        "    const dlcList = data.dlc == null ? [] : (Array.isArray(data.dlc) ? data.dlc : null);\n"
        "    if (!dlcList) return false;\n"
        "    if (data.dlc_count !== undefined && Number(data.dlc_count) !== dlcList.length) return false;\n"
        "    const seenDlcProductIds = new Set();\n"
        "    if (dlcList.some(row => {\n"
        "      const id = String(row && row.product_id || '').trim().toUpperCase();\n"
        "      if (!id || row.entity_type !== 'dlc' || row.is_dlc !== true || String(row.product_type || '').toLowerCase() !== 'durable' || !Array.isArray(row.plans) || !row.plans.length || seenDlcProductIds.has(id)) return true;\n"
        "      seenDlcProductIds.add(id);\n"
        "      return false;\n"
        "    })) return false;",
        "source schema parity",
    )

    replace_once(
        "  let games = [];\n"
        "  let planGames = [];\n"
        "  let uniquePlanGames = [];",
        "  let games = [];\n"
        "  let dlcGames = [];\n"
        "  let planGames = [];\n"
        "  let uniquePlanGames = [];\n"
        "  let uniquePlanDlcGames = [];",
        "DLC working sets",
    )

    replace_once(
        "  const platformScopedPlanGames = () => {\n"
        "    const selected = platformFilter ? platformFilter.value : 'all';\n"
        "    return uniquePlanGames.filter(game => platformMatches(game, selected));\n"
        "  };",
        "  const platformScopedPlanGames = () => {\n"
        "    const selected = platformFilter ? platformFilter.value : 'all';\n"
        "    const source = filter === 'dlc' ? uniquePlanDlcGames : uniquePlanGames;\n"
        "    return source.filter(game => platformMatches(game, selected));\n"
        "  };",
        "platform-scoped DLC population",
    )

    replace_once(
        "      const count = option.value === 'all'\n"
        "        ? uniquePlanGames.length\n"
        "        : uniquePlanGames.filter(game => platformMatches(game, option.value)).length;",
        "      const source = filter === 'dlc' ? uniquePlanDlcGames : uniquePlanGames;\n"
        "      const count = option.value === 'all'\n"
        "        ? source.length\n"
        "        : source.filter(game => platformMatches(game, option.value)).length;",
        "platform counts",
    )

    replace_once(
        "  const uniqueGamesByIdentity = items => {\n"
        "    const seen = new Set();\n"
        "    return items.filter(game => {\n"
        "      const key = gameIdentity(game);\n"
        "      if (!key || key === '|') return true;\n"
        "      if (seen.has(key)) return false;\n"
        "      seen.add(key);\n"
        "      return true;\n"
        "    });\n"
        "  };",
        "  const uniqueGamesByIdentity = items => {\n"
        "    const seen = new Set();\n"
        "    return items.filter(game => {\n"
        "      const key = gameIdentity(game);\n"
        "      if (!key || key === '|') return true;\n"
        "      if (seen.has(key)) return false;\n"
        "      seen.add(key);\n"
        "      return true;\n"
        "    });\n"
        "  };\n"
        "\n"
        "  // DLC uses Microsoft Product IDs as identity; same-title editions must not collapse.\n"
        "  const uniqueDlcGamesByProductId = items => {\n"
        "    const seen = new Set();\n"
        "    return items.filter(game => {\n"
        "      const key = String(game && (game.product_id || (Array.isArray(game.product_ids) && game.product_ids[0])) || '').trim().toUpperCase();\n"
        "      if (!key || seen.has(key)) return false;\n"
        "      seen.add(key);\n"
        "      return true;\n"
        "    });\n"
        "  };",
        "DLC product identity",
    )

    replace_once(
        "      games = Array.isArray(data) ? data : (data.games || []);\n"
        "      root.dataset.catalogueMembershipSource = 'microsoft-live-only';",
        "      games = Array.isArray(data) ? data : (data.games || []);\n"
        "      dlcGames = Array.isArray(data && data.dlc) ? data.dlc : [];\n"
        "      root.dataset.catalogueDlcRecords = String(dlcGames.length);\n"
        "      root.dataset.catalogueMembershipSource = 'microsoft-live-only';",
        "DLC source loading",
    )

    replace_once(
        "      planGames = games.filter(inPlan);\n"
        "      uniquePlanGames = uniqueGamesByIdentity(planGames);",
        "      planGames = games.filter(inPlan);\n"
        "      uniquePlanGames = uniqueGamesByIdentity(planGames);\n"
        "      uniquePlanDlcGames = uniqueDlcGamesByProductId(dlcGames.filter(inPlan));\n"
        "      root.dataset.planDlcRecords = String(uniquePlanDlcGames.length);",
        "plan-specific DLC set",
    )

    replace_once(
        "    let output = uniquePlanGames.filter(game => {",
        "    const source = filter === 'dlc' ? uniquePlanDlcGames : uniquePlanGames;\n"
        "    let output = source.filter(game => {",
        "DLC filter population",
    )

    replace_once(
        "    const planTotal = uniquePlanGames.length;",
        "    const planTotal = filter === 'dlc' ? uniquePlanDlcGames.length : uniquePlanGames.length;",
        "DLC status total",
    )

    replace_once(
        "    root.querySelectorAll('[data-xbox-filter]').forEach(b =>\\n"
        "      b.classList.toggle('is-active', b.dataset.xboxFilter === value)\\n"
        "    );\\n"
        "    render();",
        "    root.querySelectorAll('[data-xbox-filter]').forEach(b =>\\n"
        "      b.classList.toggle('is-active', b.dataset.xboxFilter === value)\\n"
        "    );\\n"
        "    configurePlatformControls();\\n"
        "    configureDurationControls();\\n"
        "    renderGenres();\\n"
        "    render();",
        "filter switch controls",
    )

    replace_once(
        "    root.querySelector('[data-xbox-genre=\\\"all\\\"]')?.classList.add('is-active');\\n"
        "    genreList?.querySelectorAll('[data-xbox-genre]')?.forEach(button => button.classList.remove('is-active'));\\n"
        "    visible = 24;",
        "    root.querySelector('[data-xbox-genre=\\\"all\\\"]')?.classList.add('is-active');\\n"
        "    genreList?.querySelectorAll('[data-xbox-genre]')?.forEach(button => button.classList.remove('is-active'));\\n"
        "    configurePlatformControls();\\n"
        "    configureDurationControls();\\n"
        "    renderGenres();\\n"
        "    visible = 24;",
        "reset filter controls",
    )

    replace_once(
        "      let game = games.find(item => item.url === open.dataset.xboxOpen || item.name === open.dataset.xboxOpen);",
        "      let game = games.find(item => item.url === open.dataset.xboxOpen || item.name === open.dataset.xboxOpen) ||\n"
        "        dlcGames.find(item => item.url === open.dataset.xboxOpen || item.name === open.dataset.xboxOpen);",
        "DLC modal lookup",
    )

    replace_once(
        "      de:{'Main story':'Hauptgeschichte','Campaign chapters':'Kampagnenkapitel','Genres':'Genres','Game modes':'Spielmodi','Game style':'Spielstil','Developer':'Entwickler','Publisher':'Publisher','Platforms':'Plattformen','Available on':'Verfügbar in','Added':'Hinzugefügt','Leaves':'Wird entfernt','Content type':'Inhaltstyp'},\n"
        "      fr:{'Main story':'Histoire principale','Campaign chapters':'Chapitres de campagne','Genres':'Genres','Game modes':'Modes de jeu','Game style':'Style de jeu','Developer':'Développeur','Publisher':'Éditeur','Platforms':'Plateformes','Available on':'Disponible avec','Added':'Ajouté','Leaves':'Retiré','Content type':'Type de contenu'},\n"
        "      es:{'Main story':'Historia principal','Campaign chapters':'Capítulos de campaña','Genres':'Géneros','Game modes':'Modos de juego','Game style':'Estilo de jeu','Developer':'Desarrollador','Publisher':'Editor','Platforms':'Plataformas','Available on':'Disponible en','Added':'Añadido','Leaves':'Se retira','Content type':'Tipo de contenido'}",
        "      de:{'Main story':'Hauptgeschichte','Campaign chapters':'Kampagnenkapitel','Genres':'Genres','Game modes':'Spielmodi','Game style':'Spielstil','Developer':'Entwickler','Publisher':'Publisher','Platforms':'Plattformen','Available on':'Verfügbar in','Added':'Hinzugefügt','Leaves':'Wird entfernt','Content type':'Inhaltstyp','Base game':'Basisspiel'},\n"
        "      fr:{'Main story':'Histoire principale','Campaign chapters':'Chapitres de campagne','Genres':'Genres','Game modes':'Modes de jeu','Game style':'Style de jeu','Developer':'Développeur','Publisher':'Éditeur','Platforms':'Plateformes','Available on':'Disponible avec','Added':'Ajouté','Leaves':'Retiré','Content type':'Type de contenu','Base game':'Jeu de base'},\n"
        "      es:{'Main story':'Historia principal','Campaign chapters':'Capítulos de campaña','Genres':'Géneros','Game modes':'Modos de juego','Game style':'Estilo de jeu','Developer':'Desarrollador','Publisher':'Editor','Platforms':'Plataformas','Available on':'Disponible en','Added':'Añadido','Leaves':'Se retira','Content type':'Tipo de contenido','Base game':'Juego base'}",
        "parent game labels",
    )

    replace_once(
        "    details.innerHTML =",
        "    const baseGameId = String(game.base_game_product_id || '').trim().toUpperCase();\n"
        "    const linkedBaseGame = baseGameId ? games.find(item =>\n"
        "      String(item.product_id || '').trim().toUpperCase() === baseGameId ||\n"
        "      (Array.isArray(item.source_product_ids) && item.source_product_ids.some(id => String(id).trim().toUpperCase() === baseGameId))\n"
        "    ) : null;\n"
        "    const baseGameName = String(game.base_game_name || (linkedBaseGame && linkedBaseGame.name) || '').trim();\n"
        "    const baseGameUrl = safeGameMediaUrl(game.base_game_url || (linkedBaseGame && linkedBaseGame.url));\n"
        "    const baseGameLabel = isLithuanianUltimate || catalogPageLocale === 'lt' ? 'Pagrindinis žaidimas' :\n"
        "      (localizedDetailLabels[catalogPageLocale] || {})['Base game'] || 'Base game';\n"
        "    const baseGameMarkup = baseGameName ? '<div class=\"sa-xbox-detail-row\"><span>' + esc(baseGameLabel) + '</span><strong>' +\n"
        "      (baseGameUrl ? '<a href=\"' + esc(baseGameUrl) + '\" target=\"_blank\" rel=\"noopener noreferrer\">' + esc(baseGameName) + '</a>' : esc(baseGameName)) +\n"
        "      '</strong></div>' : '';\n"
        "\n"
        "    details.innerHTML =",
        "DLC parent game detail link",
    )

    replace_once(
        "      (isDlcGame(game) ? detailRow(label('Content type','Turinio tipas'), 'DLC') : '') +\n"
        "      detailRow(label('Genres','Žanrai'), genresOf(game).map(displayGenre)) +",
        "      (isDlcGame(game) ? detailRow(label('Content type','Turinio tipas'), 'DLC') : '') +\n"
        "      baseGameMarkup +\n"
        "      detailRow(label('Genres','Žanrai'), genresOf(game).map(displayGenre)) +",
        "DLC parent game detail rendering",
    )

    replace_once(
        "      'main_story_hours','main_story_hours_display','main_story_hours_type',\n"
        "      'main_story_hours_estimate_type','playtime_estimate_type','is_dlc',\n"
        "      'estimated_playtime_min_hours','estimated_playtime_max_hours',\n"
        "      'estimated_average_playtime_hours','early_access_initial_content_hours',\n"
        "      'main_plus_extras_hours','main_plus_extras_hours_type','main_plus_extras_hours_estimate_type',\n"
        "      'completionist_hours','completionist_hours_type','completionist_hours_estimate_type',\n"
        "      'cover_url','description','description_en'",
        "      'main_story_hours','main_story_hours_display','main_story_hours_type',\n"
        "      'main_story_hours_estimate_type','playtime_estimate_type',\n"
        "      'estimated_playtime_min_hours','estimated_playtime_max_hours',\n"
        "      'estimated_average_playtime_hours','early_access_initial_content_hours',\n"
        "      'main_plus_extras_hours','main_plus_extras_hours_type','main_plus_extras_hours_estimate_type',\n"
        "      'completionist_hours','completionist_hours_type','completionist_hours_estimate_type'",
        "local metadata Microsoft ownership",
    )

    replace_once(
        "          'main_plus_extras_hours','main_plus_extras_hours_type',\n"
        "          'completionist_hours','completionist_hours_type','estimated_playtime_min_hours',\n"
        "          'estimated_playtime_max_hours','estimated_average_playtime_hours','is_dlc'",
        "          'main_plus_extras_hours','main_plus_extras_hours_type',\n"
        "          'completionist_hours','completionist_hours_type','estimated_playtime_min_hours',\n"
        "          'estimated_playtime_max_hours','estimated_average_playtime_hours'",
        "regional playtime DLC classification",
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

    text = re.sub(
        r"const\s+endpointMirror\s*=\s*['\"]https://cdn[.]jsdelivr[.]net/gh/sausainias-dev/xbox-essential-sync@main/xbox-essential[.]json[^'\"]*['\"]\s*;",
        "",
        text,
    )
    text, delivery_count = re.subn(
        r"for\s*\(const delivery of \[endpoint,\s*endpointMirror\]\)",
        "for (const delivery of [endpoint])",
        text,
        count=1,
    )
    if "endpointMirror" in text or "cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync" in text:
        raise RuntimeError("External jsDelivr catalogue mirror remains in custom.js.")
    path.write_text(text, encoding="utf-8")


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
        # GitHub Pages preconnect is unnecessary when feeds are SellAuth-local.
        text = re.sub(
            r"\s*\{% if _usesXboxFeed %\}.*?<link rel=\"preconnect\" href=\"https://sausainias-dev[.]github[.]io\" crossorigin\s*/>.*?\{% endif %\}\s*",
            "",
            text,
            flags=re.DOTALL,
        )
        if "raw.githubusercontent.com/sausainias-dev/xbox-essential-sync" in text:
            raise RuntimeError(f"External GitHub data URL remains in SellAuth template: {path}")
        if "cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync" in text:
            raise RuntimeError(f"External GitHub CDN data URL remains in SellAuth template: {path}")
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme-dir", required=True, type=Path)
    args = parser.parse_args()

    theme_dir = args.theme_dir
    assets = theme_dir / "assets"
    if not (theme_dir / "layouts" / "master.njk").is_file() or not assets.is_dir():
        raise SystemExit(f"SellAuth theme was not pulled completely: {theme_dir}")

    editorial_dir = ROOT / "data" / "editorial"
    copied_editorial = []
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

    # Stable aliases are used by the storefront. Previous catalogue versions
    # remain recoverable from Git history; do not upload another 2.5 MB duplicate
    # on every sync. Existing SellAuth snapshots are deliberately left untouched.
    (assets / "xbox-essential.json").write_text(catalogue_text, encoding="utf-8")
    (assets / "upcoming-game-pass-games.json").write_text(upcoming_text, encoding="utf-8")

    patch_core(assets / "xbox-catalogue-core.js")
    patch_dlc_catalogue(assets / "xbox-catalogue-core.js")
    patch_upcoming(assets / "upcoming-game-pass-games.js")
    patch_upcoming(assets / "upcoming-game-pass-games-lt.js")
    patch_custom_js(assets / "custom.js")
    patch_theme_templates(theme_dir)
    version_asset_references(theme_dir)

    # Final hard gate: all browser catalogue feeds must resolve to theme assets.
    for source in list(theme_dir.rglob("*.js")) + list(theme_dir.rglob("*.njk")):
        body = source.read_text(encoding="utf-8")
        if "raw.githubusercontent.com/sausainias-dev/xbox-essential-sync" in body:
            raise RuntimeError(f"External GitHub catalogue URL remains in SellAuth theme: {source}")
        if "sausainias-dev.github.io/xbox-essential-sync" in body:
            raise RuntimeError(f"External GitHub Pages catalogue URL remains in SellAuth theme: {source}")
        if "cdn.jsdelivr.net/gh/sausainias-dev/xbox-essential-sync" in body:
            raise RuntimeError(f"External GitHub CDN catalogue URL remains in SellAuth theme: {source}")

    manifest = {
        "schema_version": 1,
        "catalogue_source": "Subli.one persistent local catalogue",
        "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "catalogue": {
            "file": "xbox-essential.json",
            "sha256": catalogue_sha,
            "game_count": len(catalogue.get("games", [])),
            "record_count": catalogue.get("local_catalogue", {}).get("record_count"),
        },
        "upcoming": {
            "file": "upcoming-game-pass-games.json",
            "sha256": upcoming_sha,
            "game_count": len(upcoming.get("games", [])),
        },
        "editorial_assets_copied": copied_editorial,
        "interface_locales_copied": copied_locales,
        "rollback_source": "GitHub main commit history for xbox-essential.json and upcoming-game-pass-games.json",
        "retention_policy": "Existing SellAuth snapshots are never removed; new rollback versions are retained in Git history to avoid duplicate theme storage.",
    }
    (assets / "xbox-catalogue-publish-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(json.dumps({
        "theme_dir": str(theme_dir),
        "version": version,
        "catalogue_games": len(catalogue.get("games", [])),
        "upcoming_games": len(upcoming.get("games", [])),
        "catalogue_bytes": len(catalogue_text.encode("utf-8")),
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
