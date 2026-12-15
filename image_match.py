#!/usr/bin/env python3
"""
image_match.py - recognise the same picture when the file bytes differ.

Used by op.py when --image-match is on. Two levels:

  Same pixels   SHA-256 of the decoded, upright RGB picture. Exact. Metadata
                edits (people tags, captions, dates), renames and container
                changes do not affect it. Safe for automatic handling.
  Looks alike   A 64-bit perceptual hash finds candidates; a detail check on
                small grey versions confirms or rejects them. NOT exact: never
                used to move or drop a file, only to record the pair.

The perceptual hash alone is not enough. On a 122,000-photo library many of its
closest matches were different shots of the same scene, which is why the detail
check decides.

Storage lives in orgphoto's cache database, next to the file hashes:

  image_fingerprints  one row per distinct file content (keyed by file SHA-256)
  similar_pairs       every pair of pictures that look alike, with both scores
  similar_groups      the groups those pairs form, rebuilt from the pairs

Pairs refer to a *picture id* (the pixel hash), not a path, so they survive
tagging, renaming and moving. The tables are created on demand and
TargetHashCache._SCHEMA_VERSION is deliberately NOT changed: a change there
drops the file hashes, which take hours to rebuild on a large library.
"""

import csv
import datetime
import hashlib
import math
import re
import sqlite3
import statistics
import time
import warnings
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import NamedTuple

import pi_heif
from PIL import Image, ImageChops, ImageOps, ImageStat

pi_heif.register_heif_opener()
# Advice to programmers, not about the photo; would clutter the console
warnings.filterwarnings("ignore", message="Palette images with Transparency")

# Bump when a change to the algorithm, or to a decoder, alters results.
# test_image_match.py holds expected values that fail if that happens.
FP_VERSION = 1

IMAGE_EXTS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".heic",
    ".heif",
    ".webp",
    ".tif",
    ".tiff",
    ".bmp",
    ".gif",
}
# Formats for which a seed file's pixel hashes can be trusted as they are. The
# others may hold transparency, frames or bit depth that a seed does not record.
SEED_EXTS = {".jpg", ".jpeg", ".heic", ".heif"}

# Refuse to decode anything larger (decompression bombs, memory exhaustion).
MAX_PIXELS = 250_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

# Grey-level spread below which a picture is treated as blank. Its perceptual
# hash is noise, and two black frames are not evidence of one photo.
FLAT_STDDEV = 3.0

PHASH_MAX = 4  # candidate if at most this many of the 64 bits differ
# Looks alike if the worst tile differs by at most this (0-255). Measured on
# 35,000 candidate pairs: copies score mostly below 4, few pairs score 4-6, and
# from 6 up the numbers rise again as different shots of one scene begin.
DETAIL_MAX = 6.0
DETAIL_RECORD_MAX = 30.0  # near misses are stored too, so the cut-off can change
ASPECT_TOLERANCE = 0.02

_BATCH = 200


class Fingerprint(NamedTuple):
    """Result of looking at one image file.

    status : "ok"      usable for both levels
             "visual"  look-alike only; decoding to 8-bit RGB loses information
                       (transparency, frames, deep colour), so pixel equality
                       would not prove the files equivalent
             "flat"    near-blank; only byte comparison is meaningful
             "error"   cannot be decoded
    """

    status: str
    width: int = 0
    height: int = 0
    pixel_sha: str = ""
    phash: int = 0
    dhash: int = 0


class TransientError(Exception):
    """The file could not be read now; the result must not be stored."""


# ---------------------------------------------------------------------------
# Fingerprinting
# ---------------------------------------------------------------------------

_N = 32
_COS = [
    [math.cos(math.pi * (2 * n + 1) * k / (2 * _N)) for n in range(_N)]
    for k in range(8)
]


def _to_int(bits) -> int:
    value = 0
    for b in bits:
        value = (value << 1) | bool(b)
    return value


