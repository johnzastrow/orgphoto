#!/usr/bin/env python3
"""
test_v260.py - Tests for v2.6.0

- --removed-list: photos removed on purpose are refused, but only while the
  photo kept in their place is really in the target.
- Verified transfers: the source is deleted only after the copy was compared.
- --audit-redirect: which set-aside files the target really holds. Read-only.
"""

import csv
import errno
import shutil
import sqlite3
from unittest.mock import patch

import pytest

import image_match
import op
from removed_list import RemovedList
from test_conflicts import DAY, T0, _files, _make_file
from test_image_match import _ImageCase, save, scene


def sha(path):
    return op.calculate_file_hash(path)


def pixels(path):
    return image_match.fingerprint(path).pixel_sha


class _ListCase(_ImageCase):
    def make_list(self, *rows, fmt="1"):
        """rows: (file_hash, pixel_sha, kept_file_hash, kept_pixel_sha)"""
        path = self.root / "removed.db"
        path.unlink(missing_ok=True)
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE meta(key, value)")
        conn.execute("INSERT INTO meta VALUES ('format', ?)", (fmt,))
        conn.execute(
            "CREATE TABLE removed(file_hash, pixel_sha, kept_file_hash, kept_pixel_sha)"
        )
        conn.executemany("INSERT INTO removed VALUES (?,?,?,?)", rows)
        conn.commit()
        conn.close()
        return str(path)


class TestRefuse(_ListCase):
    """A burst shot was rejected in favour of another; the phone sends it again."""

    def setUp(self):
        super().setUp()
        self.kept = save(scene(1), self.tgt / DAY / "IMG_1.jpg")
        self.again = save(scene(2), self.src / "IMG_2.jpg")
        self.row = (
            sha(self.again),
            pixels(self.again),
            sha(self.kept),
            pixels(self.kept),
        )

    def test_redirect_mode_sets_it_aside(self):
        content = self.again.read_bytes()
        self.sync("--removed-list", self.make_list(self.row))
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_1.jpg"])
        self.assertEqual(_files(self.dupes), {"IMG_2.jpg": content})
        self.assertIn("[REFUSED - removed on purpose, kept copy is ", self.log())

    def test_other_modes_leave_it_in_the_source(self):
        listed = self.make_list(self.row)
        for mode in ("skip", "content", "rename", "overwrite", "interactive"):
            with self.subTest(mode):
                self.run_op("-m", "-x", "no", "-D", mode, "--removed-list", listed)
                self.assertEqual(self.names(self.src), ["IMG_2.jpg"])
                self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_1.jpg"])

    def test_accept_removed_files_it(self):
        self.sync("--removed-list", self.make_list(self.row), "--accept-removed")
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_1.jpg", f"{DAY}/IMG_2.jpg"])
        self.assertIn("[ACCEPTED - was removed on purpose]", self.log())

    def test_filed_normally_if_the_kept_photo_is_gone(self):
        self.kept.unlink()
        self.sync("--removed-list", self.make_list(self.row))
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_2.jpg"])
        self.assertIn("is not in the target; filed normally", self.log())

    def test_recognised_after_both_were_tagged(self):
        listed = self.make_list(self.row)
        save(scene(1), self.kept, note="Anna")
        save(scene(2), self.again, note="Ben")
        self.sync("--removed-list", listed)
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_1.jpg"])

    def test_without_image_match_only_bytes_count(self):
        self.run_op(*self.production_args(), "--removed-list", self.make_list(self.row))
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_1.jpg"])

    def test_kept_photo_was_itself_replaced_later(self):
        best = save(scene(3), self.tgt / DAY / "IMG_3.jpg")
        replaced = (*self.row[2:], sha(best), pixels(best))
        self.kept.unlink()
        self.sync("--removed-list", self.make_list(self.row, replaced))
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_3.jpg"])
        self.assertEqual(self.names(self.dupes), ["IMG_2.jpg"])

    def test_circular_list_ends_and_files_the_photo(self):
        self.kept.unlink()
        back = (*self.row[2:], *self.row[:2])
        self.sync("--removed-list", self.make_list(self.row, back))
        self.assertEqual(self.names(self.tgt), [f"{DAY}/IMG_2.jpg"])

    def test_stale_index_does_not_prove_the_kept_photo(self):
        """The index says the kept picture is there; the file shows another."""
        self.refresh()
        conn = sqlite3.connect(self.tgt / ".orgphoto_cache.db")
        conn.execute("UPDATE image_fingerprints SET pixel_sha=?", ("a" * 64,))
        conn.commit()
        conn.close()
        row = (*self.row[:2], "b" * 64, "a" * 64)
        self.sync("--removed-list", self.make_list(row))
        self.assertEqual(len(_files(self.tgt)), 2)

    def test_name_taken_by_another_photo_is_still_a_refusal(self):
        save(scene(4), self.tgt / DAY / "IMG_2.jpg")
        self.sync("--removed-list", self.make_list(self.row))
        self.assertEqual(self.names(self.dupes), ["IMG_2.jpg"])
        self.assertEqual(_files(self.conflicts), {})

    def test_copy_still_in_the_target_is_an_ordinary_duplicate(self):
        save(scene(2), self.tgt / DAY / "x.jpg")
        self.sync("--removed-list", self.make_list(self.row), "--accept-removed")
        self.assertEqual(self.names(self.dupes), ["IMG_2.jpg"])
        self.assertNotIn("REFUSED", self.log())

    def test_dry_run(self):
        self.sync("-d", "--removed-list", self.make_list(self.row))
        self.assertEqual(self.names(self.src), ["IMG_2.jpg"])
        self.assertEqual(_files(self.dupes), {})
        self.assertIn("[REFUSED", self.log())

    def test_unusable_list_stops_before_anything_moves(self):
        bad = self.root / "bad.db"
        bad.write_bytes(b"not a database" * 50)
        lists = {
            "missing": str(self.root / "none.db"),
            "not a database": str(bad),
            "version": lambda: self.make_list(self.row, fmt="2"),
            "damaged row": lambda: self.make_list(("xyz", None, "b" * 64, None)),
            "no kept photo": lambda: self.make_list((self.row[0], None, None, None)),
        }
        for label, path in lists.items():
            with self.subTest(label), patch("sys.stderr"):
                with self.assertRaises(SystemExit) as cm:
                    self.sync("--removed-list", path() if callable(path) else path)
                self.assertEqual(cm.exception.code, 1)
                self.assertEqual(self.names(self.src), ["IMG_2.jpg"])

    def test_list_is_not_changed(self):
        path = self.make_list(self.row)
        before = sha(op.Path(path))
        self.sync("--removed-list", path)
        self.assertEqual(sha(op.Path(path)), before)
        self.assertEqual(RemovedList(op.Path(path)).count, 1)


