# Duplicate Handling

orgphoto distinguishes two situations that older versions lumped together:

| Situation | How it is detected | What it means |
|-----------|--------------------|---------------|
| **Content duplicate** | Same SHA-256 hash as a file anywhere in the target tree | The same file is already in the collection. |
| **Name conflict** | The destination `YYYY_MM_DD/<name>` is taken by a file with a **different** hash | Two different files happen to share a name and date. **Not a duplicate.** |

Content identity is decided by SHA-256 and never by name. (With
[`--image-match`](image-matching.md), files showing exactly the same picture
also count as duplicates. With [`--removed-list`](removed-photos.md), photos
removed on purpose are refused.) Since v2.4.0 a name match on
its own never causes a file to be moved, renamed, replaced, or sent to the
duplicates folder. In a name conflict the file already in the target is left
exactly as it is, in every mode.

The `-D MODE` flag controls what happens to the incoming file. An unknown mode
is rejected at startup (exit code 2) before any file is touched.

---

## What each mode does

| Mode | Content duplicate (identical file already in target) | Name conflict (different file has the name) |
|------|------------------------------------------------------|---------------------------------------------|
| `skip` *(default)* | Incoming skipped. Target unchanged. | Incoming skipped and left in the source. Target unchanged. |
| `content` | Incoming skipped. Target unchanged. | Incoming stored beside the existing file as `<name>_duplicate.<ext>`. |
| `rename` | Incoming stored as `<name>_duplicate.<ext>`, or promoted (see below). | Incoming stored beside the existing file as `<name>_duplicate.<ext>`. |
| `overwrite` | Incoming stored as `<name>_duplicate.<ext>`. Nothing is overwritten. | Incoming stored as `<name>_duplicate.<ext>`. Nothing is overwritten. |
| `redirect` | Non-master copy goes to the redirect directory (`-R`). | Incoming goes to the **conflicts directory** (`--conflict-dir`). |
| `interactive` | Prompt: skip / overwrite / rename / Redirect. | Prompt: skip / keep both / conflicts folder. |

Notes:

- `_duplicate` is the default keyword; change it with `-K WORD`. If the name is
  taken, a counter is added: `_duplicate_001`, `_duplicate_002`, ...
- `overwrite` no longer replaces anything. Identical content needs no
  replacing, and different content is a different file. The mode is kept so
  existing scripts keep working; it now behaves like `rename` without
  promotion.
- As a last line of defence, orgphoto refuses to write over any existing
  destination file. If that ever triggers, the incoming file stays in the
  source and an error is logged.

### `-D skip` *(default)*

```bash
uv run op.py -c -D skip -j jpg source/ target/
```

The safest mode: the target is never changed by a duplicate or a conflict.
A name conflict is logged as `skipped - name conflict, different content`, so
search the log for `NAME CONFLICT` to find photos that were not imported.

### `-D content`

```bash
uv run op.py -c -D content -j jpg source/ target/
# photo.jpg with the same content     -> skipped
# photo.jpg with different content    -> photo_duplicate.jpg beside the existing photo.jpg
```

Keeps every unique file and no true duplicates.

### `-D rename`

```bash
uv run op.py -c -D rename -K backup -j jpg source/ target/
# photo.jpg -> photo_backup.jpg -> photo_backup_001.jpg
```

Keeps every incoming file, duplicates included.

### `-D redirect`

```bash
uv run op.py -m -D redirect -R /data/Dupes --conflict-dir /data/NameConflicts source/ target/
```

- True duplicates go to the redirect directory (`-R DIR`, default
  `<target>/Duplicates`). The layout there is **flat**: `Dupes/photo.jpg`,
  then `Dupes/photo_duplicate.jpg` if that name is taken.
- Name conflicts go to the conflicts directory (`--conflict-dir DIR`, default
  `<target>/NameConflicts`), under the date folder the file belongs to:
  `NameConflicts/2024_01_01/IMG_0001.jpg`, then `IMG_0001_001.jpg` if taken.
  These are unique photos waiting to be filed by hand, typically by renaming
  them and moving them into the matching date folder.
- Both options accept a path relative to the target or an absolute path. The
  conflicts directory is only created when the first conflict is filed, and
  never in a dry run.

