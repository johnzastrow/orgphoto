#!/usr/bin/env python3
"""
test_image_match.py - Tests for v2.5.0 image matching (--image-match)

Rules pinned here:

- The same picture with different bytes (edited metadata, another name, another
  date) is a duplicate, and the copy in the target is never touched.
- Look-alikes are always filed normally; every pair and group is recorded.
- Anything uncertain (undecodable, blank, transparent, deep colour) falls back
  to comparing bytes, and never blocks an import.
- Records follow the picture, not the path.

All pictures are generated; there are no personal photos in this repository.
"""

import csv
import random
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pi_heif
import pytest
from PIL import Image, ImageDraw, ImageFilter

import image_match
import op
from test_conflicts import DAY, T0, _files, _OpTestCase

BLOCK = "2024_02_02"


def scene(seed=1, size=(640, 480), moved=0):
    """A detailed, reproducible picture. `moved` shifts one object only."""
    rng = random.Random(seed)
    im = Image.new("RGB", size, (90, 120, 150))
    d = ImageDraw.Draw(im)
    for _ in range(60):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        w, h = rng.randrange(20, 160), rng.randrange(20, 120)
        d.rectangle([x, y, x + w, y + h], fill=tuple(rng.randrange(256) for _ in "rgb"))
    im = im.filter(ImageFilter.GaussianBlur(2))
    if moved is not None:
        x = 300 + moved
        ImageDraw.Draw(im).ellipse([x, 200, x + 40, 240], fill=(255, 255, 255))
    return im