def _is_lossless_rgb(im) -> bool:
    """True if converting *im* to 8-bit RGB keeps everything it shows."""
    # MPO is what many phones write as .jpg: the extra frames are depth or HDR
    # data that belongs to the same photo.
    if im.format != "MPO" and getattr(im, "n_frames", 1) > 1:
        return False
    if im.info.get("bit_depth", 8) > 8:  # HEIF
        return False
    # Pillow opens 16-bit RGB PNG/TIFF as 8-bit "RGB"; only the raw mode tells.
    if im.format in ("PNG", "TIFF") and any(";16" in str(t) for t in im.tile):
        return False
    if im.mode == "RGBA":
        return im.getchannel("A").getextrema()[0] == 255
    if im.mode == "P":
        return "transparency" not in im.info
    return im.mode in ("RGB", "L", "1")


def fingerprint(path) -> Fingerprint:
    """Decode one image and fingerprint it.

    Raises TransientError if the file cannot be read at the moment (missing,
    locked). A file that is readable but not a decodable image gives "error".
    """
    try:
        with Image.open(path) as im:
            if im.width * im.height > MAX_PIXELS:
                return Fingerprint("error")
            # im.tile is emptied by loading, so check first
            exact = _is_lossless_rgb(im)
            rgb = ImageOps.exif_transpose(im).convert("RGB")
    except MemoryError as e:
        raise TransientError(str(e)) from e
    except OSError as e:
        # errno set: the operating system refused. Not set: Pillow's own
        # "truncated" or "cannot identify" errors, which are permanent.
        if e.errno is not None:
            raise TransientError(str(e)) from e
        return Fingerprint("error")
    except Exception:
        # Damaged files raise many types from the decoders (SyntaxError,
        # ValueError, struct.error, DecompressionBombError...).
        return Fingerprint("error")

    width, height = rgb.size
    digest = hashlib.sha256(f"{width}x{height}:".encode())
    digest.update(rgb.tobytes())

    grey = rgb.convert("L")
    small = grey.resize((_N, _N), Image.Resampling.LANCZOS)
    px = small.tobytes()
    # pHash: lowest 8x8 DCT frequencies against their median (without the DC term)
    rows = [px[i * _N : (i + 1) * _N] for i in range(_N)]
    half = [[sum(map(float.__mul__, c, map(float, r))) for c in _COS] for r in rows]
    low = [
        sum(_COS[k][m] * half[m][j] for m in range(_N))
        for k in range(8)
        for j in range(8)
    ]
    median = statistics.median(low[1:])
    # dHash: is each pixel brighter than its left neighbour?
    d = grey.resize((9, 8), Image.Resampling.LANCZOS).tobytes()

    if ImageStat.Stat(small).stddev[0] < FLAT_STDDEV:
        status = "flat"
    else:
        status = "ok" if exact else "visual"
    return Fingerprint(
        status,
        width,
        height,
        digest.hexdigest(),
        _to_int(v > median for v in low),
        _to_int(d[r * 9 + c + 1] > d[r * 9 + c] for r in range(8) for c in range(8)),
    )


@lru_cache(maxsize=512)
def _grey256(path: str, _mtime: float):
    """256x256 grey version of a picture (cached; 64 KB each)."""
    with Image.open(path) as im:
        im.draft("RGB", (1024, 1024))  # JPEG: decode at reduced size, much faster
        return (
            ImageOps.exif_transpose(im)
            .convert("L")
            .resize((256, 256), Image.Resampling.LANCZOS)
        )


def detail_difference(path_a, path_b):
    """Worst 16x16-tile mean grey difference between two pictures, 0-255.

    The worst tile, not the overall mean: a turned head changes one tile a lot
    and the average hardly at all. Returns None if either cannot be read.
    """
    try:
        a = _grey256(str(path_a), Path(path_a).stat().st_mtime)
        b = _grey256(str(path_b), Path(path_b).stat().st_mtime)
        # "F": keep fractions, so scores compare with imported ones
        diff = ImageChops.difference(a, b).convert("F")
        return float(diff.reduce(16).getextrema()[1])
    except Exception:
        return None


def _same_shape(a: Fingerprint, b: Fingerprint) -> bool:
    ra, rb = a.width / a.height, b.width / b.height
    return abs(ra - rb) / ra < ASPECT_TOLERANCE


