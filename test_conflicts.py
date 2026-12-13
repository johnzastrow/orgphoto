#!/usr/bin/env python3
"""
test_conflicts.py - Tests for v2.4.0 duplicate / name-conflict handling

A filename match is not a duplicate. These tests pin the rules:

- Content identity is decided only by SHA-256.
- A name conflict with different content never moves, renames or overwrites
  the existing file, and never sends anything to the redirect folder.
- Identical content never leaves a second copy in the target in skip/content
  modes.
- An unknown -D mode is rejected before any file is touched.

Files here are small text blobs named like photos. With `-x no` op falls back
to the file's modification time, which lets each test control the "capture
date" and the master-selection date order through os.utime().
"""

import logging
import os
import shutil
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import op

# 2024-01-01 12:00 UTC; mid-day so the local date is 2024_01_01 in any timezone
# within +/- 11 hours.
T0 = 1704110400
DAY = "2024_01_01"


def _make_file(path: Path, content: bytes, mtime: float = T0) -> Path:
    """Create a file with the given content and modification time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (mtime, mtime))
    return path


def _files(root: Path) -> dict:
    """Map of relative POSIX path -> content for every real file under root.

    Skips op's own log and cache database so assertions only see photos.
    """
    out = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.name == "events.log" or p.name.startswith(".orgphoto_cache"):
            continue
        out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out


class _OpTestCase(unittest.TestCase):
    """Temp source / target / dupes / conflicts folders and a run() helper."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.src = self.root / "src"
        self.tgt = self.root / "tgt"
        self.dupes = self.root / "dupes"
        self.conflicts = self.root / "conflicts"
        self.src.mkdir()
        self.tgt.mkdir()

    def tearDown(self):
        logger = logging.getLogger("op")
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)
        shutil.rmtree(self.root, ignore_errors=True)

    def run_op(self, *args, stdin: str = ""):
        """Run op.main() with the given flags followed by source and target."""
        argv = ["op.py", *args, str(self.src), str(self.tgt)]
        with (
            patch("sys.argv", argv),
            patch("sys.stdout", new_callable=StringIO),
            patch("builtins.input", side_effect=list(stdin) or EOFError),
        ):
            op.main()

    def production_args(self):
        """The flag shape used by the nightly job, plus an explicit conflicts dir."""
        return [
            "-m",
            "-x",
            "no",
            "-D",
            "redirect",
            "-R",
            str(self.dupes),
            "--conflict-dir",
            str(self.conflicts),
        ]


# ---------------------------------------------------------------------------
# Story 1 - a name match is not a duplicate
# ---------------------------------------------------------------------------