Everything in the redirect directory has an identical copy in the target at
the time it was moved there. Nothing in the conflicts directory does.

### `-D interactive`

For a content duplicate:

```
Duplicate detected for: photo_copy.jpg
Target location: /target/2023_05_01/photo_copy.jpg
Content duplicates found at:
  - /target/2023_05_01/photo.jpg

Choose action:
  s) Skip this file
  o) Overwrite existing file(s)
  r) Rename with suffix
  R) Redirect to duplicates directory
Your choice [s/o/r/R]:
```

`r` and `R` are different answers (rename and redirect). Choosing `o` never
replaces the master; the incoming file is stored under a new name. `-R` sets
where `R` sends files.

For a name conflict:

```
Name conflict for: IMG_0001.jpg
A different file already exists at: /target/2024_01_01/IMG_0001.jpg
The two files have different content; this is not a duplicate.

Choose action:
  s) Skip this file (leave it in the source)
  k) Keep both (store the incoming file under a new name)
  c) Send the incoming file to the conflicts folder
Your choice [s/k/c]:
```

There is no overwrite choice for a name conflict.

---

## Master selection and promotion

When identical content is already in the target, [master selection](master-selection.md)
decides which copy has the better name. It only ever compares files with the
**same SHA-256**.

| Mode | Master is *existing* | Master is *incoming* |
|------|---------------------|----------------------|
| `skip`, `content` | Incoming skipped | Incoming skipped (no promotion) |
| `overwrite` | Incoming stored under a new name | Incoming stored under a new name (no promotion) |
| `rename` | Incoming stored under a new name | Existing renamed `_duplicate`, incoming takes its own name |
| `redirect` | Incoming to redirect dir | Existing to redirect dir, incoming takes its own name |
| `interactive` | Prompt | Existing to redirect dir, incoming takes its own name |

Two further rules:

- **A tie goes to the existing file.** Re-importing an identical file with the
  same name and date changes nothing in the target.
- **Promotion never displaces a different file.** If the incoming file's
  destination is held by a file with different content, the incoming file is
  treated as the non-master even if its name scores better.

---

## Comprehensive duplicate detection (SHA-256)

By default, orgphoto hashes every existing file in the target tree at startup
and checks each incoming file against the result. This catches content
duplicates regardless of filename.

The hash cache is persistent (`.orgphoto_cache.db` in the target dir),
validated via mtime+size on each run. Unchanged files are not rehashed. See
[performance.md](performance.md) for details and tuning.

Files that orgphoto places outside the target tree (a redirect or conflicts
directory on another path) are not added to the cache: they are not part of
the collection.

### Disabling

```bash
uv run op.py -c -N -D rename ...
```

`-N` / `--no-comprehensive-check` skips the hash-cache build. orgphoto then
cannot see identical content stored under a *different* name or date folder,
so such files are imported as new. It still never trusts a name: when the
destination is occupied, the incoming file and that one existing file are
hashed and compared, and the result is handled as a content duplicate or a
name conflict exactly as described above.

---

## Log lines

```
  DUPLICATE CONFLICT: photo_copy.jpg matches existing file <path> (reason: identical content)
  DUPLICATE CONFLICT: photo.jpg -> <path> (reason: filename AND content match)
  NAME CONFLICT: IMG_0001.jpg -> <path> (different content; not a duplicate)
  <source>  <date> moved <dir> [REDIRECTED - not master -> <path>]
  <source>  <date> moved <dir> [NAME CONFLICT -> <path>]
  <source>  skipped - name conflict, different content
  <source>  <date> moved <dir> [SIMILAR to <name>]                  (--image-match similar)
  <source>  <date> moved <dir> [REFUSED - removed on purpose, kept copy is <path>]
  <source>  <date> moved <dir> [ACCEPTED - was removed on purpose]  (--accept-removed)
```

---

## Changed in v2.4.0

Before v2.4.0 a name conflict was run through master selection as if it were a
duplicate. Depending on names and dates, the incoming file or the file already
in the target was renamed `_duplicate` or moved to the redirect directory even
though its content was unique. If you ran `-D redirect` with an earlier
version, the redirect directory may hold unique photos; check it with
[`--audit-redirect`](removed-photos.md) before deleting anything from it.