class TestVerifiedTransfer(_ImageCase):
    """As between two drives: renaming is not possible."""

    def setUp(self):
        super().setUp()
        self.file = _make_file(self.src / "a.mov", b"MOVIE" * 1000)
        real = op.os.rename

        def only_within_a_folder(a, b):
            if op.Path(a).parent != op.Path(b).parent:
                raise OSError(errno.EXDEV, "cross-device")
            real(a, b)

        p = patch.object(op.os, "rename", only_within_a_folder)
        p.start()
        self.addCleanup(p.stop)

    def move(self):
        self.run_op(*self.production_args())

    def assert_untouched(self):
        self.assertEqual(_files(self.src), {"a.mov": b"MOVIE" * 1000})
        self.assertEqual(_files(self.tgt), {})

    def test_moved_with_its_time(self):
        self.move()
        self.assertEqual(_files(self.src), {})
        self.assertEqual(_files(self.tgt), {f"{DAY}/a.mov": b"MOVIE" * 1000})
        self.assertEqual((self.tgt / DAY / "a.mov").stat().st_mtime, T0)

    def test_damaged_copy_keeps_the_source(self):
        def damaged(a, b):
            shutil.copyfile(a, b)
            with open(b, "r+b") as f:
                f.write(b"X")

        with patch.object(op.shutil, "copy2", damaged):
            self.move()
        self.assert_untouched()
        self.assertIn("the copy differs from the source", self.log())

    def test_damaged_copy_in_copy_mode(self):
        with patch.object(op.shutil, "copy2", lambda a, b: op.Path(b).write_bytes(b"")):
            self.run_op("-c", "-x", "no")
        self.assert_untouched()

    def test_interrupted_copy_leaves_no_partial_photo(self):
        def interrupted(a, b):
            op.Path(b).write_bytes(b"MOV")
            raise KeyboardInterrupt

        with (
            patch.object(op.shutil, "copy2", interrupted),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.move()
        self.assert_untouched()

    def test_partial_file_after_a_power_cut_is_not_a_photo(self):
        """Nothing could clean up; the next run must not count it as filed."""
        _make_file(
            self.tgt / DAY / f"{op._PARTIAL_PREFIX}a.mov", self.file.read_bytes()
        )
        self.move()
        self.assertEqual(_files(self.tgt), {f"{DAY}/a.mov": b"MOVIE" * 1000})

    def test_source_that_cannot_be_deleted(self):
        real = op.os.unlink

        def locked(path, *a, **k):
            if op.Path(path).name == self.file.name:  # paths may be short names
                raise PermissionError("in use")
            real(path, *a, **k)

        with patch.object(op.os, "unlink", locked):
            self.move()
        self.assertEqual(_files(self.tgt), {f"{DAY}/a.mov": b"MOVIE" * 1000})
        self.assertIn("could not delete", self.log())
        self.move()  # next night: recognised as the file already there
        self.assertEqual(self.names(self.tgt), [f"{DAY}/a.mov"])
        self.assertEqual(self.names(self.dupes), ["a.mov"])


class TestAudit(_ImageCase):
    def setUp(self):
        super().setUp()
        d = self.dupes
        tagged = save(scene(1), self.tgt / DAY / "1.jpg", note="Anna")
        save(scene(2), self.tgt / DAY / "2.jpg", quality=95)
        d.mkdir()
        shutil.copy2(tagged, d / "same.jpg")
        save(scene(1), d / "untagged.jpg")
        save(scene(2), d / "smaller.jpg", quality=50)
        save(scene(3), d / "only_here.jpg")
        _make_file(d / "sub" / "clip.mov", b"only here too")

    def audit(self, *extra, folder=None):
        out = self.root / "audit.csv"
        with patch("builtins.print"):
            op.main(
                ["--audit-redirect", str(folder or self.dupes), str(self.tgt), *extra]
                + ["--audit-report", str(out)]
            )
        with open(out, encoding="utf-8-sig", newline="") as f:
            return {op.Path(r["file"]).name: r["result"] for r in csv.DictReader(f)}

    def test_results_and_nothing_changes(self):
        before = _files(self.dupes), _files(self.tgt)
        self.assertEqual(
            self.audit("--image-match", "similar"),
            {
                "same.jpg": "identical",
                "untagged.jpg": "same picture",
                "smaller.jpg": "looks alike",
                "only_here.jpg": "unique",
                "clip.mov": "unique",
            },
        )
        self.assertEqual((_files(self.dupes), _files(self.tgt)), before)

    def test_bytes_only(self):
        got = self.audit()
        self.assertEqual([n for n, r in got.items() if r != "unique"], ["same.jpg"])

    def test_folder_inside_the_target_does_not_match_itself(self):
        inside = self.tgt / "Duplicates"
        shutil.copytree(self.dupes, inside)
        got = self.audit("--image-match", "pixels", folder=inside)
        self.assertEqual(got["only_here.jpg"], "unique")
        self.assertEqual(got["same.jpg"], "identical")

    def test_match_is_read_again(self):
        """The file changed after the index was read: no longer proof."""
        real = op.TargetHashCache

        def then_changed(*a, **k):
            cache = real(*a, **k)
            (self.tgt / DAY / "1.jpg").write_bytes(b"other")
            return cache

        with patch.object(op, "TargetHashCache", then_changed):
            self.assertEqual(self.audit()["same.jpg"], "unique")

    def test_folder_that_contains_the_target_is_refused(self):
        with patch("sys.stderr"), self.assertRaises(SystemExit) as cm:
            self.audit(folder=self.root)
        self.assertEqual(cm.exception.code, 2)


@pytest.mark.parametrize(
    "args",
    [
        ["-c", "-N", "--removed-list", "x.db", "a", "b"],
        ["-c", "--accept-removed", "a", "b"],
        ["-m", "--audit-redirect", "d", "a", "b"],
        ["-O", "--audit-redirect", "d", "a"],
        ["-c", "--audit-report", "x.csv", "a", "b"],
        ["--audit-redirect", "d", "--audit-report", "photo.jpg", "a"],
    ],
)
def test_invalid_combinations_are_rejected(args, capsys):
    with pytest.raises(SystemExit) as e:
        op.parse_arguments(args)
    assert e.value.code == 2