class TestNameConflictRedirectMode(_OpTestCase):
    """Production flags: same name and day, different content."""

    def _run_case(self, incoming_mtime, existing_mtime):
        _make_file(self.src / "IMG_0001.jpg", b"PHOTO-B", incoming_mtime)
        _make_file(self.tgt / DAY / "IMG_0001.jpg", b"PHOTO-A", existing_mtime)
        self.run_op(*self.production_args())

    def _assert_kept_apart(self):
        # Existing photo untouched, in place.
        self.assertEqual(_files(self.tgt), {f"{DAY}/IMG_0001.jpg": b"PHOTO-A"})
        # Incoming photo is in the conflicts folder under its date.
        self.assertEqual(_files(self.conflicts), {f"{DAY}/IMG_0001.jpg": b"PHOTO-B"})
        # Nothing was called a duplicate.
        self.assertEqual(_files(self.dupes), {})
        # Move mode: the inbox is empty.
        self.assertEqual(_files(self.src), {})

    def test_incoming_older_than_existing(self):
        """E5: used to move the EXISTING photo out of the collection."""
        self._run_case(incoming_mtime=T0, existing_mtime=T0 + 30)
        self._assert_kept_apart()

    def test_existing_older_than_incoming(self):
        """E6: used to send the incoming unique photo to the dupes folder."""
        self._run_case(incoming_mtime=T0 + 30, existing_mtime=T0)
        self._assert_kept_apart()

    def test_second_conflict_gets_unique_name(self):
        """A conflicts-folder name already in use is never overwritten."""
        _make_file(self.conflicts / DAY / "IMG_0001.jpg", b"EARLIER-CONFLICT")
        self._run_case(incoming_mtime=T0, existing_mtime=T0 + 30)
        self.assertEqual(
            _files(self.conflicts),
            {
                f"{DAY}/IMG_0001.jpg": b"EARLIER-CONFLICT",
                f"{DAY}/IMG_0001_001.jpg": b"PHOTO-B",
            },
        )

    def test_default_conflict_dir_is_under_target(self):
        """Without --conflict-dir the photo stays inside the target tree."""
        _make_file(self.src / "IMG_0001.jpg", b"PHOTO-B", T0)
        _make_file(self.tgt / DAY / "IMG_0001.jpg", b"PHOTO-A", T0 + 30)
        self.run_op("-m", "-x", "no", "-D", "redirect", "-R", str(self.dupes))
        self.assertEqual(
            _files(self.tgt),
            {
                f"{DAY}/IMG_0001.jpg": b"PHOTO-A",
                f"NameConflicts/{DAY}/IMG_0001.jpg": b"PHOTO-B",
            },
        )
        self.assertEqual(_files(self.dupes), {})

    def test_dry_run_creates_nothing(self):
        _make_file(self.src / "IMG_0001.jpg", b"PHOTO-B", T0)
        _make_file(self.tgt / DAY / "IMG_0001.jpg", b"PHOTO-A", T0 + 30)
        self.run_op("-d", *self.production_args())
        self.assertEqual(_files(self.tgt), {f"{DAY}/IMG_0001.jpg": b"PHOTO-A"})
        self.assertFalse(self.conflicts.exists())
        self.assertEqual(_files(self.src), {"IMG_0001.jpg": b"PHOTO-B"})

    def test_no_comprehensive_check_still_compares_content(self):
        """-N has no hash cache; the occupied destination is hashed directly."""
        _make_file(self.src / "IMG_0001.jpg", b"PHOTO-B", T0)
        _make_file(self.tgt / DAY / "IMG_0001.jpg", b"PHOTO-A", T0 + 30)
        self.run_op("-N", *self.production_args())
        self.assertEqual(_files(self.tgt), {f"{DAY}/IMG_0001.jpg": b"PHOTO-A"})
        self.assertEqual(_files(self.conflicts), {f"{DAY}/IMG_0001.jpg": b"PHOTO-B"})
        self.assertEqual(_files(self.dupes), {})

    def test_name_conflict_plus_content_match_elsewhere(self):
        """Incoming X is named like a different photo Y but equals Z elsewhere.

        It is a true duplicate (of Z), so it goes to the dupes folder; it must
        not be promoted over Y, and neither Y nor Z may move.
        """
        _make_file(self.src / "a.jpg", b"CONTENT-X", T0)
        _make_file(self.tgt / DAY / "a.jpg", b"CONTENT-Y", T0 + 30)
        _make_file(self.tgt / DAY / "longer_name.jpg", b"CONTENT-X", T0 + 30)
        self.run_op(*self.production_args())
        self.assertEqual(
            _files(self.tgt),
            {
                f"{DAY}/a.jpg": b"CONTENT-Y",
                f"{DAY}/longer_name.jpg": b"CONTENT-X",
            },
        )
        self.assertEqual(_files(self.dupes), {"a.jpg": b"CONTENT-X"})
        self.assertEqual(_files(self.conflicts), {})


