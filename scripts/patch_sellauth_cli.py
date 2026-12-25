#!/usr/bin/env python3
"""Patch SellAuth Theme CLI for no-delete sync and binary-safe theme uploads.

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


UPLOAD_OLD = """  // Upload changed/new
  for (const file of uploads) {
    const fullPath = path.join(localPath, file);
    const folder = path.dirname(file);
    const fileName = path.basename(file);

    const content = await fs.readFile(fullPath, 'utf-8');

    const folderName = folder === '.' ? 'root' : folder;

    await api.updateFile(themeId, folderName, fileName, content);

    if (onProgress) onProgress('upload', file);
  }"""

UPLOAD_NEW = """  // Upload changed/new. Binary files use the official multipart endpoint.
  // Never decode WebP/images/fonts as UTF-8: invalid byte sequences expand to
  // replacement characters and can exceed storage limits or corrupt the asset.
  for (const file of uploads) {
    const fullPath = path.join(localPath, file);
    const folder = path.dirname(file);
    const fileName = path.basename(file);
    const folderName = folder === '.' ? 'root' : folder;
    const isBinaryAsset = /\\.(?:png|jpe?g|gif|webp|avif|ico|woff2?|ttf|otf|eot|pdf|mp4|webm|mp3|ogg|wav)$/i.test(fileName);

    if (isBinaryAsset) {
      await api.uploadFile(themeId, folderName, fullPath);
    } else {
      const content = await fs.readFile(fullPath, 'utf-8');
      await api.updateFile(themeId, folderName, fileName, content);
    }

    if (onProgress) onProgress('upload', file);
  }"""


def patch_cli(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    if "remote SellAuth file is missing locally" not in text:
        if text.count(OLD) != 1:
            raise RuntimeError(
                "SellAuth Theme CLI sync implementation changed; refusing to publish without "
                "a verified non-deleting preflight guard."
            )
        text = text.replace(OLD, NEW, 1)

    if "api.uploadFile(themeId, folderName, fullPath)" not in text:
        if text.count(UPLOAD_OLD) != 1:
            raise RuntimeError(
                "SellAuth Theme CLI upload implementation changed; refusing to publish "
                "binary assets through the UTF-8 text endpoint."
            )
        text = text.replace(UPLOAD_OLD, UPLOAD_NEW, 1)

    if "remote SellAuth file is missing locally" not in text:
        raise RuntimeError("The SellAuth no-delete preflight guard was not installed.")
    if "api.uploadFile(themeId, folderName, fullPath)" not in text:
        raise RuntimeError("The SellAuth binary-safe multipart upload path was not installed.")
    if "deletes.push(file)" in text:
        raise RuntimeError("SellAuth CLI still contains the destructive remote deletion path.")

    path.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sync_module", type=Path)
    args = parser.parse_args()
    if not args.sync_module.is_file():
        raise SystemExit(f"SellAuth Theme CLI sync module was not found: {args.sync_module}")
    patch_cli(args.sync_module)
    print("SellAuth Theme CLI no-delete guard and binary-safe upload path are active.")


if __name__ == "__main__":
    main()
