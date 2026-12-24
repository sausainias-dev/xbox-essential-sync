#!/usr/bin/env python3
"""Patch SellAuth Theme CLI to fail before uploads when any remote file is absent locally.

The official CLI otherwise uploads changes and then deletes remote files that are
not present in the local theme directory. A fresh pull should make that deletion
set empty. This guard makes any incomplete pull a hard stop before mutations.
"""
from __future__ import annotations

import argparse
from pathlib import Path

OLD = """  // Deleted locally
  for (const file in remoteFiles) {
    if (!localFiles[file]) {
      deletes.push(file);
    }
  }"""

NEW = """  // Non-destructive guard: a missing local file means the theme pull was incomplete.
  // Stop before uploads or deletes; automated publishing must never delete theme files.
  for (const file in remoteFiles) {
    if (!localFiles[file]) {
      throw new Error(`Refusing to publish: remote SellAuth file is missing locally: ${file}`);
    }
  }"""


def patch_cli(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if "remote SellAuth file is missing locally" in text:
        return
    if text.count(OLD) != 1:
        raise RuntimeError(
            "SellAuth Theme CLI sync implementation changed; refusing to publish without "
            "a verified non-deleting preflight guard."
        )
    patched = text.replace(OLD, NEW, 1)
    if "remote SellAuth file is missing locally" not in patched:
        raise RuntimeError("The SellAuth no-delete preflight guard was not installed.")
    path.write_text(patched, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sync_module", type=Path)
    args = parser.parse_args()
    if not args.sync_module.is_file():
        raise SystemExit(f"SellAuth Theme CLI sync module was not found: {args.sync_module}")
    patch_cli(args.sync_module)
    print("SellAuth Theme CLI non-deleting preflight guard is active.")


if __name__ == "__main__":
    main()