class TestNameConflictOtherModes(_OpTestCase):
    """Same name and day, different content, in the non-redirect modes."""

    def _seed(self, incoming_mtime=T0, existing_mtime=T0 + 30):
        # Incoming older: the order that used to demote the existing file.
        _make_file(self.src / "img.jpg", b"NEW-CONTENT", incoming_mtime)
        _make_file(self.tgt / DAY / "img.jpg", b"OLD-CONTENT", existing_mtime)

    def test_skip_leaves_both_alone(self):
        """E3b: skip mode used to rename the existing file `_duplicate`."""
        self._seed()
        self.run_op("-c", "-x", "no")
        self.assertEqual(_files(self.tgt), {f"{DAY}/img.jpg": b"OLD-CONTENT"})
        self.assertEqual(_files(self.src), {"img.jpg": b"NEW-CONTENT"})

    def test_skip_existing_older(self):
        """E3: unchanged documented behaviour, pinned."""
        self._seed(incoming_mtime=T0 + 30, existing_mtime=T0)
        self.run_op("-c", "-x", "no")
        self.assertEqual(_files(self.tgt), {f"{DAY}/img.jpg": b"OLD-CONTENT"})

    def _assert_kept_both(self):
        self.assertEqual(
            _files(self.tgt),
            {
                f"{DAY}/img.jpg": b"OLD-CONTENT",
                f"{DAY}/img_duplicate.jpg": b"NEW-CONTENT",
            },
        )

    def test_rename_keeps_existing_name(self):
        self._seed()
        self.run_op("-c", "-x", "no", "-D", "rename")
        self._assert_kept_both()

    def test_content_keeps_existing_name(self):
        self._seed()
        self.run_op("-c", "-x", "no", "-D", "content")
        self._assert_kept_both()

    def test_overwrite_does_not_replace_different_content(self):
        self._seed()
        self.run_op("-c", "-x", "no", "-D", "overwrite")
        self._assert_kept_both()


# ---------------------------------------------------------------------------
# Story 2 - identical content never creates a second copy
# ---------------------------------------------------------------------------


class TestIdenticalContent(_OpTestCase):
    def test_skip_mode_does_not_duplicate(self):
        """E1: incoming has the 'better' name; target must stay as it was."""
        _make_file(self.src / "photo.jpg", b"AAAA")
        _make_file(self.tgt / DAY / "photo_copy.jpg", b"AAAA")
        self.run_op("-c", "-x", "no")
        self.assertEqual(_files(self.tgt), {f"{DAY}/photo_copy.jpg": b"AAAA"})

    def test_content_mode_does_not_duplicate(self):
        _make_file(self.src / "photo.jpg", b"AAAA")
        _make_file(self.tgt / DAY / "photo_copy.jpg", b"AAAA")
        self.run_op("-c", "-x", "no", "-D", "content")
        self.assertEqual(_files(self.tgt), {f"{DAY}/photo_copy.jpg": b"AAAA"})

    def test_redirect_promotes_better_name(self):
        """Promotion still works for a true duplicate in redirect mode."""
        _make_file(self.src / "photo.jpg", b"AAAA")
        _make_file(self.tgt / DAY / "photo_copy.jpg", b"AAAA")
        self.run_op(*self.production_args())
        self.assertEqual(_files(self.tgt), {f"{DAY}/photo.jpg": b"AAAA"})
        self.assertEqual(_files(self.dupes), {"photo_copy.jpg": b"AAAA"})
        self.assertEqual(_files(self.conflicts), {})

    def test_redirect_existing_master_kept(self):
        _make_file(self.src / "photo_copy.jpg", b"AAAA")
        _make_file(self.tgt / DAY / "photo.jpg", b"AAAA")
        self.run_op(*self.production_args())
        self.assertEqual(_files(self.tgt), {f"{DAY}/photo.jpg": b"AAAA"})
        self.assertEqual(_files(self.dupes), {"photo_copy.jpg": b"AAAA"})

    def test_tie_keeps_existing_in_place(self):
        """Same name, same content, same date: the existing file is master.

        Before v2.4.0 the tie went to the incoming file, so the two identical
        files swapped places on every re-import.
        """
        _make_file(self.src / "photo.jpg", b"AAAA", T0)
        existing = _make_file(self.tgt / DAY / "photo.jpg", b"AAAA", T0)
        inode_before = existing.stat().st_ino
        self.run_op(*self.production_args())
        self.assertEqual(_files(self.tgt), {f"{DAY}/photo.jpg": b"AAAA"})
        self.assertEqual(existing.stat().st_ino, inode_before)
        self.assertEqual(_files(self.dupes), {"photo.jpg": b"AAAA"})

    def test_repeat_of_conflicting_photo_in_one_run(self):
        """Two copies of a conflicting photo in one run both go to conflicts.

        The first copy lands outside the target, so it must not be treated as
        'already in the collection' when the second copy arrives.
        """
        _make_file(self.src / "one" / "IMG_0001.jpg", b"PHOTO-B", T0)
        _make_file(self.src / "two" / "IMG_0001.jpg", b"PHOTO-B", T0)
        _make_file(self.tgt / DAY / "IMG_0001.jpg", b"PHOTO-A", T0 + 30)
        self.run_op(*self.production_args())
        self.assertEqual(_files(self.tgt), {f"{DAY}/IMG_0001.jpg": b"PHOTO-A"})
        self.assertEqual(_files(self.dupes), {})
        self.assertEqual(
            _files(self.conflicts),
            {
                f"{DAY}/IMG_0001.jpg": b"PHOTO-B",
                f"{DAY}/IMG_0001_001.jpg": b"PHOTO-B",
            },
        )