def save(im, path, mtime=T0, note=None, **kw):
    """Save a picture; `note` goes into EXIF ImageDescription (a metadata edit)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    if note:
        exif[0x010E] = note
    im.save(path, exif=exif, **{"quality": 90, **kw})
    op.os.utime(path, (mtime, mtime))
    return path


class _ImageCase(_OpTestCase):
    def sync(self, *extra, mode="similar"):
        self.run_op(*self.production_args(), "--image-match", mode, *extra)

    def refresh(self, *extra):
        with patch("builtins.print"):
            op.main(["-O", "--image-match", "similar", *extra, str(self.tgt)])

    def query(self, sql):
        conn = sqlite3.connect(self.tgt / ".orgphoto_cache.db")
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def log(self):
        return (self.tgt / "events.log").read_text(encoding="utf-8")

    def names(self, root):
        return sorted(_files(root))


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------


class TestFingerprint(_ImageCase):
    def test_metadata_edit_keeps_pixels(self):
        a = save(scene(), self.src / "a.jpg")
        b = save(scene(), self.src / "b.jpg", note="Anna; Ben")
        self.assertNotEqual(a.read_bytes(), b.read_bytes())
        fa, fb = image_match.fingerprint(a), image_match.fingerprint(b)
        self.assertEqual(fa, fb)
        self.assertEqual(fa.status, "ok")

    def test_one_changed_pixel_is_a_different_picture(self):
        im = scene()
        a = save(im, self.src / "a.png")
        im.putpixel((5, 5), (1, 2, 3))
        b = save(im, self.src / "b.png")
        self.assertNotEqual(
            image_match.fingerprint(a).pixel_sha, image_match.fingerprint(b).pixel_sha
        )

    def test_orientation_tag_equals_rotated_pixels(self):
        im = scene()
        exif = Image.Exif()
        exif[0x0112] = 6  # rotate 90 degrees clockwise to view
        im.save(self.src / "tagged.png", exif=exif)
        im.transpose(Image.Transpose.ROTATE_270).save(self.src / "turned.png")
        a = image_match.fingerprint(self.src / "tagged.png")
        b = image_match.fingerprint(self.src / "turned.png")
        self.assertEqual((a.width, a.height), (480, 640))
        self.assertEqual(a.pixel_sha, b.pixel_sha)

    def test_pictures_that_rgb_cannot_represent_are_not_exact(self):
        im = scene()
        rgba = im.convert("RGBA")
        rgba.putpixel((0, 0), (1, 1, 1, 10))
        rgba.save(self.src / "alpha.png")
        im.save(self.src / "anim.gif", save_all=True, append_images=[scene(2)])
        im.save(self.src / "pages.tif", save_all=True, append_images=[scene(2)])
        grey16 = im.convert("L").convert("I;16")
        grey16.save(self.src / "deep.png")
        for name in ("alpha.png", "anim.gif", "pages.tif", "deep.png"):
            with self.subTest(name=name):
                self.assertNotEqual(
                    image_match.fingerprint(self.src / name).status, "ok"
                )

    def test_16_bit_rgb_png_is_not_exact(self):
        """Pillow opens these as plain 8-bit RGB, hiding the lost depth."""
        import struct
        import zlib

        w, h = 64, 64
        raw = b"".join(
            b"\0"
            + b"".join(
                struct.pack(">HHH", x * 1000, y * 1000, (x ^ y) * 900) for x in range(w)
            )
            for y in range(h)
        )

        def chunk(kind, data):
            return (
                struct.pack(">I", len(data))
                + kind
                + data
                + struct.pack(">I", zlib.crc32(kind + data))
            )

        (self.src / "rgb48.png").write_bytes(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"")
        )
        self.assertEqual(
            image_match.fingerprint(self.src / "rgb48.png").status, "visual"
        )

    def test_opaque_alpha_is_exact(self):
        scene().convert("RGBA").save(self.src / "a.png")
        self.assertEqual(image_match.fingerprint(self.src / "a.png").status, "ok")

    def test_blank_and_damaged(self):
        save(Image.new("RGB", (640, 480), (3, 3, 3)), self.src / "black.jpg")
        whole = save(scene(), self.src / "whole.jpg").read_bytes()
        (self.src / "cut.jpg").write_bytes(whole[: len(whole) // 2])
        (self.src / "text.jpg").write_bytes(b"not an image")
        self.assertEqual(image_match.fingerprint(self.src / "black.jpg").status, "flat")
        self.assertEqual(image_match.fingerprint(self.src / "cut.jpg").status, "error")
        self.assertEqual(image_match.fingerprint(self.src / "text.jpg").status, "error")
        with self.assertRaises(image_match.TransientError):
            image_match.fingerprint(self.src / "missing.jpg")

    def test_oversized_image_is_refused(self):
        save(scene(), self.src / "a.jpg")
        with patch.object(image_match, "MAX_PIXELS", 1000):
            self.assertEqual(
                image_match.fingerprint(self.src / "a.jpg").status, "error"
            )

    def test_band_lookup_finds_everything_within_distance(self):
        rng = random.Random(3)
        base = rng.getrandbits(64)
        lookup, expected = image_match._HashLookup(), {}
        for n in range(400):
            bits = rng.sample(range(64), rng.randrange(0, 9))
            value = base
            for b in bits:
                value ^= 1 << b
            lookup.add(value, f"k{n}")
            if len(bits) <= image_match.PHASH_MAX:
                expected[f"k{n}"] = len(bits)
        self.assertEqual(lookup.near(base), expected)


# Values from image_match at FP_VERSION 1. They must match what any other
# machine computed, or imported fingerprints and stored ones become useless.
# If a decoder upgrade changes them: bump FP_VERSION and rebuild the index.
GOLDEN = {
    "lossy.webp": (
        "16be2806937f7c61e3f682b4966e68744c2ab66ebc8208a8b4845819275d3bef",
        "a80e3ac4f06f3f70",
        "bdf36f9b9b77979f",
    ),
    "original.heic": (
        "e476c1fbccaa561e94d22f0d502398348bdbf1af4705bd3bb98948cf37ad7c68",
        "a80e3ac4f06f3f70",
        "bdf36fdbbb77979f",
    ),
    "original.jpg": (
        "1dc6dd485605e04c94d84a3ea8c628f2a73494dfcc7e4d73b0b90a1210984ce3",
        "a80e3bc4f0673f70",
        "bdf36fdbbb77979f",
    ),
    "progressive.jpg": (
        "a1862aae974fc824809e5cd871b9c96139edf9ef25ead0dfda1666ffd330ab5c",
        "a80e3ac4f06f3f70",
        "bdf36fdbbb77979f",
    ),
    "tagged.heic": (
        "e476c1fbccaa561e94d22f0d502398348bdbf1af4705bd3bb98948cf37ad7c68",
        "a80e3ac4f06f3f70",
        "bdf36fdbbb77979f",
    ),
    "tagged.jpg": (
        "1dc6dd485605e04c94d84a3ea8c628f2a73494dfcc7e4d73b0b90a1210984ce3",
        "a80e3bc4f0673f70",
        "bdf36fdbbb77979f",
    ),
}

FIXTURES = Path(__file__).parent / "testing" / "image_match"


@pytest.mark.parametrize("name", GOLDEN)
def test_golden_fingerprints(name):
    f = image_match.fingerprint(FIXTURES / name)
    assert (f.pixel_sha, f"{f.phash:016x}", f"{f.dhash:016x}") == GOLDEN[name]


def test_golden_tagged_files_differ_in_bytes_only():
    for ext in ("jpg", "heic"):
        a, b = FIXTURES / f"original.{ext}", FIXTURES / f"tagged.{ext}"
        assert a.read_bytes() != b.read_bytes()
        assert GOLDEN[a.name] == GOLDEN[b.name]


# ---------------------------------------------------------------------------
# Same pixels, different bytes
# ---------------------------------------------------------------------------


class TestSamePixels(_ImageCase):
    def _tagged_in_target(self, name="IMG_0001.jpg", day=DAY):
        return save(scene(), self.tgt / day / name, note="Anna; Ben")

    def test_untagged_original_returns_under_any_name_or_date(self):
        cases = {
            "same name": ("IMG_0001.jpg", T0),
            "new name": ("8A52D331.jpg", T0),
            "other date": ("IMG_0001.jpg", T0 + 40 * 86400),
        }
        for label, (name, mtime) in cases.items():
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                kept = self._tagged_in_target()
                before = kept.read_bytes()
                save(scene(), self.src / name, mtime=mtime)
                self.sync(mode="pixels")
                self.assertEqual(_files(self.tgt), {f"{DAY}/IMG_0001.jpg": before})
                self.assertEqual(self.names(self.dupes), [name])
                self.assertEqual(_files(self.conflicts), {})
                self.assertIn("[REDIRECTED - same pixels as IMG_0001.jpg", self.log())

    def test_incoming_never_promoted_even_with_better_name(self):
        kept = save(scene(), self.tgt / DAY / "photo_copy_2.jpg", note="Anna")
        before = kept.read_bytes()
        save(scene(), self.src / "p.jpg", mtime=T0 - 999)
        self.sync(mode="pixels")
        self.assertEqual(_files(self.tgt), {f"{DAY}/photo_copy_2.jpg": before})

    def test_every_mode(self):
        expected = {
            "skip": ["IMG_0001.jpg"],
            "content": ["IMG_0001.jpg"],
            "rename": ["IMG_0001.jpg", "x_duplicate.jpg"],
            "overwrite": ["IMG_0001.jpg", "x_duplicate.jpg"],
        }
        for mode, names in expected.items():
            with self.subTest(mode):
                self.tearDown()
                self.setUp()
                self._tagged_in_target()
                save(scene(), self.src / "x.jpg")
                self.run_op("-c", "-x", "no", "-D", mode, "--image-match", "pixels")
                self.assertEqual(self.names(self.tgt), [f"{DAY}/{n}" for n in names])

    def test_interactive_prompts(self):
        self._tagged_in_target()
        save(scene(), self.src / "x.jpg")
        self.run_op(
            *("-c", "-x", "no", "-D", "interactive", "--image-match", "pixels"),
            stdin="s",
        )
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_0001.jpg"])

    def test_off_by_default(self):
        self._tagged_in_target()
        save(scene(), self.src / "x.jpg")
        self.run_op(*self.production_args())
        self.assertEqual(len(_files(self.tgt)), 2)
        tables = self.query("SELECT name FROM sqlite_master WHERE type='table'")
        self.assertNotIn(("image_fingerprints",), tables)

    def test_two_versions_in_one_run(self):
        save(scene(), self.src / "1.jpg")
        save(scene(), self.src / "2.jpg", note="Anna")
        self.sync(mode="pixels")
        # Which one is read first depends on the file system
        kept = self.names(self.tgt)
        self.assertEqual(len(kept), 1)
        other = {f"{DAY}/1.jpg": "2.jpg", f"{DAY}/2.jpg": "1.jpg"}[kept[0]]
        self.assertEqual(self.names(self.dupes), [other])

    def test_dry_run_changes_nothing(self):
        self._tagged_in_target()
        save(scene(), self.src / "x.jpg")
        self.sync("-d", mode="pixels")
        self.assertEqual(self.names(self.src), ["x.jpg"])
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_0001.jpg"])
        self.assertEqual(self.names(self.dupes), [])

    def test_stale_fingerprint_is_not_trusted(self):
        """The stored value says 'same'; the file on disk says otherwise."""
        self._tagged_in_target()
        save(scene(2), self.src / "x.jpg")
        self.refresh()
        sha = image_match.fingerprint(self.src / "x.jpg").pixel_sha
        conn = sqlite3.connect(self.tgt / ".orgphoto_cache.db")
        conn.execute("UPDATE image_fingerprints SET pixel_sha=?", (sha,))
        conn.commit()
        conn.close()
        self.sync(mode="pixels")
        self.assertEqual(len(_files(self.tgt)), 2)
        self.assertEqual(_files(self.dupes), {})

    def test_blank_pictures_are_compared_by_bytes_only(self):
        black = Image.new("RGB", (640, 480), (2, 2, 2))
        save(black, self.tgt / DAY / "a.jpg", note="one")
        save(black, self.src / "b.jpg")
        self.sync()
        self.assertEqual(self.names(self.tgt), [f"{DAY}/a.jpg", f"{DAY}/b.jpg"])

    def test_damaged_and_non_image_files_are_still_filed(self):
        (self.src / "bad.jpg").write_bytes(b"not an image")
        (self.src / "clip.mov").write_bytes(b"movie")
        for f in self.src.iterdir():
            op.os.utime(f, (T0, T0))
        self.sync()
        self.assertEqual(self.names(self.tgt), [f"{DAY}/bad.jpg", f"{DAY}/clip.mov"])
        self.assertIn("comparing bytes only", self.log())


# ---------------------------------------------------------------------------
# Look-alikes
# ---------------------------------------------------------------------------


class TestSimilar(_ImageCase):
    def test_resized_recompressed_and_converted_are_filed_and_recorded(self):
        original = scene(size=(1280, 960))
        save(original, self.tgt / DAY / "orig.jpg", quality=95)
        save(original.resize((640, 480)), self.src / "small.jpg", quality=80)
        save(original, self.src / "worse.jpg", quality=50)
        save(original, self.src / "lossless.png")
        self.sync()
        self.assertEqual(len(_files(self.tgt)), 4)
        self.assertEqual(_files(self.dupes), {})
        self.assertIn("[SIMILAR to ", self.log())
        self.assertEqual(
            self.query("SELECT COUNT(*) FROM similar_pairs"), [(6,)]
        )  # every pair of the four, not just the best match
        self.assertEqual(
            self.query("SELECT DISTINCT files_in_group, kind FROM similar_groups"),
            [(4, "tight")],
        )

    def test_burst_shot_is_not_called_a_look_alike(self):
        save(scene(), self.tgt / DAY / "IMG_1.jpg")
        save(scene(moved=60), self.src / "IMG_2.jpg")
        # Guard: the perceptual hash alone would have matched them
        a = image_match.fingerprint(self.tgt / DAY / "IMG_1.jpg")
        b = image_match.fingerprint(self.src / "IMG_2.jpg")
        self.assertLessEqual((a.phash ^ b.phash).bit_count(), image_match.PHASH_MAX)
        self.sync()
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_1.jpg", f"{DAY}/IMG_2.jpg"])
        self.assertNotIn("SIMILAR", self.log())
        self.assertEqual(self.query("SELECT * FROM similar_groups"), [])

    def test_different_pictures_are_unrelated(self):
        save(scene(1), self.tgt / DAY / "a.jpg")
        save(scene(2), self.src / "b.jpg")
        self.sync()
        self.assertEqual(self.query("SELECT * FROM similar_pairs"), [])

    def test_existing_collection_is_covered_by_refresh(self):
        for n, q in enumerate((95, 80, 60, 40)):
            save(scene(), self.tgt / DAY / f"v{n}.jpg", quality=q)
        save(scene(5), self.tgt / DAY / "other.jpg")
        self.refresh()
        self.assertEqual(
            self.query("SELECT COUNT(*), MAX(files_in_group) FROM similar_groups"),
            [(4, 4)],
        )
        # Running again finds nothing new and reads no photo
        with patch.object(image_match, "fingerprint", side_effect=AssertionError):
            self.refresh()
        self.assertEqual(self.query("SELECT COUNT(*) FROM similar_pairs"), [(6,)])

    def test_records_survive_tagging_renaming_and_moving(self):
        save(scene(), self.tgt / DAY / "a.jpg", quality=95)
        save(scene(), self.tgt / DAY / "b.jpg", quality=60)
        self.refresh()
        pairs = self.query("SELECT picture_a, picture_b FROM similar_pairs")
        (self.tgt / DAY / "a.jpg").unlink()
        save(scene(), self.tgt / BLOCK / "new.jpg", T0 + 5, note="Anna", quality=95)
        self.refresh()
        self.assertEqual(
            self.query("SELECT picture_a, picture_b FROM similar_pairs"), pairs
        )
        out = self.report()
        self.assertEqual({r["path"].split("2024_")[1] for r in out}, self.rel(out))
        self.assertEqual(len(out), 2)

    def rel(self, rows):
        return {r["path"].split("2024_")[1] for r in rows}

    def report(self):
        path = self.root / "report.csv"
        with patch("builtins.print"):
            op.main(["--similar-report", str(path), str(self.tgt)])
        with open(path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def test_deleted_photo_leaves_group_and_report(self):
        save(scene(), self.tgt / DAY / "a.jpg", quality=95)
        save(scene(), self.tgt / DAY / "b.jpg", quality=60)
        self.refresh()
        self.assertEqual(len(self.report()), 2)
        (self.tgt / DAY / "b.jpg").unlink()
        self.refresh()
        self.assertEqual(self.report(), [])

    def test_report_lists_same_pixel_copies_largest_group_first(self):
        save(scene(1), self.tgt / DAY / "a.jpg")
        save(scene(1), self.tgt / DAY / "b.jpg", note="Anna")
        for n, q in enumerate((95, 70, 50)):
            save(scene(2), self.tgt / DAY / f"c{n}.jpg", quality=q)
        self.refresh()
        rows = self.report()
        self.assertEqual([r["files_in_group"] for r in rows], ["3"] * 3 + ["2"] * 2)
        self.assertEqual([r["kind"] for r in rows], ["tight"] * 3 + ["same"] * 2)

    def test_chained_group(self):
        """A~B and B~C but not A~C: one group, marked for careful review."""
        for n in range(3):
            save(scene(n + 1), self.tgt / DAY / f"{n}.jpg")
        self.refresh()
        sha = [
            image_match.fingerprint(self.tgt / DAY / f"{n}.jpg").pixel_sha
            for n in range(3)
        ]
        conn = sqlite3.connect(self.tgt / ".orgphoto_cache.db")
        for a, b, d in ((0, 1, 2.0), (1, 2, 2.0), (0, 2, 20.0)):
            conn.execute(
                "INSERT INTO similar_pairs VALUES (?,?,1,?,'',?)",
                (*sorted((sha[a], sha[b])), d, image_match.FP_VERSION),
            )
        conn.commit()
        conn.close()
        self.refresh()
        self.assertEqual(
            self.query("SELECT DISTINCT files_in_group, kind FROM similar_groups"),
            [(3, "chained")],
        )

    def test_interrupted_build_resumes(self):
        for n in range(6):
            save(scene(n), self.tgt / DAY / f"{n}.jpg")
        real, calls = image_match._fingerprint_or_none, []

        def dies_after_four(path):
            calls.append(path)
            if len(calls) > 4:
                raise KeyboardInterrupt
            return real(path)

        with (
            patch.object(image_match, "_BATCH", 2),
            patch.object(image_match, "_fingerprint_or_none", dies_after_four),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.refresh("--workers", "1")
        self.assertEqual(self.query("SELECT COUNT(*) FROM image_fingerprints"), [(4,)])
        self.refresh()
        self.assertEqual(self.query("SELECT COUNT(*) FROM image_fingerprints"), [(6,)])

    def test_file_hashes_survive_adding_the_index(self):
        """A schema version change would drop hours of hashing."""
        save(scene(), self.tgt / DAY / "a.jpg")
        with patch("builtins.print"):
            op.main(["-O", str(self.tgt)])
        real = op.calculate_file_hash
        hashed = []
        with patch.object(
            op, "calculate_file_hash", lambda p, *a: hashed.append(p.name) or real(p)
        ):
            self.refresh()
        self.assertNotIn("a.jpg", hashed)


# ---------------------------------------------------------------------------
# digiKam's trash
# ---------------------------------------------------------------------------


class TestTrashIgnored(_ImageCase):
    def test_match_only_in_trash_is_filed(self):
        for mode in ("off", "similar"):
            with self.subTest(mode):
                self.tearDown()
                self.setUp()
                trashed = save(scene(), self.tgt / ".dtrash" / "files" / "a.jpg")
                (self.src / "a.jpg").write_bytes(trashed.read_bytes())
                op.os.utime(self.src / "a.jpg", (T0, T0))
                self.sync(mode=mode)
                self.assertIn(f"{DAY}/a.jpg", _files(self.tgt))
                self.assertEqual(_files(self.dupes), {})

    def test_old_trash_rows_are_purged(self):
        save(scene(), self.tgt / DAY / "a.jpg")
        self.refresh()
        conn = sqlite3.connect(self.tgt / ".orgphoto_cache.db")
        conn.execute("INSERT INTO file_hashes VALUES ('.dtrash/files/x.jpg','h',1,1)")
        conn.commit()
        conn.close()
        self.refresh()
        self.assertEqual(
            self.query("SELECT COUNT(*) FROM file_hashes WHERE file_path LIKE '.d%'"),
            [(0,)],
        )


# ---------------------------------------------------------------------------
# Importing fingerprints computed elsewhere
# ---------------------------------------------------------------------------


class TestSeedImport(_ImageCase):
    def _seed(self, prints, pairs=(), version=image_match.FP_VERSION):
        path = self.root / "seed.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            "CREATE TABLE meta(key, value);"
            "CREATE TABLE fingerprints(file_hash, width, height, pixel_sha, phash, dhash);"
            "CREATE TABLE pairs(picture_a, picture_b, phash_distance, detail_difference);"
        )
        conn.execute("INSERT INTO meta VALUES ('fp_version', ?)", (version,))
        conn.executemany("INSERT INTO fingerprints VALUES (?,?,?,?,?,?)", prints)
        conn.executemany("INSERT INTO pairs VALUES (?,?,?,?)", pairs)
        conn.commit()
        conn.close()
        return path

    def _row(self, path):
        f = image_match.fingerprint(path)
        h = op.calculate_file_hash(path)
        return (h, f.width, f.height, f.pixel_sha, f"{f.phash:016x}", f"{f.dhash:016x}")

    def test_import_avoids_decoding_and_brings_pairs(self):
        a = save(scene(), self.tgt / DAY / "a.jpg", quality=95)
        b = save(scene(), self.tgt / DAY / "b.jpg", quality=60)
        rows = [self._row(a), self._row(b)]
        seed = self._seed(
            [*rows, ("0" * 64, 10, 10, "1" * 64, "2" * 16, "3" * 16)],
            [(rows[0][3], rows[1][3], 0, 2.5)],
        )
        with patch.object(image_match, "fingerprint", side_effect=AssertionError):
            self.refresh("--import-fingerprints", str(seed))
        self.assertEqual(self.query("SELECT COUNT(*) FROM image_fingerprints"), [(2,)])
        self.assertEqual(
            self.query("SELECT detail_difference FROM similar_pairs"), [(2.5,)]
        )
        self.assertEqual(
            self.query("SELECT DISTINCT files_in_group FROM similar_groups"), [(2,)]
        )

    def test_photos_missing_from_the_seed_are_compared_with_it(self):
        a = save(scene(), self.tgt / DAY / "a.jpg", quality=95)
        save(scene(), self.tgt / DAY / "b.jpg", quality=60)
        self.refresh("--import-fingerprints", str(self._seed([self._row(a)])))
        self.assertEqual(self.query("SELECT COUNT(*) FROM similar_pairs"), [(1,)])

    def test_bad_rows_are_ignored(self):
        a = save(scene(), self.tgt / DAY / "a.jpg")
        good = self._row(a)
        for label, index, value in (
            ("short hash", 3, "abc"),
            ("text size", 1, "wide"),
            ("zero size", 2, 0),
            ("null phash", 4, None),
            ("huge", 1, 10**9),
        ):
            with self.subTest(label):
                row = list(good)
                row[index] = value
                seed = self._seed([row])
                with patch("builtins.print"):
                    op.main(["-O", "--import-fingerprints", str(seed), str(self.tgt)])
                self.assertEqual(
                    self.query("SELECT COUNT(*) FROM image_fingerprints"), [(0,)]
                )
                seed.unlink()

    def test_unusable_seed_fails_without_starting_a_build(self):
        save(scene(), self.tgt / DAY / "a.jpg")
        text = self.root / "notes.db"
        text.write_bytes(b"this is not a database" * 100)
        for seed in (text, self._seed([], version=99), self.root / "missing.db"):
            with self.subTest(seed.name), patch("sys.stderr"):
                with self.assertRaises(SystemExit) as cm:
                    self.refresh("--import-fingerprints", str(seed))
                self.assertEqual(cm.exception.code, 1)
                self.assertEqual(
                    self.query("SELECT COUNT(*) FROM image_fingerprints"), [(0,)]
                )


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["-c", "-N", "--image-match", "pixels", "a", "b"],
        ["-c", "--import-fingerprints", "x.db", "a", "b"],
        ["-c", "--similar-report", "x.csv", "a", "b"],
        ["--similar-report", "photo.jpg", "a"],
        ["-c", "--image-match", "yes", "a", "b"],
        ["-c", "--workers", "0", "a", "b"],
    ],
)
def test_invalid_combinations_are_rejected(args, capsys):
    with pytest.raises(SystemExit) as e:
        op.parse_arguments(args)
    assert e.value.code == 2


def test_report_without_index_explains_itself(tmp_path, capsys):
    with pytest.raises(SystemExit) as e:
        op.main(["--similar-report", str(tmp_path / "r.csv"), str(tmp_path)])
    assert e.value.code == 1
    assert "--image-match similar" in capsys.readouterr().err
    assert not (tmp_path / "r.csv").exists()


def test_heif_support_is_registered():
    assert ".heic" in Image.registered_extensions()
    assert pi_heif.libheif_version()
