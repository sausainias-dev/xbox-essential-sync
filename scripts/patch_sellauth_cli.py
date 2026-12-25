#!/usr/bin/env python3
"""Patch SellAuth Theme CLI for audited legacy deletions and binary-safe uploads.

The official CLI uploads changed files before deleting removed files. This patch
allows only the exact, reference-audited legacy asset allowlist, fails on every
other remote-only file, and replaces the old catalogue manifest before uploading
its larger shards so SellAuth's transient storage limit is not exceeded.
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

NEW = """  // Allow deletion only for the exact audited legacy assets below.
  // Every other missing remote file means the pull was incomplete and aborts before mutation.
  const allowedDeletes = new Set([
    'assets/xbox-essential-20261225002310.json',
    'assets/xbox-catalogue-fallback.json',
    'assets/xbox-game-pass-ultimate-lt-catalog.json',
    'assets/upcoming-game-pass-games-20261225002310.json',
    'assets/upcoming-game-pass-games-20261225004710.json',
    'assets/upcoming-game-pass-games-20261225005106.json',
    'assets/xbox-game-pass-ultimate-de-descriptions.js',
    'assets/xbox-game-pass-ultimate-fr-descriptions.js',
    'assets/xbox-game-pass-ultimate-es-descriptions.js'
  ]);
  for (const file in remoteFiles) {
    if (!localFiles[file]) {
      if (!allowedDeletes.has(file)) {
        throw new Error(`Refusing to publish: remote SellAuth file is missing locally and is not on the audited delete allowlist: ${file}`);
      }
      deletes.push(file);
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

UPLOAD_NEW = """  // Upload runtime code/templates first. They support both the old full catalogue
  // and the new sharded manifest, and migrate locale pages away from legacy JS maps.
  // Delete the exact approved legacy assets next to release storage, then replace
  // the old multi-megabyte feed before uploading new catalogue shards.
  const uploadPriority = file => {
    if (/\\.(?:js|njk|css)$/i.test(file)) return 0;
    if (file === 'assets/xbox-essential.json') return 1;
    if (/^assets\\/xbox-catalogue-shard-\\d{3}\\.json$/.test(file)) return 2;
    return 3;
  };
  uploads.sort((a, b) => uploadPriority(a) - uploadPriority(b) || a.localeCompare(b));

  const uploadFile = async file => {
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
  };

  const runtimeUploads = uploads.filter(file => uploadPriority(file) === 0);
  const dataUploads = uploads.filter(file => uploadPriority(file) !== 0);

  for (const file of runtimeUploads) {
    await uploadFile(file);
  }

  // At this point the migrated templates no longer reference these old JS maps.
  // Any unapproved remote-only path was rejected by the preflight guard above.
  for (const file of deletes) {
    const folder = path.dirname(file);
    const fileName = path.basename(file);
    const folderName = folder === '.' ? 'root' : folder;
    await api.deleteFile(themeId, folderName, fileName);
    if (onProgress) onProgress('delete', file);
  }

  for (const file of dataUploads) {
    await uploadFile(file);
  }"""


DELETE_OLD = """  // Delete removed
  for (const file of deletes) {
    const folder = path.dirname(file);
    const fileName = path.basename(file);

    const folderName = folder === '.' ? 'root' : folder;

    await api.deleteFile(themeId, folderName, fileName);

    if (onProgress) onProgress('delete', file);
  }"""

DELETE_NEW = """  // Legacy deletes are deliberately executed between runtime and data uploads.
  // See the staged upload block above; do not add a second delete pass here.
"""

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

    if "deleteFiles are staged" not in text and "Legacy deletes are deliberately executed between runtime and data uploads." not in text:
        if text.count(DELETE_OLD) != 1:
            raise RuntimeError(
                "SellAuth Theme CLI delete implementation changed; refusing to run an unverified delete order."
            )
        text = text.replace(DELETE_OLD, DELETE_NEW, 1)

    if "remote SellAuth file is missing locally" not in text:
        raise RuntimeError("The SellAuth no-delete preflight guard was not installed.")
    if "api.uploadFile(themeId, folderName, fullPath)" not in text:
        raise RuntimeError("The SellAuth binary-safe multipart upload path was not installed.")
    if "allowedDeletes" not in text or "assets/xbox-game-pass-ultimate-de-descriptions.js" not in text:
        raise RuntimeError("SellAuth CLI exact legacy-asset deletion allowlist was not installed.")
    if "Legacy deletes are deliberately executed between runtime and data uploads." not in text:
        raise RuntimeError("SellAuth CLI staged legacy-delete order was not installed.")
    if "const runtimeUploads = uploads.filter" not in text or "const dataUploads = uploads.filter" not in text:
        raise RuntimeError("SellAuth CLI runtime/data upload phases were not installed.")

    path.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sync_module", type=Path)
    args = parser.parse_args()
    if not args.sync_module.is_file():
        raise SystemExit(f"SellAuth Theme CLI sync module was not found: {args.sync_module}")
    patch_cli(args.sync_module)
    print("SellAuth Theme CLI audited-delete guard, ordered uploads and binary-safe upload path are active.")


if __name__ == "__main__":
    main()
