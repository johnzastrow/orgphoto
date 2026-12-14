# Removed photos and the audit (v2.6.0)

## Keeping removed photos from coming back

You remove a redundant photo from the collection: the HEIC beside a JPG, or a
burst shot that was not the best. Your phone still has it and sends it again.
It is not identical to anything in the collection, so orgphoto would file it.

```bash
uv run op.py -m -D redirect --image-match similar --removed-list removed.db source/ target/
```

| Situation | What happens |
|-----------|--------------|
| Listed, and the photo kept in its place is in the target | Refused: goes to the redirect directory with `-D redirect`, stays in the source in every other mode |
| Listed, but the kept photo is gone | Filed normally. The incoming photo may be the last copy |
| Listed, with `--accept-removed` | Filed normally and noted in the log |
| A copy is in the target anyway | An ordinary duplicate |
| The list is missing or damaged | The run stops before anything is filed |

Nothing is deleted. The log shows
`[REFUSED - removed on purpose, kept copy is PATH]`.

With `--image-match`, the photo is also recognised after its metadata changed.
Without it, only identical files are. A version that was converted or
re-compressed again is a new file and is filed.

### The list

An SQLite file written by the clean-up tool. orgphoto only reads it.

| Table | Columns |
|-------|---------|
| `meta` | `key`, `value`; must contain `format` = `1` |
| `removed` | `file_hash`, `pixel_sha`, `kept_file_hash`, `kept_pixel_sha` |

`file_hash` is the SHA-256 of the file; `pixel_sha` is the pixel hash from
`image_match.py`, or NULL. The `kept_` columns describe the photo kept in its
place. If that photo was itself removed later, orgphoto follows the list to the
next one.

## Is everything in the duplicates folder really a duplicate?

Before v2.4.0, orgphoto could send a unique photo to the redirect directory
because another photo had the same name. Check before you delete anything there:

```bash
uv run op.py --audit-redirect /path/to/dupes --image-match similar --audit-report audit.csv target/
```

| Result | Meaning |
|--------|---------|
| `identical` | The target holds the same file |
| `same picture` | The target holds the same picture with other metadata. Check tags before deleting |
| `looks alike` | Not in the target, but something similar is. Look at both |
| `unique` | Not in the target |
| `unreadable` | Could not be read |

Photos are not moved or changed. The hash cache in the target is refreshed and
the results are added to `events.log`. Each match is read again, so an outdated
cache cannot make a unique photo look safe to delete.

## Verified copies

When a file is copied, or moved to another drive, orgphoto writes it under a
temporary name (`.orgphoto-partial-...`), reads it back, compares its SHA-256
with the source, and only then gives it its real name. A move deletes the source
last. Moves on the same drive are a rename and need no copy.

The check finds errors in copying and in transfer over the network. It cannot
find a disk that damages data later, or one that returns good data from memory
while the stored copy is bad.
