#!/usr/bin/env python3
"""Convert the private-owner GitHub game-enrichment issue form into local data."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "data" / "editorial" / "manual-game-enrichment.json"
LOCALES = ("lt", "en", "de", "fr", "es")


def section(body: str, heading: str) -> str:
    pattern = rf"(?ms)^### {re.escape(heading)}\s*\n(.*?)(?=^### |\Z)"
    match = re.search(pattern, body)
    if not match:
        return ""
    value = match.group(1).strip()
    if value in ("_No response_", "No response", "_No response_"):
        return ""
    return value


def parse_number(value: str, label: str) -> float | None:
    value = value.strip().replace(",", ".")
    if not value:
        return None
    try:
        number = float(value)
    except ValueError as exc:
        raise ValueError(f"{label}: įrašyk skaičių valandomis.") from exc
    if number <= 0 or number > 50000:
        raise ValueError(f"{label}: reikšmė turi būti tarp 0 ir 50000 valandų.")
    return int(number) if number.is_integer() else number


def yes_no(value: str) -> bool | None:
    value = value.strip().casefold()
    if value in ("yes", "taip", "true", "1", "y"):
        return True
    if value in ("no", "ne", "false", "0", "n"):
        return False
    return None


def parse_dlc(value: str) -> list[dict]:
    items = []
    for line_number, line in enumerate(value.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 2:
            raise ValueError(
                f"DLC eilutė {line_number}: naudok formatą "
                "Pavadinimas | slug | URL | metai | reikia pagrindinio žaidimo | atskiras plėtinys."
            )
        name, slug = parts[:2]
        if not name or not slug:
            raise ValueError(f"DLC eilutė {line_number}: pavadinimas ir slug privalomi.")
        item = {"name": name, "slug": slug}
        if len(parts) > 2 and parts[2]:
            parsed = urlparse(parts[2])
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError(f"DLC eilutė {line_number}: URL turi būti https:// nuoroda.")
            item["url"] = parts[2]
        if len(parts) > 3 and parts[3]:
            if not parts[3].isdigit() or not (1970 <= int(parts[3]) <= 2100):
                raise ValueError(f"DLC eilutė {line_number}: netinkami metai.")
            item["year"] = int(parts[3])
        if len(parts) > 4:
            item["requires_base_game"] = yes_no(parts[4])
        if len(parts) > 5:
            item["standalone_expansion"] = yes_no(parts[5]) is True
        items.append(item)
    return items


def parse_issue(issue: dict) -> tuple[str, dict]:
    body = str(issue.get("body") or "")
    pid = section(body, "Product ID (Xbox Store ID)").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{8,32}", pid):
        raise ValueError("Neteisingas arba nenurodytas Xbox Product ID.")

    entry: dict = {}
    playtime = {}
    for heading, key in (
        ("Pagrindinė istorija (val.)", "main_story_hours"),
        ("Istorija + papildomas turinys (val.)", "main_plus_extras_hours"),
        ("100 % / completionist (val.)", "completionist_hours"),
    ):
        parsed = parse_number(section(body, heading), heading)
        if parsed is not None:
            playtime[key] = parsed
    for heading, key in (
        ("Įvertinimo metodas", "estimate_type"),
        ("Trukmės šaltinio URL", "source_url"),
        ("Patikimumas", "confidence"),
        ("Patikrinta data", "last_verified"),
    ):
        value = section(body, heading)
        if value:
            playtime[key] = value
    if playtime:
        if playtime.get("source_url"):
            parsed = urlparse(playtime["source_url"])
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError("Trukmės šaltinio URL turi būti https:// nuoroda.")
        entry["playtime"] = playtime

    descriptions = {}
    for locale, heading in (
        ("lt", "Lietuviškas aprašymas"),
        ("en", "Angliškas aprašymas"),
        ("de", "Vokiškas aprašymas"),
        ("fr", "Prancūziškas aprašymas"),
        ("es", "Ispaniškas aprašymas"),
    ):
        value = section(body, heading)
        if value:
            if len(value) > 20000:
                raise ValueError(f"{heading}: daugiausia 20000 simbolių.")
            descriptions[locale] = value
    if descriptions:
        entry["descriptions"] = descriptions

    fields = {}
    for heading, key in (
        ("Žaidimo režimai (kableliais)", "game_modes"),
        ("Žaidimo stilius / žymos (kableliais)", "game_style"),
    ):
        value = section(body, heading)
        if value:
            fields[key] = [part.strip() for part in value.split(",") if part.strip()]
    for heading, key in (
        ("Trailerio URL", "trailer_url"),
        ("Gameplay URL", "gameplay_url"),
        ("Redakcinės pastabos", "local_notes"),
    ):
        value = section(body, heading)
        if value:
            fields[key] = value

    seo_title = section(body, "SEO puslapio pavadinimas")
    seo_description = section(body, "SEO meta aprašymas")
    if seo_title or seo_description:
        fields["seo"] = {}
        if seo_title:
            fields["seo"]["title"] = seo_title
        if seo_description:
            fields["seo"]["meta_description"] = seo_description

    if fields:
        entry["fields"] = fields

    dlc = parse_dlc(section(body, "DLC / plėtiniai (po vieną eilutėje)"))
    if dlc:
        entry["dlc"] = dlc

    if not entry:
        raise ValueError("Nenurodyta jokių duomenų, kuriuos galima išsaugoti.")
    entry["name"] = section(body, "Žaidimo pavadinimas")
    entry["issue"] = {
        "number": issue.get("number"),
        "url": issue.get("html_url"),
        "author": (issue.get("user") or {}).get("login"),
    }
    return pid, entry


def merge_preserving_empty(old: dict, new: dict) -> dict:
    result = json.loads(json.dumps(old))
    for key, value in new.items():
        if key == "issue":
            result[key] = value
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_preserving_empty(result[key], value)
        elif key == "dlc" and isinstance(value, list):
            existing = result.get(key) if isinstance(result.get(key), list) else []
            merged = list(existing)
            positions = {
                str(item.get("slug") or item.get("canonical_content_id") or item.get("name")): index
                for index, item in enumerate(merged) if isinstance(item, dict)
            }
            for item in value:
                if not isinstance(item, dict):
                    continue
                identity = str(item.get("slug") or item.get("canonical_content_id") or item.get("name"))
                if identity in positions:
                    index = positions[identity]
                    merged[index] = merge_preserving_empty(merged[index], item)
                else:
                    positions[identity] = len(merged)
                    merged.append(item)
            result[key] = merged
        elif value not in (None, "", [], {}):
            result[key] = value
    return result


def apply_issue(event_path: Path, output_path: Path = DEFAULT_PATH) -> dict:
    event = json.loads(event_path.read_text(encoding="utf-8"))
    issue = event.get("issue") or {}
    actor = (issue.get("user") or {}).get("login")
    if actor != "sausainias-dev":
        raise ValueError("Duomenų papildymo formą gali pateikti tik saugyklos savininkas.")
    if not str(issue.get("title") or "").startswith("[Game data]"):
        raise ValueError("Neteisingas formos pavadinimas.")

    pid, incoming = parse_issue(issue)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        payload = json.loads(output_path.read_text(encoding="utf-8"))
    else:
        payload = {"schema_version": 1, "updated_at": None, "policy": {}, "games": {}}
    if not isinstance(payload.get("games"), dict):
        raise ValueError("Manual enrichment failo games struktūra neteisinga.")

    old = payload["games"].get(pid, {})
    payload["games"][pid] = merge_preserving_empty(old, incoming)
    payload["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload.setdefault("schema_version", 1)
    payload.setdefault("policy", {
        "ownership": "Manual and assistant-owned editorial overlay; Microsoft must never overwrite it."
    })
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "product_id": pid,
        "game_name": incoming.get("name") or pid,
        "sections_updated": [key for key in ("playtime", "descriptions", "fields", "dlc") if key in incoming],
        "dlc_added": len(incoming.get("dlc") or []),
        "updated_at": payload["updated_at"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    try:
        result = apply_issue(args.event, args.output)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"::error::{exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
