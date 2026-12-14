# Usage

Quick CLI synopsis. Run `op.py --help` for the same output with full descriptions, or `op.py --examples` for a built-in example list.

```text
op.py -m|-c [options] SOURCE_DIR DEST_DIR     file photos
op.py -O [options] TARGET                     refresh the cache and exit
op.py --similar-report FILE.csv TARGET        list same and similar photos
op.py --audit-redirect DIR [options] TARGET   check a duplicates folder
```

## Positional arguments

| Argument     | When required                                       | Notes |
|--------------|-----------------------------------------------------|-------|
| `SOURCE_DIR` | Required for copy/move; **omit** with `--cache-only`, `--similar-report`, `--audit-redirect`. | Scanned recursively. |
| `DEST_DIR`   | Required for copy/move; with the three options above, the existing collection. | Created if missing. |

## Options

| Flag | Long form | Purpose |
|------|-----------|---------|
| `-m` | `--move`               | Move files (mutually exclusive with `-c`). |
| `-c` | `--copy`               | Copy files (mutually exclusive with `-m`). |
| `-j EXT` | `--extensions EXT` | Comma-separated extensions to process, no dots. Default: **all** types. |
| `-v` | `--verbose`            | Verbose logging to `events.log`. |
| `-x {yes,no,fs}` | `--exifOnly` | How to handle files without EXIF: `yes` (default, skip them) / `no` (process, fall back to filesystem date) / `fs` (only process files without EXIF, using filesystem date). |
| `-d` | `--dryrun`             | Simulate; photos are not touched. The cache, `events.log` and missing directories are still created. |
| `-D MODE` | `--duplicate-handling` | `skip` / `overwrite` / `rename` / `content` / `interactive` / `redirect`. See [duplicate-handling.md](duplicate-handling.md). |
| `-N` | `--no-comprehensive-check` | Skip the target-wide SHA-256 check. Only a file occupying the destination name is compared (by content). Faster on huge target trees. |
| `-R DIR` | `--redirect-dir`       | Directory for duplicates in `-D redirect` mode and for refused photos. Flat, no date folders. Best placed outside the target [default: `Duplicates`]. |
| | `--conflict-dir DIR` | Directory for name conflicts in `-D redirect` mode: incoming files whose name is taken by a *different* file [default: `NameConflicts`]. |
| | `--image-match MODE` | `off` (default) / `pixels` / `similar`: also compare the decoded picture. See [image-matching.md](image-matching.md). |
| | `--similar-report FILE.csv` | List groups of same and similar photos and exit. |
| | `--import-fingerprints FILE` | With `-O`: load fingerprints computed elsewhere. |
| | `--workers N` | Decoding threads for `--image-match` [default: 4]. |
| | `--removed-list FILE` | Refuse photos that were removed on purpose. See [removed-photos.md](removed-photos.md). |
| | `--accept-removed` | With `--removed-list`: file them anyway, for this run. |
| | `--audit-redirect DIR` | Check which files in DIR the target really holds, and exit. Moves nothing. |
| | `--audit-report FILE.csv` | With `--audit-redirect`: write the result for every file. |
| `-K WORD` | `--duplicate-keyword` | Keyword inserted into duplicate filenames [default: `duplicate`]. |
| `-C DIR` | `--cache-dir`          | Where to put `.orgphoto_cache.db`. Default: target dir. Useful when target is on slow storage. |
| `-B` | `--benchmark`          | Print hash cache build timing and hit rate to stdout. |
| `-O` | `--cache-only`         | Build/refresh the hash cache and exit — no copy or move. See [performance.md](performance.md#scheduled-cache-refresh). Incompatible with `-m`/`-c`/`-d`/`-N`. |
|      | `--no-fast-exif`       | Disable exifread; route all files through hachoir. |
|      | `--examples`           | Print usage examples and exit. |
|      | `--version`            | Print version and exit. |

## Defaults at a glance

- No `-m` / `-c` / `-O` → prompts for dry-run confirmation.
- No `-j` → all file types processed.
- `-x yes` → skip files without EXIF.
- `-D skip` → safest duplicate handling.
- Comprehensive SHA-256 checking is **on by default**; disable with `-N` only for very large targets where you don't need content-based dedup.
- Fast EXIF via exifread is **on by default**; disable with `--no-fast-exif` only if exifread misbehaves on your files.

## See also

- [usage-examples.md](usage-examples.md) — 40+ worked examples.
- [duplicate-handling.md](duplicate-handling.md) — every `-D MODE` explained.
- [performance.md](performance.md) — when to use `-N`, `-O`, `-C`, and `-B`.