# ---------------------------------------------------------------------------
# Story 3 - -D is validated
# ---------------------------------------------------------------------------


class TestDuplicateModeValidation(_OpTestCase):
    def test_misspelt_mode_is_rejected_and_touches_nothing(self):
        """E2: `-D redirct` used to overwrite the existing file."""
        _make_file(self.src / "img.jpg", b"NEW-CONTENT", T0 + 60)
        _make_file(self.tgt / DAY / "img.jpg", b"OLD-CONTENT", T0)
        with patch("sys.stderr", new_callable=StringIO):
            with self.assertRaises(SystemExit) as cm:
                self.run_op("-c", "-x", "no", "-D", "redirct")
        self.assertEqual(cm.exception.code, 2)
        self.assertEqual(_files(self.tgt), {f"{DAY}/img.jpg": b"OLD-CONTENT"})
        self.assertEqual(_files(self.src), {"img.jpg": b"NEW-CONTENT"})

    def test_every_documented_mode_is_accepted(self):
        for mode in (
            "skip",
            "overwrite",
            "rename",
            "content",
            "interactive",
            "redirect",
        ):
            args = op.parse_arguments(["-c", "-D", mode, "a", "b"])
            self.assertEqual(args.duplicate_handling, mode)

    def test_unknown_mode_inside_handler_raises(self):
        """Defence in depth: the dispatcher itself refuses an unknown mode."""
        src = _make_file(self.src / "photo_copy.jpg", b"AAAA")
        _make_file(self.tgt / DAY / "photo.jpg", b"AAAA")
        logger = logging.getLogger("test.conflicts")
        logger.addHandler(logging.NullHandler())
        with self.assertRaises(ValueError):
            op.resolve_destination(
                source_path=src,
                dest_path=self.tgt / DAY / "photo_copy.jpg",
                duplicate_handling="bogus",
                hash_cache=None,
                redirect_path=self.dupes,
                conflict_path=self.conflicts,
                duplicate_keyword="duplicate",
                logger=logger,
                creation_date=op.datetime.datetime(2024, 1, 1, 12),
                source_hash=op.calculate_file_hash(src),
                content_duplicates=[self.tgt / DAY / "photo.jpg"],
                name_conflict=False,
            )


# ---------------------------------------------------------------------------
# Story 4 - interactive prompt and keyword matching
# ---------------------------------------------------------------------------


