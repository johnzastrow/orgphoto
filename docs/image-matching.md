# Image matching (v2.5.0)

By default orgphoto compares files by their bytes (SHA-256). That misses the
same photo when the bytes differ: people tags or captions were written into the
file after it was filed, or an app resized, re-compressed or converted it.
`--image-match` compares the picture itself. Name, date, type and resolution
play no part in the decision.

```bash
uv run op.py -m -D redirect --image-match similar source/ target/
```

## Modes

| Mode | Same pixels, different bytes | Looks alike |
|------|------------------------------|-------------|
| `off` *(default)* | Not detected | Not detected |
| `pixels` | Duplicate, handled by `-D` | Not detected |
| `similar` | Duplicate, handled by `-D` | Filed normally and recorded |

**Same pixels** is exact: the decoded, upright picture is identical in every
pixel. The file already in the target always stays, whatever its name, because
it may hold tags the incoming one lacks. With `-D redirect` the incoming file
goes to the redirect directory, with the note `[REDIRECTED - same pixels as
X -> path]`. The match is decoded again before it is acted on.

**Looks alike** is a judgement, so orgphoto never acts on it. A perceptual hash
finds candidates, then small grey versions of both pictures are compared tile
by tile and the worst tile decides. The second step matters: burst shots often
have nearly the same perceptual hash.

When in doubt the photo is filed normally. Damaged files, near-blank pictures,
RAW files and videos are compared by bytes only. Images with transparency,
several frames or more than 8 bits per channel can be look-alikes but never
"same pixels", because the comparison would ignore part of their content.

## First run

The first run decodes every image in the target. Expect hours on a large
library (about 20 images per second on a hard disk, see
[performance.md](performance.md)). It can be interrupted and continues where it
stopped. Later runs only decode new and changed files. Build the index ahead of
the next import with:

```bash
uv run op.py -O --image-match similar target/
```

If another machine holds a copy of the same files, fingerprints can be computed
there and loaded with `-O --import-fingerprints FILE`. Only rows whose SHA-256
belongs to a file in the target are used. The file is an SQLite database with
the tables `meta(key, value)` containing `fp_version`,
`fingerprints(file_hash, width, height, pixel_sha, phash, dhash)` and
`pairs(picture_a, picture_b, phash_distance, detail_difference)`. Values must
come from the same `FP_VERSION` of `image_match.py`.

## Groups and the report

```bash
uv run op.py --similar-report groups.csv target/
```

One row per photo, largest groups first. `kind` is:

| Kind | Meaning |
|------|---------|
| `same` | All files show exactly the same picture |
| `tight` | Every picture looks like every other |
| `chained` | Linked through others: A like B, B like C, but A not like C. Review with care |

`closest_match_difference` is 0 to 255; lower is closer. Records refer to the
picture, not the path, so tagging, renaming or moving a photo keeps them.
Near misses are stored in the `similar_pairs` table too, but not reported.

## Limits

- Cropped, rotated (other than by the orientation tag) or heavily edited
  versions are not found.
- Two files with the same pixels can differ in metadata or colour profile.
  Nothing is lost: the incoming file is moved aside, not deleted.
- A look-alike that goes to a conflicts directory outside the target is logged
  but not recorded, since it is not part of the collection.