class _HashLookup:
    """Find stored 64-bit hashes within PHASH_MAX bits of a given one.

    Splits the hash into PHASH_MAX + 1 bands. If at most PHASH_MAX bits differ,
    at least one band is identical, so only entries sharing a band need checking.
    """

    def __init__(self):
        n = PHASH_MAX + 1
        edges = [64 * i // n for i in range(n + 1)]
        self._bands = [(lo, (1 << (hi - lo)) - 1) for lo, hi in zip(edges, edges[1:])]
        self._buckets = [defaultdict(list) for _ in self._bands]

    def add(self, phash: int, key: str):
        for (shift, mask), buckets in zip(self._bands, self._buckets):
            buckets[(phash >> shift) & mask].append((phash, key))

    def near(self, phash: int) -> dict:
        found = {}
        for (shift, mask), buckets in zip(self._bands, self._buckets):
            for other, key in buckets.get((phash >> shift) & mask, ()):
                distance = (other ^ phash).bit_count()
                if distance <= PHASH_MAX:
                    found[key] = distance
        return found


# ---------------------------------------------------------------------------
# Index over the target tree
# ---------------------------------------------------------------------------

_TABLES = """
CREATE TABLE IF NOT EXISTS image_fingerprints (
    file_hash TEXT PRIMARY KEY, status TEXT NOT NULL,
    width INTEGER, height INTEGER, pixel_sha TEXT, phash TEXT, dhash TEXT,
    version INTEGER NOT NULL, compared INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS similar_pairs (
    picture_a TEXT NOT NULL, picture_b TEXT NOT NULL,
    phash_distance INTEGER NOT NULL, detail_difference REAL NOT NULL,
    found_at TEXT NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY (picture_a, picture_b)
);
CREATE TABLE IF NOT EXISTS similar_groups (
    picture_id TEXT PRIMARY KEY, group_id INTEGER NOT NULL,
    files_in_group INTEGER NOT NULL, kind TEXT NOT NULL
);
"""


def picture_id(file_hash: str, fp: Fingerprint) -> str:
    """Identity of the picture in a file: its pixels if exact, else its bytes."""
    return fp.pixel_sha if fp.status == "ok" else f"file:{file_hash}"


class Similar(NamedTuple):
    picture: str
    path: Path
    phash_distance: int
    detail: float


class ImageIndex:
    """Fingerprints of every image in the target, on top of a TargetHashCache.

    The hash cache knows which files exist and their SHA-256, and notices when
    a file changes. This class only adds one fingerprint per distinct SHA-256.
    Worker threads decode; all database access stays on the calling thread.
    """

    def __init__(self, hash_cache, logger, mode="similar", workers=4):
        self.cache = hash_cache
        self.logger = logger
        self.mode = mode
        self.workers = max(1, workers)
        # Without a usable cache file, work in memory for this run.
        self._own_conn = hash_cache.conn is None
        self.conn = sqlite3.connect(":memory:") if self._own_conn else hash_cache.conn
        self.conn.executescript(_TABLES)
        self.conn.commit()
        self.by_hash = {}  # file hash -> Fingerprint
        self.by_picture = defaultdict(set)  # picture id -> file hashes
        self._lookup = _HashLookup()
        self._listed = set()  # picture ids already in _lookup
        self._groups_stale = False
        self._load()

    # -- storage ------------------------------------------------------------

    def _load(self):
        """Read stored fingerprints; drop those of files no longer present."""
        gone = []
        for h, status, w, ht, sha, ph, dh, version in self.conn.execute(
            "SELECT file_hash, status, width, height, pixel_sha, phash, dhash, version "
            "FROM image_fingerprints"
        ):
            if version != FP_VERSION or h not in self.cache.hash_to_files:
                gone.append((h,))
                continue
            self._remember(h, Fingerprint(status, w, ht, sha, int(ph, 16), int(dh, 16)))
        if gone:
            self.conn.executemany(
                "DELETE FROM image_fingerprints WHERE file_hash=?", gone
            )
            self._groups_stale = True
        self.conn.execute("DELETE FROM similar_pairs WHERE version<>?", (FP_VERSION,))
        self.conn.commit()

    def _remember(self, file_hash: str, fp: Fingerprint):
        self.by_hash[file_hash] = fp
        self.by_picture[picture_id(file_hash, fp)].add(file_hash)

    def _store(self, items, compared=0):
        self.conn.executemany(
            "INSERT OR REPLACE INTO image_fingerprints VALUES (?,?,?,?,?,?,?,?,?)",
            [
                (
                    h,
                    f.status,
                    f.width,
                    f.height,
                    f.pixel_sha,
                    f"{f.phash:016x}",
                    f"{f.dhash:016x}",
                    FP_VERSION,
                    compared,
                )
                for h, f in items
            ],
        )

    def _store_pairs(self, rows):
        """rows: (picture, picture, phash distance, detail difference)"""
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.conn.executemany(
            "INSERT OR REPLACE INTO similar_pairs VALUES (?,?,?,?,?,?)",
            [(*sorted((a, b)), pd, dd, now, FP_VERSION) for a, b, pd, dd in rows],
        )
        if rows:
            self._groups_stale = True

    # -- lookups ------------------------------------------------------------

    def paths(self, picture: str) -> list:
        """Files in the target that currently show this picture."""
        return [
            p
            for h in sorted(self.by_picture.get(picture, ()))
            for p in self.cache.hash_to_files.get(h, ())
            if p.exists()
        ]

    def _comparable(self, file_hash: str) -> bool:
        return self.by_hash[file_hash].status in ("ok", "visual")

    def _list_for_lookup(self, file_hash: str):
        fp = self.by_hash[file_hash]
        pic = picture_id(file_hash, fp)
        if pic not in self._listed and self._comparable(file_hash):
            self._listed.add(pic)
            self._lookup.add(fp.phash, pic)

    def _candidates(self, fp: Fingerprint, own: str):
        for pic, distance in self._lookup.near(fp.phash).items():
            if pic == own or not self.by_picture.get(pic):
                continue
            other = self.by_hash[next(iter(self.by_picture[pic]))]
            if _same_shape(fp, other):
                yield pic, distance

    # -- building -----------------------------------------------------------

    def refresh(self) -> dict:
        """Fingerprint new files, compare them with everything, rebuild groups."""
        started = time.monotonic()
        todo = []
        for h, files in self.cache.hash_to_files.items():
            if h in self.by_hash:
                continue
            path = next((p for p in files if p.suffix.lower() in IMAGE_EXTS), None)
            if path is not None:
                todo.append((h, path))
        done = unreadable = 0
        if todo:
            self.logger.info(f"Fingerprinting {len(todo)} images...")
        with ThreadPoolExecutor(self.workers) as pool:
            for batch in _batches(todo, _BATCH):
                results = []
                for (h, path), fp in zip(
                    batch, pool.map(_fingerprint_or_none, [p for _, p in batch])
                ):
                    if fp is None:
                        self.logger.warning(
                            f"Cannot read {path} for image matching now; will retry next run"
                        )
                        unreadable += 1
                        continue
                    if fp.status == "error":
                        self.logger.warning(
                            f"Cannot decode {path}; it will be matched by bytes only"
                        )
                        unreadable += 1
                    results.append((h, fp))
                    self._remember(h, fp)
                self._store(results)
                self.conn.commit()  # an interrupted build resumes from here
                done += len(batch)
                _progress("images fingerprinted", done, len(todo), started)
            pairs = self._compare_new(pool) if self.mode == "similar" else 0
        self.rebuild_groups()
        elapsed = time.monotonic() - started
        stats = {
            "images": len(self.by_hash),
            "fingerprinted": len(todo) - unreadable,
            "unreadable": unreadable,
            "pairs_found": pairs,
            "elapsed_seconds": elapsed,
        }
        self.logger.info(
            f"Image index ready: {stats['images']} distinct images "
            f"(new: {stats['fingerprinted']}, unreadable: {unreadable}, "
            f"look-alike pairs added: {pairs}) in {elapsed:.1f}s"
        )
        print(
            f"\r\033[K  Image index ready: {stats['images']} images "
            f"({stats['fingerprinted']} new) in {elapsed:.1f}s"
        )
        return stats

    def _compare_new(self, pool) -> int:
        """Compare every not yet compared picture with all the others."""
        pending = []
        for h, compared in self.conn.execute(
            "SELECT file_hash, compared FROM image_fingerprints"
        ).fetchall():
            if h not in self.by_hash:
                continue
            if compared:
                self._list_for_lookup(h)
            else:
                pending.append(h)
        found, started = 0, time.monotonic()
        for n, batch in enumerate(_batches(pending, _BATCH), 1):
            jobs = []
            for h in batch:
                fp = self.by_hash[h]
                pic = picture_id(h, fp)
                if pic in self._listed or not self._comparable(h):
                    continue  # another file with this picture was compared
                for other, distance in self._candidates(fp, pic):
                    jobs.append((pic, other, distance))
                self._list_for_lookup(h)
            rows = [r for r in pool.map(self._check_pair, jobs) if r]
            self._store_pairs(rows)
            found += sum(r[3] <= DETAIL_MAX for r in rows)
            self.conn.executemany(
                "UPDATE image_fingerprints SET compared=1 WHERE file_hash=?",
                [(h,) for h in batch],
            )
            self.conn.commit()
            _progress(
                "images compared", min(n * _BATCH, len(pending)), len(pending), started
            )
        return found

    def _check_pair(self, job):
        a, b, distance = job
        path_a, path_b = self.paths(a), self.paths(b)
        if not path_a or not path_b:
            return None
        detail = detail_difference(path_a[0], path_b[0])
        if detail is None or detail > DETAIL_RECORD_MAX:
            return None
        return a, b, distance, detail

    # -- one incoming file --------------------------------------------------

    def examine(self, path: Path):
        """Fingerprint an incoming file. None if it is not a usable image."""
        if path.suffix.lower() not in IMAGE_EXTS:
            return None
        fp = _fingerprint_or_none(path)
        if fp is None or fp.status == "error":
            self.logger.warning(
                f"  Cannot decode {path} for image matching; comparing bytes only"
            )
            return None
        return fp

    def same_pixels(self, fp: Fingerprint) -> list:
        """Files in the target showing exactly the same pixels.

        Each match is decoded again now. The stored value may be out of date (a
        photo edited since the index was built) or imported, and the caller
        acts on the answer.
        """
        return self.confirmed(fp.pixel_sha) if fp.status == "ok" else []

    def confirmed(self, pixel_sha: str) -> list:
        """Files in the target proven, by decoding them now, to show this picture."""
        confirmed = []
        for path in self.paths(pixel_sha):
            now = _fingerprint_or_none(path)
            if now is not None and now.pixel_sha == pixel_sha:
                confirmed.append(path)
            else:
                self.logger.warning(
                    f"  Stored fingerprint of {path} is out of date; not used"
                )
        return confirmed

    def find_similar(self, path: Path, fp: Fingerprint) -> list:
        """All look-alikes and near misses of an incoming file, closest first."""
        if self.mode != "similar" or fp.status not in ("ok", "visual"):
            return []
        found = []
        own = fp.pixel_sha if fp.status == "ok" else ""
        for pic, distance in self._candidates(fp, own):
            files = self.paths(pic)
            detail = detail_difference(path, files[0]) if files else None
            if detail is not None and detail <= DETAIL_RECORD_MAX:
                found.append(Similar(pic, files[0], distance, detail))
        return sorted(found, key=lambda s: (s.detail, s.phash_distance))

    @staticmethod
    def look_alikes(similar: list) -> list:
        """The matches within the cut-off, without the near misses."""
        return [s for s in similar if s.detail <= DETAIL_MAX]

    def add(self, file_hash: str, fp: Fingerprint, similar: list):
        """Record an image that was just filed in the target, with its pairs."""
        self._remember(file_hash, fp)
        if self.mode == "similar":
            self._list_for_lookup(file_hash)
        self._groups_stale = True
        pic = picture_id(file_hash, fp)
        try:
            # In "pixels" mode nothing was compared; a later "similar" run will.
            self._store([(file_hash, fp)], compared=int(self.mode == "similar"))
            self._store_pairs(
                [(pic, s.picture, s.phash_distance, s.detail) for s in similar]
            )
            self.conn.commit()
        except sqlite3.Error as e:
            # The photo is already filed. Forget the half-written record so the
            # next refresh fingerprints and compares it again.
            self.conn.rollback()
            self.logger.warning(f"Could not record image match data: {e}")

    # -- groups -------------------------------------------------------------

    def rebuild_groups(self):
        """Recreate similar_groups from the pairs and the files present now.

        kind: "same"     all files show one picture, pixel for pixel
              "tight"    every picture looks like every other
              "chained"  linked through others (A~B, B~C, not A~C); typical of
                         long bursts, needs more careful review
        """
        files = {
            pic: sum(len(self.cache.hash_to_files.get(h, ())) for h in hashes)
            for pic, hashes in self.by_picture.items()
        }
        parent = {pic: pic for pic, n in files.items() if n}

        def root(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        links = [
            (a, b)
            for a, b in self.conn.execute(
                "SELECT picture_a, picture_b FROM similar_pairs WHERE detail_difference<=?",
                (DETAIL_MAX,),
            )
            if a in parent and b in parent
        ]
        for a, b in links:
            parent[root(a)] = root(b)
        members, link_count = defaultdict(list), defaultdict(int)
        for pic in parent:
            members[root(pic)].append(pic)
        for a, _ in links:
            link_count[root(a)] += 1

        groups = []
        for r, pics in members.items():
            n = sum(files[p] for p in pics)
            if n < 2:
                continue
            if len(pics) == 1:
                kind = "same"
            elif link_count[r] == len(pics) * (len(pics) - 1) // 2:
                kind = "tight"
            else:
                kind = "chained"
            groups.append((n, sorted(pics), kind))
        groups.sort(key=lambda g: (-g[0], g[1]))  # largest first, stable numbering
        self.conn.execute("DELETE FROM similar_groups")
        self.conn.executemany(
            "INSERT INTO similar_groups VALUES (?,?,?,?)",
            [
                (pic, gid, n, kind)
                for gid, (n, pics, kind) in enumerate(groups, 1)
                for pic in pics
            ],
        )
        self.conn.commit()
        self._groups_stale = False
        return len(groups)

    def close(self):
        """Bring groups up to date. The hash cache owns the connection."""
        if self._groups_stale:
            self.rebuild_groups()
        if self._own_conn:
            self.conn.close()

    # -- seed import --------------------------------------------------------

    def import_seed(self, seed_path: Path) -> dict:
        """Load fingerprints and pairs computed elsewhere on a copy of the files.

        The seed is untrusted input: opened read-only, every value checked, and
        a row is used only if this target holds a file with that SHA-256.

        Raises ValueError if the file is not a usable seed.
        """
        hex64, hex16 = re.compile(r"[0-9a-f]{64}"), re.compile(r"[0-9a-f]{16}")
        uri = seed_path.resolve().as_uri() + "?mode=ro"
        added, skipped, pairs = [], 0, []
        try:
            seed = sqlite3.connect(uri, uri=True)
            try:
                meta = dict(seed.execute("SELECT key, value FROM meta"))
                if str(meta.get("fp_version")) != str(FP_VERSION):
                    raise ValueError(
                        f"seed has fingerprint version {meta.get('fp_version')}, "
                        f"this orgphoto needs {FP_VERSION}"
                    )
                known = {f.pixel_sha for f in self.by_hash.values() if f.status == "ok"}
                for h, w, ht, sha, ph, dh in seed.execute(
                    "SELECT file_hash, width, height, pixel_sha, phash, dhash "
                    "FROM fingerprints"
                ):
                    files = self.cache.hash_to_files.get(h, ())
                    if (
                        not any(p.suffix.lower() in SEED_EXTS for p in files)
                        or h in self.by_hash
                        or not (isinstance(sha, str) and hex64.fullmatch(sha))
                        or not (isinstance(ph, str) and hex16.fullmatch(ph))
                        or not (isinstance(dh, str) and hex16.fullmatch(dh))
                        or not (isinstance(w, int) and isinstance(ht, int))
                        or not (w > 0 and ht > 0 and w * ht <= MAX_PIXELS)
                    ):
                        skipped += 1
                        continue
                    added.append(
                        (h, Fingerprint("ok", w, ht, sha, int(ph, 16), int(dh, 16)))
                    )
                    known.add(sha)
                for a, b, pd, dd in seed.execute(
                    "SELECT picture_a, picture_b, phash_distance, detail_difference "
                    "FROM pairs"
                ):
                    if (
                        a in known
                        and b in known
                        and a != b
                        and isinstance(pd, int)
                        and 0 <= pd <= PHASH_MAX
                        and isinstance(dd, (int, float))
                        and 0 <= dd <= DETAIL_RECORD_MAX
                    ):
                        pairs.append((a, b, pd, float(dd)))
            finally:
                seed.close()
        except sqlite3.Error as e:
            raise ValueError(f"not a readable fingerprint file: {e}") from e

        # Seeded pictures were compared with each other, not with the ones
        # already here, so those go back on the list to be compared again.
        self.conn.execute("UPDATE image_fingerprints SET compared=0")
        self._store(added, compared=1)
        self._store_pairs(pairs)
        self.conn.commit()
        for h, fp in added:
            self._remember(h, fp)
        self._groups_stale = True
        self.logger.info(
            f"Imported {len(added)} fingerprints and {len(pairs)} pairs from "
            f"{seed_path} ({skipped} rows not applicable)"
        )
        return {"imported": len(added), "skipped": skipped, "pairs": len(pairs)}


# ---------------------------------------------------------------------------
# Report and helpers
# ---------------------------------------------------------------------------


def write_report(db_path: Path, target_dir: Path, out_path: Path) -> dict:
    """Write every group of same or similar photos to a CSV file.

    Reads the cache database only; photos are not opened.
    Raises ValueError if there is no image index yet.
    """
    try:
        conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            closest = {}
            for a, b, dd in conn.execute(
                "SELECT picture_a, picture_b, detail_difference FROM similar_pairs"
            ):
                for pic in (a, b):
                    closest[pic] = min(dd, closest.get(pic, 256.0))
            rows = conn.execute(
                "SELECT g.group_id, g.files_in_group, g.kind, h.file_path, i.width, "
                "       i.height, h.file_size, g.picture_id "
                "FROM similar_groups g "
                "JOIN image_fingerprints i ON g.picture_id = "
                "     CASE i.status WHEN 'ok' THEN i.pixel_sha ELSE 'file:' || i.file_hash END "
                "JOIN file_hashes h ON h.file_hash = i.file_hash "
                "ORDER BY g.group_id, i.width * i.height DESC, h.file_size DESC, h.file_path"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        raise ValueError(
            f"no image index in {db_path} ({e}); build one with "
            "-O --image-match similar"
        ) from e
    # utf-8-sig so Excel recognises the encoding
    with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "group",
                "files_in_group",
                "kind",
                "path",
                "width",
                "height",
                "bytes",
                "closest_match_difference",
                "picture_id",
            ]
        )
        for gid, n, kind, rel, width, height, size, pic in rows:
            score = closest.get(pic)
            w.writerow(
                [
                    gid,
                    n,
                    kind,
                    str(target_dir / rel),
                    width,
                    height,
                    size,
                    "" if score is None else f"{score:.1f}",
                    pic,
                ]
            )
    return {"groups": len({r[0] for r in rows}), "files": len(rows)}


def _fingerprint_or_none(path):
    try:
        return fingerprint(path)
    except TransientError:
        return None


def _batches(items, size):
    it = iter(items)
    while batch := list(islice(it, size)):
        yield batch


def _progress(what, done, total, started):
    elapsed = time.monotonic() - started
    print(
        f"\r\033[K  {done}/{total} {what} [{elapsed:.0f}s]",
        end="",
        flush=True,
    )