class TestInteractive(_OpTestCase):
    def test_capital_r_redirects_a_duplicate(self):
        """`R` used to be lower-cased into `r` (rename)."""
        _make_file(self.src / "photo_copy.jpg", b"AAAA")
        _make_file(self.tgt / DAY / "photo.jpg", b"AAAA")
        self.run_op(
            "-c", "-x", "no", "-D", "interactive", "-R", str(self.dupes), stdin="R"
        )
        self.assertEqual(_files(self.tgt), {f"{DAY}/photo.jpg": b"AAAA"})
        self.assertEqual(_files(self.dupes), {"photo_copy.jpg": b"AAAA"})

    def test_lower_r_renames_a_duplicate(self):
        _make_file(self.src / "photo_copy.jpg", b"AAAA")
        _make_file(self.tgt / DAY / "photo.jpg", b"AAAA")
        self.run_op(
            "-c", "-x", "no", "-D", "interactive", "-R", str(self.dupes), stdin="r"
        )
        self.assertEqual(
            _files(self.tgt),
            {
                f"{DAY}/photo.jpg": b"AAAA",
                f"{DAY}/photo_copy_duplicate.jpg": b"AAAA",
            },
        )
        self.assertEqual(_files(self.dupes), {})

    def test_name_conflict_prompt_conflicts_folder(self):
        _make_file(self.src / "img.jpg", b"NEW-CONTENT", T0)
        _make_file(self.tgt / DAY / "img.jpg", b"OLD-CONTENT", T0 + 30)
        self.run_op(
            "-c",
            "-x",
            "no",
            "-D",
            "interactive",
            "--conflict-dir",
            str(self.conflicts),
            stdin="c",
        )
        self.assertEqual(_files(self.tgt), {f"{DAY}/img.jpg": b"OLD-CONTENT"})
        self.assertEqual(_files(self.conflicts), {f"{DAY}/img.jpg": b"NEW-CONTENT"})

    def test_name_conflict_prompt_keep_both(self):
        _make_file(self.src / "img.jpg", b"NEW-CONTENT", T0)
        _make_file(self.tgt / DAY / "img.jpg", b"OLD-CONTENT", T0 + 30)
        self.run_op("-c", "-x", "no", "-D", "interactive", stdin="k")
        self.assertEqual(
            _files(self.tgt),
            {
                f"{DAY}/img.jpg": b"OLD-CONTENT",
                f"{DAY}/img_duplicate.jpg": b"NEW-CONTENT",
            },
        )

    def test_name_conflict_prompt_skip(self):
        _make_file(self.src / "img.jpg", b"NEW-CONTENT", T0)
        _make_file(self.tgt / DAY / "img.jpg", b"OLD-CONTENT", T0 + 30)
        self.run_op("-c", "-x", "no", "-D", "interactive", stdin="s")
        self.assertEqual(_files(self.tgt), {f"{DAY}/img.jpg": b"OLD-CONTENT"})


class TestDuplicateKeywords(unittest.TestCase):
    def test_copy_markers_are_recognised(self):
        for name in (
            "photo_copy.jpg",
            "photo copy.jpg",
            "photo-copy.jpg",
            "photo copy 2.jpg",
            "photo_copy_1.jpg",
            "photo_copy1.jpg",
            "photo_duplicate.jpg",
            "photo_duplicate_001.jpg",
            "photo_backup.jpg",
            "photo_version.jpg",
            "photo_alt.jpg",
            "photo (1).jpg",
            "vacation (12).jpg",
            "IMG_6446 2.mov",
            "Copy of photo.jpg",
            "photo - Copy.jpg",
            "photo_kopie.jpg",
            "photo copia.jpg",
        ):
            with self.subTest(name=name):
                self.assertTrue(op.has_duplicate_keywords(name))

    def test_ordinary_names_are_not_flagged(self):
        for name in (
            "photo.jpg",
            "IMG_0087.JPG",
            "Salt.jpg",
            "Walt and Dad.jpg",
            "Malta_harbour.jpg",
            "altitude.jpg",
            "copyright.jpg",
            "conversion.jpg",
            "photocopy.jpg",
            "backups_of_the_shed.jpg",
            "Trip 2019.jpg",
            "20221023_171427392_iOS.jpg",
            "FEF450F5-5AB4-43E2-8450-4DEC8ED56E11.JPG",
            "IMG_4292-001.JPG",
        ):
            with self.subTest(name=name):
                self.assertFalse(op.has_duplicate_keywords(name))


# ---------------------------------------------------------------------------
# Story 5 - version header
# ---------------------------------------------------------------------------


class TestVersionHeader(_OpTestCase):
    def test_log_header_uses_the_real_release_date(self):
        _make_file(self.src / "photo.jpg", b"AAAA")
        self.run_op("-c", "-x", "no")
        log = (self.tgt / "events.log").read_text(encoding="utf-8")
        self.assertIn(f"Version: {op.__version__}", log)
        self.assertIn(op.__release_date__, log)
        self.assertNotIn("2026-05-12", log)


if __name__ == "__main__":
    unittest.main()
