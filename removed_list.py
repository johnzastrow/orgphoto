#!/usr/bin/env python3
"""
removed_list.py - photos that were removed from the collection on purpose.

A clean-up tool that removes a redundant photo (the HEIC beside a JPG, a
rejected burst shot) writes it to a list. Phones and inboxes often still hold
that photo and send it again. With --removed-list, op.py refuses it.

The list is an SQLite file, opened read-only here:

  meta(key, value)      must contain ('format', '1')
  removed(
    file_hash TEXT,        SHA-256 of the removed file
    pixel_sha TEXT,        its image_match pixel hash, or NULL
    kept_file_hash TEXT,   SHA-256 of the photo kept in its place
    kept_pixel_sha TEXT)   its pixel hash, or NULL

Rule: a photo is refused only while the one kept in its place is really in the
collection. If that one is gone, the incoming photo may be the last copy, so it
is filed like any other.
"""

import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

FORMAT = "1"
_HEX64 = re.compile(r"[0-9a-f]{64}")


class Entry(NamedTuple):
    kept_file_hash: str
    kept_pixel_sha: str  # "" if unknown


class RemovedList:
    """The list in memory. Raises ValueError if the file is not usable."""

    def __init__(self, path: Path):
        self._by_file = defaultdict(list)
        self._by_pixels = defaultdict(list)
        self.count = 0
        if not path.is_file():
            raise ValueError("file not found")
        try:
            conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                version = dict(conn.execute("SELECT key, value FROM meta")).get(
                    "format"
                )
                if str(version) != FORMAT:
                    raise ValueError(
                        f"list format {version} is not supported, need {FORMAT}"
                    )
                rows = conn.execute(
                    "SELECT file_hash, pixel_sha, kept_file_hash, kept_pixel_sha "
                    "FROM removed"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error as e:
            raise ValueError(f"not a readable list of removed photos: {e}") from e
        for row in rows:
            # A damaged row could hide a photo, so do not guess what it meant
            file_hash, pixels, kept_hash, kept_pixels = (v or "" for v in row)
            if not (_is_hash(file_hash) and _is_hash(kept_hash)) or not all(
                v == "" or _is_hash(v) for v in (pixels, kept_pixels)
            ):
                raise ValueError("the list of removed photos contains damaged rows")
            entry = Entry(kept_hash, kept_pixels)
            self._by_file[file_hash].append(entry)
            if pixels:
                self._by_pixels[pixels].append(entry)
            self.count += 1

    def find_kept(self, file_hash: str, pixel_sha: str, find_files):
        """
        Look up an incoming photo.

        find_files(file_hash, pixel_sha) returns the files in the collection
        with that content or picture.

        Returns (listed, kept): whether the photo is on the list, and the file
        kept in its place, or None if there is none any more. A kept photo may
        itself have been removed later in favour of another, so the search
        follows the list.
        """
        todo = self._entries(file_hash, pixel_sha)
        listed, seen = bool(todo), set()
        while todo:
            entry = todo.pop()
            if entry in seen:
                continue
            seen.add(entry)
            files = find_files(*entry)
            if files:
                return True, files[0]
            todo.extend(self._entries(*entry))
        return listed, None

    def _entries(self, file_hash: str, pixel_sha: str) -> list:
        found = list(self._by_file.get(file_hash, ()))
        if pixel_sha:
            found += self._by_pixels.get(pixel_sha, ())
        return found


def _is_hash(value) -> bool:
    return isinstance(value, str) and bool(_HEX64.fullmatch(value))
