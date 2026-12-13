# Intelligent Master File Selection (v2.0.0+)

When an incoming file has **identical content** (same SHA-256) to one or more files already in the target, orgphoto decides which copy should be the "master" (the one that keeps its place and name). The non-master is then handled according to the active [`-D MODE`](duplicate-handling.md).

Master selection only compares identical files. Two different files that share a name are a *name conflict*, not a duplicate; they are never ranked against each other and the existing one is never moved (see [duplicate-handling.md](duplicate-handling.md)).

This system is **always on**. No configuration. No flag to opt in.

---

## How it decides

orgphoto evaluates the incoming file against every conflicting existing file using a three-tier priority:

### Priority 1 — No duplicate keywords (highest)

Files **without** common duplicate markers in their filename are preferred.

Detected markers (matched as whole words, not as parts of words):
- A copy word as the last word of the name, optionally numbered: `copy`, `duplicate`, `version`, `backup`, `alt`, `alternative`, `copie` (fr), `kopie` (de), `copia` (es/it). Examples: `photo_copy`, `photo - Copy`, `photo copy 2`, `photo_duplicate_001`.
- A leading `Copy of ` (also `Kopie von`, `Copie de`, `Copia de/di`).
- A bracketed counter at the end: `(1)`, `(2)`.
- A space and a one- or two-digit counter at the end: `IMG_6446 2`.

Not markers: `Salt.jpg`, `copyright.jpg`, `photocopy.jpg` (the word is part of a longer word), `Trip 2019.jpg` (a longer number is usually part of the name). Versions before v2.4.0 matched substrings and flagged these.

Examples:
```
photo.jpg             → no keywords (score: 0) ✓ best
photo_copy.jpg        → "copy"      (score: 1)
vacation (1).jpg      → "(1)"       (score: 1)
sunset_duplicate.jpg  → "duplicate" (score: 1)
```

### Priority 2 — Shortest filename

Among files with the same keyword score, the shorter name wins. Originals tend to have shorter, terser names than their derivatives.

```
photo.jpg                    → length 9  ✓ best
photo_edited.jpg             → length 16
photo_edited_final.jpg       → length 22
```

### Priority 3 — Oldest creation/modification date

If keyword status and name length tie, the older file wins. First-created tends to be the original.

### Tie — the existing file

If all three are equal, the file already in the target stays master. Re-importing an identical file therefore changes nothing in the target.

```
photo.jpg @ 2023-01-15 10:30  → ✓ best (oldest)
photo.jpg @ 2023-01-15 11:45
photo.jpg @ 2023-01-16 09:00
```

---

## What happens to the non-master

### When the incoming file is master

Promotion happens only in `-D rename`, `-D redirect` and `-D interactive`, and only when the incoming file's destination is free or is held by one of the identical copies.

1. The existing identical file is **demoted**:
   - `-D rename` → renamed in place with the `_<keyword>` suffix
   - `-D redirect`, `-D interactive` → moved into the redirect dir
2. The incoming file is stored under its own name.
3. The log records this as `[PROMOTED TO MASTER]`.

```
MASTER SELECTION: Chose photo.jpg as master (incoming)
  Criteria: has_dup_keywords=False, name_length=9, date=2023-01-15 10:30:00
  Non-masters (1): ['photo_copy.jpg']
MASTER PROMOTION: Incoming file photo.jpg is the better master
  DEMOTION: photo_copy.jpg will be moved to duplicate location
  DEMOTED: photo_copy.jpg -> Duplicates/photo_copy.jpg
```

In `-D skip`, `-D content` and `-D overwrite` there is no promotion: identical content is already in the target, so the target is left as it is and the log says `MASTER RETAINED: identical content already in target; incoming file not promoted`. The same applies in any mode when the incoming file's destination is held by a *different* file.

### When the existing file is master

1. The existing file is **protected**: never overwritten, never renamed.
2. The incoming file follows the active mode:
   - `-D skip`, `-D content` → incoming skipped
   - `-D rename`, `-D overwrite` → incoming stored under a new name
   - `-D redirect` → incoming moved to the redirect dir

```
MASTER SELECTION: Chose photo.jpg as master (existing)
  Criteria: has_dup_keywords=False, name_length=9, date=2023-01-15 10:30:00
  Non-masters (1): ['photo copy.jpg']
MASTER RETAINED: Existing file photo.jpg remains as master
  photo copy.jpg -> skipped - existing file is better master
```

---

## Real-world scenarios

### Consolidating multiple archives (`-D redirect`)

```
archive1/vacation.jpg
archive2/vacation_copy.jpg
archive3/vacation (1).jpg        (all three byte-identical)
```

→ Master: `vacation.jpg` (no markers). The other two end up in the redirect dir, whatever order the archives are imported in.

### Mobile import vs computer backup

```
Phone:           IMG_1234.jpg      (original)
Computer backup: IMG_1234 (1).jpg  (identical copy)
```

→ Master: `IMG_1234.jpg`.

### An edited or compressed version is not a duplicate

```
photo.jpg            (5 MB)
photo_compressed.jpg (1 MB)
```

These have different content, so master selection does not apply and both are kept. Finding near-duplicates like this is outside orgphoto's scope.

---

## What it doesn't do

- It does **not** inspect EXIF camera settings, image dimensions, or codec quality.
- It does **not** open files to compare image content (beyond the SHA-256 hash used to detect identical content).
- It does **not** delete files. Demoted files are moved/renamed; never deleted.

If filename-and-date heuristics aren't enough, use `-D interactive` to make the call manually per file.
