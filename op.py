#!/usr/bin/env python

r"""
op.py - Organize and copy/move photos and videos by date

SUMMARY:
--------
This script scans a source directory (recursively) for files (all types by default, or specified extensions),
extracts their creation date (preferably from EXIF metadata, or falls back to the file system date),
and copies or moves them into subfolders in a destination directory, organized by date (YYYY_MM_DD).

FEATURES:
---------
- Processes all file types by default, or only the extensions you name.
- Uses the EXIF or video recording date; can fall back to the file system date.
- Copies or moves. A file moved to another drive, and every copy, is compared with
  its source before the source is deleted.
- Never overwrites an existing file. A file that only shares a name with another is
  not treated as a duplicate.
- Finds duplicates by content anywhere in the destination (SHA-256), and optionally by
  the picture itself, so a photo that was tagged later is still recognised.
- Records look-alike photos (resized, re-compressed, burst shots) and reports them.
- Refuses photos that were removed from the collection on purpose.
- Checks whether the files in a duplicates folder are really in the collection.
- Keeps a hash cache in the destination, so later runs only read new files.
- Dry run mode, progress display and a detailed log (events.log).

USAGE EXAMPLES:
---------------
With the Windows program, type "op" in place of "python op.py".

BASICS
1. Copy all file types into date folders:
    python op.py -c Z:\photosync target/

2. Move JPG files, skipping files without an EXIF date:
    python op.py -m -j jpg Z:\photosync target/

3. Copy several types, using the file system date if there is no EXIF date:
    python op.py -c -x no -j gif,png,jpg,mov,mp4 Z:\photosync target/

4. Only files that have no EXIF date:
    python op.py -c -x fs -j jpg Z:\photosync target/

5. Preview a move without changing any photo:
    python op.py -m -d -j jpg Z:\photosync target/

6. Verbose log:
    python op.py -m -v -j png,jpeg Z:\photosync target/

DUPLICATES AND NAME CONFLICTS
7. Skip identical files, keep different files that share a name:
    python op.py -c -D content Z:\photosync target/

8. Decide each case yourself:
    python op.py -m -D interactive Z:\photosync target/

9. Keep every incoming file, duplicates under a new name (photo_copy.jpg):
    python op.py -c -D rename -K copy Z:\photosync target/

10. Set duplicates aside in target/Duplicates and name conflicts in
    target/NameConflicts:
    python op.py -m -D redirect Z:\photosync target/

11. The same, with both folders outside the collection (recommended):
    python op.py -m -D redirect -R C:\Dupes --conflict-dir C:\NameConflicts Z:\photosync target/

SAME PICTURE, DIFFERENT FILE
12. Also recognise a photo whose tags or captions were changed after it was filed:
    python op.py -m -D redirect -R C:\Dupes --image-match pixels Z:\photosync target/

13. Also record look-alikes (they are still filed normally):
    python op.py -m -D redirect -R C:\Dupes --image-match similar Z:\photosync target/

14. List the recorded groups of same and similar photos in a spreadsheet file:
    python op.py --similar-report groups.csv target/

PHOTOS REMOVED ON PURPOSE
15. Refuse photos that a clean-up tool removed and put on its list:
    python op.py -m -D redirect -R C:\Dupes --image-match similar --removed-list removed.db Z:\photosync target/

16. File them anyway, this time:
    python op.py -m -D redirect -R C:\Dupes --image-match similar --removed-list removed.db --accept-removed Z:\photosync target/

CHECKING A DUPLICATES FOLDER
17. Before deleting anything from it: which files are really in the collection?
    python op.py --audit-redirect C:\Dupes --image-match similar --audit-report audit.csv target/

18. Quick check, identical files only:
    python op.py --audit-redirect C:\Dupes target/

LARGE COLLECTIONS
19. Refresh the hash cache and exit (for a scheduled job):
    python op.py -O -B target/

20. Build the image index ahead of the next import, with 8 threads:
    python op.py -O --image-match similar --workers 8 target/

21. Load image fingerprints that another machine computed:
    python op.py -O --import-fingerprints seed.db target/

22. Keep the cache on a faster drive (use the same -C in every run):
    python op.py -c -C D:\cache Z:\photosync target/

23. Fastest: compare only files that share a name (misses other duplicates):
    python op.py -c -N Z:\photosync target/

24. Read all dates with hachoir, if a date looks wrong:
    python op.py -c --no-fast-exif Z:\photosync target/

Without -m or -c, the script offers a dry run that simulates moving files.

See --help for all options.
"""

# Standard library imports
import sys
import datetime
import errno
import logging
import shutil
import argparse
import csv
from pathlib import Path
import os
import hashlib
import sqlite3
import re
import struct
import time
from typing import NamedTuple

# Optional fast EXIF extraction (header-only, much faster than hachoir for images)
try:
    import exifread

    _HAS_EXIFREAD = True
except ImportError:
    _HAS_EXIFREAD = False

# Third-party library imports for metadata extraction
from hachoir.parser import createParser
from hachoir.metadata import extractMetadata
from hachoir.core import config

# Suppress hachoir warnings to keep console output clean
config.quiet = True

# Suppress exifread warnings (e.g. "Webp file does not have exif data.")
logging.getLogger("exifread").setLevel(logging.CRITICAL)

# Script version information
# Version History:
# v1.3.x - Original comprehensive duplicate detection system
# v1.4.0 - Added all file types as default (no extension requirement)
#          Enhanced comprehensive help text for all options
# v1.4.1 - Updated documentation and README with new features and examples
# v1.5.0 - Added version display in help output header and when run without arguments
#          Enhanced user experience with version visibility throughout interface
# v1.5.1 - Fixed version output appearing multiple times
# v1.6.0 - Added detailed conflict logging showing duplicate files and conflict reasons
#          Logs conflicting file paths and whether conflict is filename, content, or both
# v2.0.0 - MAJOR UPDATE: Intelligent master file selection system
#          Automatically determines best master file based on: shortest filename, oldest date, no duplicate keywords
#          Demotes existing files when incoming file is better master candidate
#          Protects master files from being overwritten by inferior duplicates
#          Comprehensive logging of master selection criteria and demotion actions
# v2.0.1 - Enhanced session header in log file with clear version information and formatting
#          Improved log readability with structured headers and session separators
# v2.0.2 - Enhanced logging to include full source path for better traceability
#          Log entries now show complete file paths instead of just filenames
# v2.1.0 - Persistent SQLite hash cache: stores SHA-256 hashes in .orgphoto_cache.db
#          Validates cached entries via mtime+size; only rehashes new/modified files
#          Added -C/--cache-dir flag to place cache DB on a faster drive
#          Added -B/--benchmark flag to time hash cache build and report statistics
#          Fast EXIF via exifread now default for image/RAW files (JPEG, HEIC, CR2, NEF,
#          DNG, etc.); falls back to hachoir for video/audio. Use --no-fast-exif to disable.
#          Adds HEIC/RAW format support that hachoir lacks.
# v2.1.1 - Fix logger handler leak: setup_logger() now removes stale FileHandlers from
#          prior invocations before attaching a new one. Previously, running multiple
#          jobs in the same Python process (or from tests) left handlers pointing at
#          deleted log files, causing FileNotFoundError on subsequent log writes.
# v2.2.0 - Added -O/--cache-only mode: build or refresh the SQLite hash cache for a
#          target directory and exit, without copying or moving any files. Intended
#          to be scheduled (cron / Task Scheduler) so subsequent copy jobs find the
#          cache already warm. Useful for stable backup trees with 100k+ files.
# v2.2.1 - Cache build now commits to SQLite incrementally (every 1000 freshly-hashed
#          files) instead of buffering everything in memory until the end of the walk.
#          A crash or kill during a multi-hour build on a 200k-file tree now loses at
#          most ~1000 files of work; the next run resumes from where it left off via
#          the existing mtime+size cache-hit logic.
# v2.2.2 - Fix SQLite handle leak on init failure. TargetHashCache._init_db() now
#          closes a partially-opened connection in its except clause, and __init__
#          closes the cache if _build_cache() raises. Without these fixes, a corrupt
#          DB file or a crash during the cache build would leak the underlying
#          handle. Linux didn't surface this because it allows deleting open files;
#          Windows (WinError 32) would block tempdir cleanup and any later attempt
#          to remove the cache file. No behavior change on the happy path.
# v2.2.3 - Docs-only release. README slimmed from 1063 to <70 lines; deep-dive
#          topics moved into docs/ (usage, examples, duplicates, master selection,
#          performance, install, build, file formats). Added CHANGELOG.md in
#          Keep-a-Changelog format. Removed 12 stale files (~12 MB freed): old
#          main.py, MANIFEST.in, pyinstallerconfig.json, pm.png, the v2.0.1
#          dist/op.exe, v1.x test scaffolding, and unreferenced screenshots.
#          Smaller doc/logo.png and constrained-width README rendering.
# v2.2.4 - Fix crash on files with bogus pre-1970 metadata dates. QuickTime/MP4
#          files whose `creation_time` atom is zero parse to 1904-01-01, and
#          `datetime.timestamp()` on Windows raises OSError 22 (EINVAL) for any
#          pre-epoch datetime via the underlying mktime(). Two-part fix:
#          (1) `get_created_date` and `get_created_date_fast` now drop dates
#          before 1990-01-01 (`_MIN_REASONABLE_DATE`) and return None, so the
#          caller falls back to filesystem mtime; (2) `calculate_master_score`
#          wraps `.timestamp()` in try/except OSError as a defensive guard, so
#          any pre-1970 date that slips past upstream sanitation no longer
#          crashes master selection — it just loses the date tiebreaker.
# v2.2.5 - Cross-platform fix for v2.2.4 master-score guard. Linux's mktime()
#          accepts pre-1970 datetimes and returns a negative timestamp, so the
#          try/except OSError branch never fired there — a sub-threshold date
#          would yield a real (very negative) timestamp and *win* the "oldest
#          wins" master tiebreaker instead of losing it. CI caught this when
#          the v2.2.4 push failed Linux tests. `calculate_master_score` now
#          checks `creation_date < _MIN_REASONABLE_DATE` before calling
#          `.timestamp()`, so the sentinel-on-untrusted-date behavior is
#          identical on both platforms.
# v2.3.0 - Read video recording dates that hachoir misses. hachoir rejects many
#          modern iPhone .MOV files ("Unknown MOV file type"), so they had no
#          date and `-x yes` skipped them on every run. `get_created_date` now
#          falls back to reading the QuickTime `moov/mvhd` atom directly for
#          .mov/.mp4/.m4v/.3gp, converting its UTC time to local time.
# v2.4.0 - SAFETY RELEASE: a filename match is no longer treated as a duplicate.
#          Before this version a file with the same name and date folder as an
#          existing file went through master selection even when its content
#          differed, so in redirect mode a unique photo could be sent to the
#          duplicates folder, and the photo already in the target could be the
#          one moved out. Now content identity is decided only by SHA-256:
#          - Name conflict with different content: the existing file is never
#            touched. redirect mode files the incoming photo in a separate
#            conflicts folder (new --conflict-dir, default NameConflicts);
#            rename/content/overwrite store it beside the existing file under a
#            unique name; skip leaves it in the source.
#          - Identical content in skip/content mode: the target is left as it
#            is (it used to gain a second, `_duplicate` copy).
#          - A master-score tie now goes to the existing file, so re-importing
#            an identical file no longer swaps the two.
#          - -D is validated; a misspelt mode used to fall through and
#            overwrite the existing file.
#          - No operation overwrites an existing destination file.
#          - Interactive "R" (redirect) works; it used to be read as "r".
#          - Duplicate keywords match whole tokens ("photo_copy"), not
#            substrings ("copyright", "Salt").
#          - Files placed outside the target (redirect/conflicts folders) are
#            no longer counted as part of the collection for the rest of the run.
#          - Log header prints the real release date.
# v2.5.0 - Recognise the same picture when the file bytes differ.
#          - New --image-match pixels|similar (default off). "pixels": a file
#            whose decoded picture equals one in the target is handled as a
#            duplicate; the copy in the target always stays (it may have been
#            tagged since). "similar": also records look-alike pairs and groups
#            in the cache database; look-alikes are filed normally.
#          - New --import-fingerprints, --similar-report and --workers.
#          - digiKam's trash folder (.dtrash) is no longer counted as part of
#            the collection.
#          - New module image_match.py; new dependencies pillow and pi-heif.
# v2.6.0 - Refuse photos that were removed on purpose, and safer moves.
#          - New --removed-list FILE: a photo on the list is not filed again
#            while the photo kept in its place is in the target. In redirect
#            mode it goes to the redirect directory; in all other modes it
#            stays in the source. New --accept-removed files it anyway.
#          - New --audit-redirect DIR: read-only check of which files in a
#            duplicates folder are really in the target. --audit-report FILE.csv.
#          - Files moved between drives, and all copies, are compared with the
#            source (SHA-256) before the source is deleted. An interrupted copy
#            never leaves a partial file under a photo's name.
#          - New module removed_list.py.
__version__ = "2.6.0"
__release_date__ = "2026-12-14"
myversion = f"v. {__version__} {__release_date__}"


def calculate_file_hash(file_path: Path, algorithm: str = "sha256") -> str:
    """
    Calculate hash of a file for content comparison.

    Args:
        file_path (Path): Path to the file to hash
        algorithm (str): Hash algorithm to use (default: sha256)

    Returns:
        str: Hexadecimal hash string, or empty string if error
    """
    try:
        hash_obj = hashlib.new(algorithm)
        with open(file_path, "rb") as f:
            # Read file in chunks to handle large files efficiently
            for chunk in iter(lambda: f.read(8192), b""):
                hash_obj.update(chunk)
        return hash_obj.hexdigest()
    except Exception as e:
        logging.getLogger(__name__).error(
            f"Failed to calculate hash for {file_path}: {e}"
        )
        return ""


def generate_unique_filename(dest_file_path: Path) -> Path:
    """
    Generate a unique filename by adding a numeric suffix.

    Args:
        dest_file_path (Path): Original destination file path

    Returns:
        Path: Unique file path with suffix if needed
    """
    if not dest_file_path.exists():
        return dest_file_path

    base_name = dest_file_path.stem
    suffix = dest_file_path.suffix
    parent = dest_file_path.parent
    counter = 1

    while True:
        new_name = f"{base_name}_{counter:03d}{suffix}"
        new_path = parent / new_name
        if not new_path.exists():
            return new_path
        counter += 1

        # Safety limit to prevent infinite loop
        if counter > 9999:
            raise ValueError(f"Too many duplicates for {dest_file_path}")


def generate_duplicate_filename(
    original_path: Path, duplicate_keyword: str = "duplicate"
) -> Path:
    """
    Generate a duplicate filename by inserting the duplicate keyword.

    Args:
        original_path (Path): Original file path
        duplicate_keyword (str): Keyword to insert (default: "duplicate")

    Returns:
        Path: New path with duplicate keyword inserted

    Example:
        photo.jpg -> photo_duplicate.jpg
        vacation_2023.png -> vacation_2023_duplicate.png
    """
    base_name = original_path.stem
    suffix = original_path.suffix
    parent = original_path.parent

    duplicate_name = f"{base_name}_{duplicate_keyword}{suffix}"
    return parent / duplicate_name


def generate_unique_duplicate_filename(
    dest_dir: Path, filename: str, duplicate_keyword: str = "duplicate"
) -> Path:
    """
    Generate a unique duplicate filename with incrementing numbers if needed.

    Args:
        dest_dir (Path): Destination directory
        filename (str): Original filename
        duplicate_keyword (str): Keyword to insert

    Returns:
        Path: Unique duplicate filename path

    Examples:
        photo.jpg -> photo_duplicate.jpg (if unique)
        photo.jpg -> photo_duplicate_001.jpg (if photo_duplicate.jpg exists)
        photo.jpg -> photo_duplicate_002.jpg (if photo_duplicate_001.jpg exists)
    """
    original_path = dest_dir / filename
    base_duplicate = generate_duplicate_filename(original_path, duplicate_keyword)

    if not base_duplicate.exists():
        return base_duplicate

    # If duplicate filename exists, add incrementing numbers
    base_name = original_path.stem
    suffix = original_path.suffix
    counter = 1

    while True:
        new_name = f"{base_name}_{duplicate_keyword}_{counter:03d}{suffix}"
        new_path = dest_dir / new_name
        if not new_path.exists():
            return new_path
        counter += 1

        # Safety limit to prevent infinite loop
        if counter > 9999:
            raise ValueError(f"Too many duplicates for {original_path}")


def parse_duplicate_handling(duplicate_handling_str: str) -> dict:
    """
    Parse duplicate handling string into a dictionary of enabled modes.

    Args:
        duplicate_handling_str (str): Comma-separated duplicate handling modes

    Returns:
        dict: Dictionary with modes as keys and True as values

    Example:
        "redirect,rename" -> {"redirect": True, "rename": True}
        "skip" -> {"skip": True}
    """
    valid_modes = {"skip", "overwrite", "rename", "content", "interactive", "redirect"}

    # Split by comma and clean up
    modes = [mode.strip().lower() for mode in duplicate_handling_str.split(",")]

    # Validate modes
    for mode in modes:
        if mode not in valid_modes:
            raise ValueError(
                f"Invalid duplicate handling mode: '{mode}'. Valid modes: {', '.join(valid_modes)}"
            )

    # Check for conflicting modes
    conflicts = [
        ("skip", "overwrite"),
        ("skip", "redirect"),
        ("skip", "rename"),
        ("overwrite", "redirect"),
        ("overwrite", "rename"),
    ]

    enabled_modes = set(modes)
    for mode1, mode2 in conflicts:
        if mode1 in enabled_modes and mode2 in enabled_modes:
            raise ValueError(
                f"Conflicting duplicate handling modes: '{mode1}' and '{mode2}' cannot be used together"
            )

    return {mode: True for mode in modes}


def setup_redirect_directory(target_dir: Path, redirect_dir_name: str, logger) -> Path:
    """
    Set up the redirect directory for duplicate files.

    Args:
        target_dir (Path): Main target directory
        redirect_dir_name (str): Name or path of redirect directory
        logger: Logger instance

    Returns:
        Path: Full path to redirect directory
    """
    # Handle absolute vs relative paths
    if Path(redirect_dir_name).is_absolute():
        redirect_path = Path(redirect_dir_name)
    else:
        redirect_path = target_dir / redirect_dir_name

    # Create redirect directory if it doesn't exist
    try:
        redirect_path.mkdir(parents=True, exist_ok=True)
        logger.info(f"Redirect directory ready: {redirect_path}")
        return redirect_path
    except Exception as e:
        logger.error(f"Failed to create redirect directory {redirect_path}: {e}")
        raise


class TargetHashCache:
    """
    Cache for storing and managing SHA256 hashes of files in the target directory.
    Provides comprehensive duplicate detection across the entire target tree.

    Hashes are persisted in a SQLite database (.orgphoto_cache.db) so that
    subsequent runs can skip rehashing unchanged files.  A file is considered
    unchanged when both its mtime and size match the cached values.
    """

    _SCHEMA_VERSION = "1"
    _DB_FILENAME = ".orgphoto_cache.db"
    # Files to skip when scanning the target directory
    _SKIP_SUFFIXES = {".db", ".db-wal", ".db-shm"}
    # Folders that are not part of the collection. A photo whose only match is
    # in digiKam's trash must not be treated as a duplicate: emptying the trash
    # would then delete the last copy in the collection.
    _SKIP_DIRS = {".dtrash"}
    # Commit accumulated hashes to SQLite every N freshly-hashed files so that
    # a crash mid-build only loses up to ~N files of work. With 200k-file
    # backup trees the build can take hours; without batching, an interrupt
    # would force a full rebuild on the next run.
    _COMMIT_BATCH_SIZE = 1000

    def __init__(self, target_dir: Path, logger, cache_dir: Path = None):
        self.target_dir = target_dir
        self.logger = logger
        # Dictionary mapping hash -> list of file paths with that hash
        self.hash_to_files = {}
        # Dictionary mapping file path -> (hash, mtime) for cache invalidation
        self.file_to_hash_mtime = {}
        # SQLite connection (None = in-memory-only fallback)
        self.conn = None

        # Determine where to place the DB file
        db_dir = cache_dir if cache_dir is not None else target_dir
        self.db_path = db_dir / self._DB_FILENAME

        self._init_db()
        try:
            self._build_cache()
        except Exception:
            # On Windows, an open SQLite handle keeps the .db / .db-wal files
            # locked and blocks tempdir cleanup (WinError 32). Make sure a
            # failed build releases the connection before propagating.
            self.close()
            raise

    # ------------------------------------------------------------------
    # SQLite helpers
    # ------------------------------------------------------------------

    def _init_db(self):
        """Open or create the SQLite cache database."""
        try:
            # Ensure parent directory exists
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

            self.conn = sqlite3.connect(str(self.db_path))
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")

            # Create tables
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS cache_meta "
                "(key TEXT PRIMARY KEY, value TEXT)"
            )
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS file_hashes ("
                "  file_path TEXT PRIMARY KEY,"
                "  file_hash TEXT NOT NULL,"
                "  file_size INTEGER NOT NULL,"
                "  file_mtime REAL NOT NULL"
                ")"
            )
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_file_hash ON file_hashes(file_hash)"
            )

            # Check schema version
            row = self.conn.execute(
                "SELECT value FROM cache_meta WHERE key='schema_version'"
            ).fetchone()
            if row is None:
                self.conn.execute(
                    "INSERT INTO cache_meta (key, value) VALUES ('schema_version', ?)",
                    (self._SCHEMA_VERSION,),
                )
                self.conn.commit()
            elif row[0] != self._SCHEMA_VERSION:
                self.logger.info(
                    f"Cache schema changed ({row[0]} -> {self._SCHEMA_VERSION}), rebuilding"
                )
                self.conn.execute("DROP TABLE IF EXISTS file_hashes")
                self.conn.execute(
                    "CREATE TABLE file_hashes ("
                    "  file_path TEXT PRIMARY KEY,"
                    "  file_hash TEXT NOT NULL,"
                    "  file_size INTEGER NOT NULL,"
                    "  file_mtime REAL NOT NULL"
                    ")"
                )
                self.conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_file_hash ON file_hashes(file_hash)"
                )
                self.conn.execute(
                    "UPDATE cache_meta SET value=? WHERE key='schema_version'",
                    (self._SCHEMA_VERSION,),
                )
                self.conn.commit()

            self.logger.debug(f"Hash cache database: {self.db_path}")

        except Exception as e:
            self.logger.warning(
                f"Failed to initialise hash cache database ({e}); "
                "falling back to in-memory cache"
            )
            # Close any partially-opened handle. Without this, Windows holds
            # a lock on the .db / .db-wal files and blocks later cleanup.
            if self.conn is not None:
                try:
                    self.conn.close()
                except Exception:
                    pass
            self.conn = None

    def _flush_inserts(self, rows):
        """Commit a batch of (rel_path, hash, size, mtime) rows to SQLite.

        Errors are logged but not raised — a failed batch should not abort the
        whole build. The in-memory cache state still reflects the hashes, so
        duplicate detection works for the current run; the next run will just
        rehash those files.
        """
        if self.conn is None or not rows:
            return
        try:
            self.conn.executemany(
                "INSERT OR REPLACE INTO file_hashes "
                "(file_path, file_hash, file_size, file_mtime) "
                "VALUES (?, ?, ?, ?)",
                rows,
            )
            self.conn.commit()
        except Exception as e:
            self.logger.warning(f"Failed to persist hash batch ({len(rows)} rows): {e}")
            try:
                self.conn.rollback()
            except Exception:
                pass

    def _build_cache(self):
        """Build the hash cache by scanning target directory and reusing persisted hashes."""
        if not self.target_dir.exists():
            return

        self.logger.info("Building comprehensive hash cache of target directory...")
        print("Building hash cache of target directory...", flush=True)
        self._build_start_time = time.monotonic()

        # Load existing DB rows keyed by relative POSIX path
        db_rows = {}
        if self.conn is not None:
            for row in self.conn.execute(
                "SELECT file_path, file_hash, file_size, file_mtime FROM file_hashes"
            ):
                db_rows[row[0]] = (row[1], row[2], row[3])  # hash, size, mtime

        reused = 0
        hashed = 0
        stale = set(db_rows.keys())  # will remove keys we see on disk
        pending = []  # (rel_path, hash, size, mtime) awaiting flush to SQLite

        for file_path in self.target_dir.rglob("*"):
            if not file_path.is_file():
                continue
            # Skip our own database files
            if file_path.suffix in self._SKIP_SUFFIXES and file_path.stem.startswith(
                ".orgphoto_cache"
            ):
                continue

            if file_path.name.startswith(_PARTIAL_PREFIX):
                continue  # left by an interrupted copy; not a photo

            relative = file_path.relative_to(self.target_dir)
            if self._SKIP_DIRS.intersection(relative.parts[:-1]):
                continue  # any old row for it is purged below as stale
            rel_path = relative.as_posix()
            stale.discard(rel_path)

            try:
                st = file_path.stat()
                file_size = st.st_size
                file_mtime = st.st_mtime
            except OSError as e:
                self.logger.warning(f"Cannot stat {file_path}: {e}")
                continue

            # Check if cached entry is still valid
            cached = db_rows.get(rel_path)
            if (
                cached is not None
                and cached[1] == file_size
                and cached[2] == file_mtime
            ):
                # Reuse cached hash
                file_hash = cached[0]
                reused += 1
            else:
                # Compute hash
                file_hash = calculate_file_hash(file_path)
                if not file_hash:
                    continue
                hashed += 1
                pending.append((rel_path, file_hash, file_size, file_mtime))

                # Flush in batches so a mid-build crash loses at most one batch.
                if len(pending) >= self._COMMIT_BATCH_SIZE:
                    self._flush_inserts(pending)
                    pending.clear()

            # Populate in-memory structures
            if file_hash not in self.hash_to_files:
                self.hash_to_files[file_hash] = []
            self.hash_to_files[file_hash].append(file_path)
            self.file_to_hash_mtime[file_path] = (file_hash, file_mtime)

            total = reused + hashed
            if total % 500 == 0:
                elapsed = time.monotonic() - self._build_start_time
                print(
                    f"\r\033[K  {total} files scanned ({reused} cached, {hashed} hashed) [{elapsed:.1f}s]",
                    end="",
                    flush=True,
                )
                self.logger.debug(f"Cached {total} file hashes...")

        # Flush any remaining inserts and remove stale entries. Stale removal
        # has to wait until the full walk is done — we can't know what's gone
        # until we've seen everything on disk.
        if pending:
            self._flush_inserts(pending)
            pending.clear()
        if self.conn is not None and stale:
            try:
                cur = self.conn.cursor()
                for rel_path in stale:
                    cur.execute(
                        "DELETE FROM file_hashes WHERE file_path=?", (rel_path,)
                    )
                self.conn.commit()
            except Exception as e:
                self.logger.warning(f"Failed to purge stale cache entries: {e}")

        elapsed = time.monotonic() - self._build_start_time
        total_files = reused + hashed
        # Clear progress line and print summary to console
        print(
            f"\r\033[K  Hash cache ready: {total_files} files "
            f"({reused} cached, {hashed} hashed) in {elapsed:.1f}s"
        )
        self.logger.info(
            f"Hash cache built: {total_files} files indexed, "
            f"{len(self.hash_to_files)} unique hashes "
            f"(reused: {reused}, hashed: {hashed}, stale removed: {len(stale)}) "
            f"in {elapsed:.2f}s"
        )
        # Store stats for benchmark reporting
        self._build_stats = {
            "reused": reused,
            "hashed": hashed,
            "stale_removed": len(stale),
            "total_files": total_files,
            "elapsed_seconds": elapsed,
        }

    def find_duplicates(self, source_file_path: Path, source_hash: str = None):
        """
        Find all files in target directory that have the same hash as source file.

        Args:
            source_file_path (Path): Path to source file to check
            source_hash (str, optional): Pre-calculated hash of source file

        Returns:
            list: List of Path objects that are duplicates of the source file
        """
        if source_hash is None:
            source_hash = calculate_file_hash(source_file_path)

        if not source_hash:
            return []

        return self.hash_to_files.get(source_hash, [])

    def add_file(self, file_path: Path, file_hash: str = None):
        """
        Add a newly processed file to the cache.

        Args:
            file_path (Path): Path to the file that was added
            file_hash (str, optional): Pre-calculated hash of the file
        """
        if file_hash is None:
            file_hash = calculate_file_hash(file_path)

        if file_hash:
            st = file_path.stat()
            file_mtime = st.st_mtime
            file_size = st.st_size

            # Add to hash->files mapping
            if file_hash not in self.hash_to_files:
                self.hash_to_files[file_hash] = []
            self.hash_to_files[file_hash].append(file_path)

            # Add to file->hash mapping
            self.file_to_hash_mtime[file_path] = (file_hash, file_mtime)

            # Persist to DB
            if self.conn is not None:
                try:
                    rel_path = file_path.relative_to(self.target_dir).as_posix()
                    self.conn.execute(
                        "INSERT OR REPLACE INTO file_hashes "
                        "(file_path, file_hash, file_size, file_mtime) "
                        "VALUES (?, ?, ?, ?)",
                        (rel_path, file_hash, file_size, file_mtime),
                    )
                    self.conn.commit()
                except Exception as e:
                    self.logger.debug(f"Failed to persist hash for {file_path}: {e}")

    def invalidate_file(self, file_path: Path):
        """
        Remove a file from the cache (e.g., if it was deleted or modified).

        Args:
            file_path (Path): Path to the file to remove from cache
        """
        if file_path in self.file_to_hash_mtime:
            old_hash, _ = self.file_to_hash_mtime[file_path]

            # Remove from file->hash mapping
            del self.file_to_hash_mtime[file_path]

            # Remove from hash->files mapping
            if old_hash in self.hash_to_files:
                try:
                    self.hash_to_files[old_hash].remove(file_path)
                    # Clean up empty hash entries
                    if not self.hash_to_files[old_hash]:
                        del self.hash_to_files[old_hash]
                except ValueError:
                    pass  # File wasn't in the list

            # Remove from DB
            if self.conn is not None:
                try:
                    rel_path = file_path.relative_to(self.target_dir).as_posix()
                    self.conn.execute(
                        "DELETE FROM file_hashes WHERE file_path=?", (rel_path,)
                    )
                    self.conn.commit()
                except Exception as e:
                    self.logger.debug(f"Failed to remove hash for {file_path}: {e}")

    def get_stats(self):
        """Return cache statistics."""
        return {
            "total_files": len(self.file_to_hash_mtime),
            "unique_hashes": len(self.hash_to_files),
            "duplicate_groups": sum(
                1 for files in self.hash_to_files.values() if len(files) > 1
            ),
        }

    def get_build_stats(self):
        """Return build timing statistics (for benchmark reporting)."""
        return getattr(self, "_build_stats", None)

    def close(self):
        """Close the SQLite connection."""
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None


# Copies in progress. Never counted as part of the collection.
_PARTIAL_PREFIX = ".orgphoto-partial-"


def transfer_file(source: Path, dest: Path, action: str, source_hash=None, logger=None):
    """
    Move or copy one file to a destination that does not exist yet.

    On one drive a move is a rename. Otherwise the file is copied under a
    temporary name, read back and compared with the source by SHA-256, and only
    then given its real name; a move deletes the source last. So a failure at
    any point leaves the source complete.

    Raises OSError, or ValueError if the copy differs from the source.
    """
    if action == "move" and os.stat(source).st_dev == os.stat(dest.parent).st_dev:
        try:
            os.rename(source, dest)
            return
        except OSError as e:
            # Same drive by number but not for renaming (some network shares,
            # bind mounts): copy instead. Anything else is a real failure.
            if e.errno != errno.EXDEV and getattr(e, "winerror", None) != 17:
                raise

    partial = dest.with_name(_PARTIAL_PREFIX + dest.name)
    try:
        shutil.copy2(str(source), str(partial))
        # The hash may have been taken a while ago. If the source changed since,
        # this comparison fails and the file is left for the next run.
        expected = source_hash or calculate_file_hash(source)
        if not expected or calculate_file_hash(partial) != expected:
            raise ValueError("the copy differs from the source")
        if dest.exists():
            raise FileExistsError(f"{dest} appeared while copying")
        os.rename(partial, dest)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    if action == "move":
        try:
            os.unlink(source)
        except OSError as e:
            # Filed and verified; the next run will find it is a duplicate
            if logger:
                logger.warning(f"Filed {dest} but could not delete {source}: {e}")


def set_up_logging(destination_dir: Path, verbose: bool):
    """
    Set up logging to a file in the destination directory.

    Args:
        destination_dir (Path): Directory where log file will be created
        verbose (bool): Whether to enable verbose (DEBUG) logging

    Returns:
        logging.Logger: Configured logger instance

    This function creates a logger that writes to a file named 'events.log'
    in the destination directory. The logging level is set based on the verbose flag.
    """
    # Create a logger with the module name
    logger = logging.getLogger(__name__)

    # Set logging level based on verbose flag
    level = logging.DEBUG if verbose else logging.INFO

    # Define log file path in the destination directory
    logfile = destination_dir / "events.log"

    # Ensure the log directory exists
    try:
        logfile.parent.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        print(f"Failed to create log directory: {e}")
        sys.exit(1)

    # Ensure the log file exists
    try:
        if not logfile.exists():
            logfile.touch()
    except Exception as e:
        print(f"Failed to create log file: {e}")
        sys.exit(1)

    # Configure the logger
    logger.setLevel(level)

    # Create a file handler for the log file
    ch = logging.FileHandler(logfile, encoding="utf-8")
    ch.setLevel(level)

    # Define a simple formatter that just prints the message
    formatter = logging.Formatter("%(message)s")
    ch.setFormatter(formatter)

    # Remove any handlers from a previous invocation — their target log file
    # may have been moved or deleted, which would cause emit() to fail.
    for old in list(logger.handlers):
        old.close()
        logger.removeHandler(old)
    logger.addHandler(ch)

    return logger


# Earliest creation date we trust from container metadata. Anything before this
# is almost certainly a default value rather than a real photo date:
#   - QuickTime/MP4 use a 1904 epoch; a zero `creation_time` atom parses as
#     1904-01-01, which is the most common cause of bogus dates in practice.
#   - Unix zero-epoch (1970-01-01) appears in files whose tooling cleared the
#     timestamp field.
#   - Mass-market digital photography did not really start until the mid-1990s.
# Returning None for sub-threshold dates makes the caller fall back to the
# filesystem mtime, which is the right answer for these bogus cases.
_MIN_REASONABLE_DATE = datetime.datetime(1990, 1, 1)


def _is_plausible_creation_date(value) -> bool:
    """True iff *value* is a datetime at or after _MIN_REASONABLE_DATE."""
    return isinstance(value, datetime.datetime) and value >= _MIN_REASONABLE_DATE


# Video containers whose QuickTime `moov/mvhd` header we read directly when
# hachoir finds no date. hachoir rejects many modern iPhone .MOV files outright
# ("Unknown MOV file type"), so their recording date was never found and
# `-x yes` skipped them every run.
_QUICKTIME_EXTENSIONS = {".mov", ".mp4", ".m4v", ".3gp"}
_QUICKTIME_EPOCH = datetime.datetime(1904, 1, 1)


def _iter_quicktime_atoms(f, start, end):
    """Yield (type, body_start, atom_end) for each QuickTime atom in [start, end)."""
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        size, kind = struct.unpack(">I4s", f.read(8))
        header = 8
        if size == 1:  # 64-bit size follows the type
            size = struct.unpack(">Q", f.read(8))[0]
            header = 16
        elif size == 0:  # atom runs to the end of the file
            size = end - pos
        if size < header:
            return  # corrupt size; stop instead of looping forever
        yield kind, pos + header, pos + size
        pos += size


def get_quicktime_created_date(filename: Path, logger):
    """
    Read the recording time from a QuickTime/MP4 `moov/mvhd` atom.

    Only the atom headers are read, so this is cheap even for large videos
    whose `moov` atom sits after the media data. The atom stores UTC seconds
    since 1904; the result is converted to naive local time to match the
    local-time dates exifread returns for photos, so a video recorded in the
    evening is filed under the day it was recorded.

    Returns:
        datetime.datetime or None: Recording time, or None if absent/bogus
    """
    try:
        with open(filename, "rb") as f:
            end = os.fstat(f.fileno()).st_size
            for kind, body, stop in _iter_quicktime_atoms(f, 0, end):
                if kind != b"moov":
                    continue
                for kind2, body2, _ in _iter_quicktime_atoms(f, body, stop):
                    if kind2 != b"mvhd":
                        continue
                    f.seek(body2)
                    version = f.read(4)[0]  # version byte + 3 flag bytes
                    fmt = ">Q" if version == 1 else ">I"
                    (seconds,) = struct.unpack(fmt, f.read(struct.calcsize(fmt)))
                    utc = _QUICKTIME_EPOCH + datetime.timedelta(seconds=seconds)
                    # Check before converting: astimezone() on a pre-1970
                    # datetime raises OSError on Windows (see v2.2.4).
                    if not _is_plausible_creation_date(utc):
                        logger.debug(
                            f"mvhd: rejecting bogus date {utc!r} in {filename}"
                        )
                        return None
                    return (
                        utc.replace(tzinfo=datetime.timezone.utc)
                        .astimezone()
                        .replace(tzinfo=None)
                    )
    except (OSError, struct.error, IndexError, OverflowError) as e:
        logger.debug(f"mvhd: could not read {filename}: {e}")
    return None


def get_created_date(filename: Path, logger):
    """
    Attempt to extract the creation date from the file's metadata.

    Args:
        filename (Path): Path to the file to extract metadata from
        logger (logging.Logger): Logger for recording issues

    Returns:
        datetime.datetime or None: Creation date if found, otherwise None

    Uses hachoir first. For QuickTime/MP4 containers where hachoir finds no
    plausible date, falls back to reading the `mvhd` atom directly.
    """
    created_date = _get_created_date_hachoir(filename, logger)
    if created_date is None and filename.suffix.lower() in _QUICKTIME_EXTENSIONS:
        created_date = get_quicktime_created_date(filename, logger)
    return created_date


def _get_created_date_hachoir(filename: Path, logger):
    """
    Extract the creation date with hachoir.

    It specifically looks for the 'creation_date' metadata field.
    Dates earlier than _MIN_REASONABLE_DATE are rejected as bogus (typically
    QuickTime 1904-epoch zero values) so the caller falls back to FS mtime.
    """
    created_date = None

    # Try to create a parser for the file
    try:
        parser = createParser(str(filename))
    except Exception as e:
        logger.debug(f"Failed to create parser for {filename}: {e}")
        return created_date

    # If parser creation failed, return None
    if not parser:
        logger.debug(f"Unable to parse file for created date: {filename}")
        return created_date

    # Extract metadata using the parser
    try:
        with parser:  # Ensure parser is properly closed
            try:
                metadata = extractMetadata(parser)
            except Exception as err:
                logger.debug(f"Metadata extraction error for {filename}: {err}")
                metadata = None

        # Check if metadata was extracted successfully
        if not metadata:
            logger.debug(f"Unable to extract metadata for {filename}")
        else:
            # Try to get creation date from metadata
            cd = metadata.getValues("creation_date")
            if len(cd) > 0:
                created_date = cd[0]
    except Exception as e:
        logger.debug(f"Error during metadata extraction for {filename}: {e}")

    if created_date is not None and not _is_plausible_creation_date(created_date):
        logger.debug(
            f"Rejecting bogus metadata date {created_date!r} from {filename} "
            f"(before {_MIN_REASONABLE_DATE.date()})"
        )
        return None

    return created_date


# File extensions where exifread is expected to work (JPEG, TIFF, HEIC, RAW formats)
_EXIFREAD_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".jpe",
    ".tif",
    ".tiff",
    ".heic",
    ".heif",
    ".webp",
    ".png",
    ".cr2",
    ".cr3",
    ".nef",
    ".arw",
    ".dng",
    ".orf",
    ".rw2",
    ".raf",
    ".pef",
    ".srw",
}


def get_created_date_fast(filename: Path, logger):
    """
    Fast creation date extraction using exifread (header-only read).

    Tries exifread first for supported image types, then falls back to
    hachoir for video/audio or when exifread fails.

    Args:
        filename (Path): Path to the file to extract metadata from
        logger (logging.Logger): Logger for recording issues

    Returns:
        datetime.datetime or None: Creation date if found, otherwise None
    """
    ext = filename.suffix.lower()

    # Try exifread for supported image/RAW types
    if _HAS_EXIFREAD and ext in _EXIFREAD_EXTENSIONS:
        try:
            with open(filename, "rb") as f:
                tags = exifread.process_file(
                    f, stop_tag="DateTimeOriginal", details=False
                )

            # Try date tags in priority order
            for tag_name in (
                "EXIF DateTimeOriginal",
                "EXIF DateTimeDigitized",
                "Image DateTime",
            ):
                tag = tags.get(tag_name)
                if tag:
                    date_str = str(tag)
                    try:
                        parsed = datetime.datetime.strptime(
                            date_str, "%Y:%m:%d %H:%M:%S"
                        )
                    except ValueError:
                        logger.debug(
                            f"exifread: unparseable date '{date_str}' in {filename}"
                        )
                        continue
                    if not _is_plausible_creation_date(parsed):
                        logger.debug(
                            f"exifread: rejecting bogus date '{date_str}' in "
                            f"{filename} (before {_MIN_REASONABLE_DATE.date()})"
                        )
                        continue
                    return parsed

            logger.debug(f"exifread: no date tags found in {filename}")
        except Exception as e:
            logger.debug(f"exifread failed for {filename}: {e}")

    # Fall back to hachoir (handles video, audio, and anything exifread missed)
    return get_created_date(filename, logger)


def validate_args(source_dir: Path, destination_dir: Path, logger):
    """
    Validate command line arguments for directory paths.

    Args:
        source_dir (Path): Source directory path
        destination_dir (Path): Destination directory path
        logger (logging.Logger): Logger for recording errors

    Exits:
        If source directory doesn't exist or source and destination are the same

    This function ensures that the source directory exists and that source
    and destination directories are not the same to prevent potential data loss.
    """
    # Check if source directory exists
    if not source_dir.exists() or not source_dir.is_dir():
        logger.error(f"Source directory does not exist: {source_dir}")
        sys.exit(1)

    # Check if source and destination are the same
    if source_dir.resolve() == destination_dir.resolve():
        logger.error("Source and destination directories must not be the same.")
        sys.exit(1)


def normalize_extensions(ext_string: str):
    """
    Normalize file extensions to a consistent format.

    Args:
        ext_string (str): Comma-separated list of file extensions

    Returns:
        list: List of normalized extensions, each starting with a dot

    This function processes a comma-separated string of extensions and
    ensures they are lowercase, without leading spaces, and prefixed with a dot.
    """
    # Process each extension in the comma-separated list
    return [
        "." + ext.strip().lower().lstrip(".")  # Ensure lowercase and leading dot
        for ext in ext_string.split(",")  # Split by comma
        if ext.strip()  # Skip empty extensions
    ]


# Words that mark a file as a copy made by another program or by op itself.
_DUP_WORDS = r"copy|duplicate|version|backup|alt|alternative|copie|kopie|copia"

# Each pattern is matched against the lower-cased stem (name without extension).
_DUP_KEYWORD_PATTERNS = [
    # A copy word as the LAST token of the name, optionally numbered:
    # "photo_copy", "photo copy 2", "photo - Copy", "photo_duplicate_001".
    # The word must start the name or follow a separator, so "photocopy",
    # "Salt" and "copyright" do not match.
    re.compile(rf"(?:^|[\s_\-.(])(?:{_DUP_WORDS})(?:[\s_\-]*\(?\d{{1,4}}\)?)?\)?$"),
    # "Copy of photo", "Kopie von photo", "Copia de photo"
    re.compile(r"^(?:copy of|copie de|kopie von|copia de|copia di)\s"),
    # "photo (1)", "photo(2)"
    re.compile(r"\(\d+\)$"),
    # "IMG_6446 2": a space and a one- or two-digit counter. Longer numbers
    # ("Trip 2019") are far more often part of a real name.
    re.compile(r"\s\d{1,2}$"),
]


def has_duplicate_keywords(filename: str) -> bool:
    """
    Check if filename carries a marker suggesting it is a copy of another file.

    Markers are matched as whole tokens at the end (or, for "copy of", the
    start) of the name. Before v2.4.0 the copy words were matched as
    substrings, which flagged ordinary names such as "Salt.jpg" (alt) and
    "copyright.jpg" (copy) and made them lose master selection.

    Args:
        filename (str): Filename to check

    Returns:
        bool: True if a duplicate marker is found, False otherwise
    """
    name_part = Path(filename).stem.lower()
    return any(pattern.search(name_part) for pattern in _DUP_KEYWORD_PATTERNS)


def calculate_master_score(
    file_path: Path, creation_date: datetime.datetime, logger
) -> tuple:
    """
    Calculate a master file score based on multiple criteria.
    Lower score = better master candidate.

    Criteria (in priority order):
    1. No duplicate keywords (highest priority)
    2. Shortest filename
    3. Oldest creation/modification date

    Args:
        file_path (Path): Path to the file
        creation_date (datetime.datetime): Creation date of the file
        logger: Logger instance

    Returns:
        tuple: (has_dup_keywords, filename_length, date_timestamp)
               Lower values = better master candidate
    """
    filename = file_path.name
    has_dup_keywords = has_duplicate_keywords(filename)
    filename_length = len(filename)
    # If a sub-threshold date slips past upstream sanitation, treat it as
    # untrusted: assign a sentinel so the file loses the "oldest wins" date
    # tiebreaker rather than getting picked as master based on a bogus 1904
    # timestamp. Checked before `.timestamp()` so behavior is identical on
    # Windows (where pre-1970 raises OSError 22 from mktime()) and Linux
    # (where pre-1970 silently returns a negative timestamp).
    if creation_date < _MIN_REASONABLE_DATE:
        date_timestamp = float("inf")
    else:
        try:
            date_timestamp = creation_date.timestamp()
        except (OSError, OverflowError, ValueError):
            date_timestamp = float("inf")

    return (has_dup_keywords, filename_length, date_timestamp)


def select_master_file(
    incoming_file: Path,
    incoming_date: datetime.datetime,
    existing_files: list,
    logger,
    fast_exif=False,
) -> tuple:
    """
    Determine which file should be the master among duplicates.

    Args:
        incoming_file (Path): Path to incoming file
        incoming_date (datetime.datetime): Creation date of incoming file
        existing_files (list): List of (Path, datetime) tuples for existing files
        logger: Logger instance

    Returns:
        tuple: (master_path, non_master_files)
               master_path: Path to the file that should be master
               non_master_files: List of paths that should be treated as duplicates
    """
    # Calculate scores for all files
    incoming_score = calculate_master_score(incoming_file, incoming_date, logger)

    candidates = [(incoming_file, incoming_date, incoming_score, "incoming")]

    _get_date = get_created_date_fast if fast_exif else get_created_date
    for existing_path in existing_files:
        # Get the creation date for existing file
        try:
            existing_date = _get_date(existing_path, logger)
            if not existing_date:
                existing_date = datetime.datetime.fromtimestamp(
                    existing_path.stat().st_mtime
                )
        except Exception as e:
            logger.warning(f"Failed to get date for existing file {existing_path}: {e}")
            existing_date = datetime.datetime.now()

        existing_score = calculate_master_score(existing_path, existing_date, logger)
        candidates.append((existing_path, existing_date, existing_score, "existing"))

    # Sort by score (lower is better). On an exact tie an existing file wins:
    # it is already in place, and promoting an equal incoming file would only
    # swap two identical files (and did, on every re-import, before v2.4.0).
    candidates.sort(key=lambda x: (x[2], 0 if x[3] == "existing" else 1))

    # The first candidate is the master
    master_path, master_date, master_score, master_origin = candidates[0]
    non_masters = [c[0] for c in candidates[1:]]

    # Log the selection decision
    logger.info(
        f"  MASTER SELECTION: Chose {master_path.name} as master ({master_origin})"
    )
    logger.info(
        f"    Criteria: has_dup_keywords={master_score[0]}, name_length={master_score[1]}, date={master_date.strftime('%Y-%m-%d %H:%M:%S')}"
    )

    if len(candidates) > 1:
        logger.info(
            f"    Non-masters ({len(non_masters)}): {[p.name for p in non_masters]}"
        )

    return (master_path, non_masters, master_origin)


_DUPLICATE_MODES = ("skip", "overwrite", "rename", "content", "interactive", "redirect")

# Modes in which an incoming file may take over as master from an existing
# file with IDENTICAL content. skip/content/overwrite never promote: with
# identical content already in the target there is nothing to gain, and before
# v2.4.0 promoting there left a second copy behind.
_PROMOTING_MODES = ("redirect", "rename", "interactive")

_DEFAULT_CONFLICT_DIR = "NameConflicts"


class Placement(NamedTuple):
    """Where an incoming file should go, as decided by resolve_destination().

    dest          : final path, or None to leave the file in the source
    demote        : existing files (identical content) to move aside first
    note          : bracketed suffix for the log line, e.g. " [PROMOTED TO MASTER]"
    redirect_path : redirect directory, which interactive mode may create lazily
    """

    dest: Path | None
    demote: list
    note: str
    redirect_path: Path | None


def _is_within(path: Path, root: Path) -> bool:
    """True if *path* lies inside the directory tree *root*."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def resolve_destination(
    *,
    source_path: Path,
    dest_path: Path,
    duplicate_handling: str,
    hash_cache,
    redirect_path,
    conflict_path,
    duplicate_keyword: str,
    logger,
    creation_date,
    source_hash,
    content_duplicates: list,
    name_conflict: bool,
    fast_exif: bool = False,
    comment: str = "",
    space: int = 4,
    pixel_duplicates: list = (),
    kept_instead: Path = None,
) -> Placement:
    """
    Decide where an incoming file goes. Makes no changes to files.

    Four cases, in this order:

    R. kept_instead is set - the photo was removed from the target on purpose
       (--removed-list) and this is the one kept in its place. It is refused:
       set aside in redirect mode, otherwise left in the source.
    B. content_duplicates is not empty - identical content (same SHA-256) is
       already in the target. Master selection runs among those files only.
       pixel_duplicates (same decoded picture, different bytes; only with
       --image-match) are handled the same way, except that the existing file
       always stays master: it may carry tags the incoming one lacks.
    C. name_conflict - the natural destination is occupied by a file with
       DIFFERENT content. This is not a duplicate. The existing file is never
       moved, renamed or overwritten.
    A. neither - the file goes to dest_path.

    When B and C both hold (identical content exists elsewhere AND the natural
    destination is occupied by a different file), the file is handled as a
    duplicate but can never be promoted, so dest_path is never written.

    Raises:
        ValueError: duplicate_handling is not a known mode. Before v2.4.0 an
            unknown mode fell through and overwrote the existing file.
    """
    if duplicate_handling not in _DUPLICATE_MODES:
        raise ValueError(
            f"Invalid duplicate handling mode: '{duplicate_handling}'. "
            f"Valid modes: {', '.join(_DUPLICATE_MODES)}"
        )

    filename = dest_path.name
    date_dir = dest_path.parent

    def skip(reason: str) -> Placement:
        logger.info(f"  {source_path}  {comment:>{space}}    skipped - {reason}")
        return Placement(None, [], "", redirect_path)

    def beside() -> Path:
        # Unique name in the same date folder, e.g. photo_duplicate.jpg
        return generate_unique_duplicate_filename(date_dir, filename, duplicate_keyword)

    def to_redirect() -> Path:
        nonlocal redirect_path
        if not redirect_path:
            redirect_path = setup_redirect_directory(
                date_dir.parent, "Duplicates", logger
            )
        candidate = redirect_path / filename
        if candidate.exists():
            candidate = generate_unique_duplicate_filename(
                redirect_path, filename, duplicate_keyword
            )
        return candidate

    def to_conflicts() -> Path:
        # Keep the date folder so it is obvious where the photo belongs.
        root = conflict_path or (date_dir.parent / _DEFAULT_CONFLICT_DIR)
        return generate_unique_filename(root / date_dir.name / filename)

    def place_non_master(matches: list, skip_reason: str, why: str) -> Placement:
        """Apply the mode to an incoming file that does not become master."""
        if duplicate_handling == "skip":
            return skip(skip_reason)

        if duplicate_handling == "content":
            if matches is content_duplicates:
                skip_reason = "identical content to master"
            return skip(skip_reason)

        if duplicate_handling == "overwrite":
            # Never overwrite the master - store the incoming file under a new name
            final = beside()
            logger.info("    Overwrite blocked - master file protected")
            return Placement(
                final,
                [],
                f" [RENAMED - master protected -> {final.name}]",
                redirect_path,
            )

        if duplicate_handling == "rename":
            final = beside()
            return Placement(
                final, [], f" [RENAMED - {why} -> {final.name}]", redirect_path
            )

        if duplicate_handling == "redirect":
            final = to_redirect()
            return Placement(
                final, [], f" [REDIRECTED - {why} -> {final}]", redirect_path
            )

        if duplicate_handling == "interactive":
            choice = prompt_user_for_duplicate_action(
                source_path, dest_path, True, matches, logger
            )
            if choice == "skip":
                return skip("user choice")
            if choice == "overwrite":
                # Even in interactive mode, protect the master
                final = beside()
                logger.info("    Overwrite blocked - master file protected")
                return Placement(
                    final,
                    [],
                    f" [RENAMED - master protected -> {final.name}]",
                    redirect_path,
                )
            if choice == "rename":
                final = beside()
                return Placement(
                    final,
                    [],
                    f" [RENAMED - user choice -> {final.name}]",
                    redirect_path,
                )
            if choice == "redirect":
                final = to_redirect()
                return Placement(
                    final, [], f" [REDIRECTED - user choice -> {final}]", redirect_path
                )
            raise ValueError(f"Unexpected interactive choice: {choice!r}")

        raise ValueError(f"Unhandled duplicate mode: {duplicate_handling!r}")

    # ---- Case R: removed on purpose --------------------------------------
    if kept_instead:
        # The other modes would file it back into the target, which is exactly
        # what the list is there to prevent.
        if duplicate_handling != "redirect":
            return skip(f"removed on purpose, kept copy is {kept_instead}")
        return Placement(
            to_redirect(),
            [],
            f" [REFUSED - removed on purpose, kept copy is {kept_instead}]",
            redirect_path,
        )

    # ---- Case B: identical content already in the target -----------------
    if pixel_duplicates and not content_duplicates:
        logger.info(
            f"  MASTER RETAINED: {pixel_duplicates[0].name} shows the same picture "
            "and remains as master"
        )
        return place_non_master(
            pixel_duplicates,
            "same picture already in target",
            f"same pixels as {pixel_duplicates[0].name}",
        )

    if content_duplicates:
        master_path, non_masters, master_origin = select_master_file(
            source_path,
            creation_date,
            content_duplicates,
            logger,
            fast_exif=fast_exif,
        )

        # Promotion needs a mode that allows it and a destination that is
        # either free or held by one of the identical files (which is then
        # demoted). It must never displace a file with different content.
        can_promote = duplicate_handling in _PROMOTING_MODES and not name_conflict

        if master_origin == "incoming" and can_promote:
            logger.info(
                f"  MASTER PROMOTION: Incoming file {filename} is the better master"
            )
            demote = [f for f in non_masters if f.exists()]
            for existing_file in demote:
                logger.info(
                    f"    DEMOTION: {existing_file.name} will be moved to duplicate location"
                )
            return Placement(dest_path, demote, " [PROMOTED TO MASTER]", redirect_path)

        if master_origin == "incoming":
            why = (
                f"destination {dest_path.name} holds a different file"
                if name_conflict
                else f"'{duplicate_handling}' mode does not promote"
            )
            logger.info(
                f"  MASTER RETAINED: identical content already in target; "
                f"incoming file not promoted ({why})"
            )
            skip_reason = "identical content already in target"
        else:
            logger.info(
                f"  MASTER RETAINED: Existing file {master_path.name} remains as master"
            )
            skip_reason = "existing file is better master"

        return place_non_master(content_duplicates, skip_reason, "not master")

    # ---- Case C: same name, different content - NOT a duplicate ----------
    if name_conflict:
        if duplicate_handling == "skip":
            return skip("name conflict, different content")

        if duplicate_handling in ("content", "rename", "overwrite"):
            final = beside()
            if duplicate_handling == "overwrite":
                logger.info(
                    "    Overwrite blocked - existing file has different content"
                )
            return Placement(
                final, [], f" [RENAMED - name conflict -> {final.name}]", redirect_path
            )

        if duplicate_handling == "redirect":
            final = to_conflicts()
            return Placement(final, [], f" [NAME CONFLICT -> {final}]", redirect_path)

        if duplicate_handling == "interactive":
            choice = prompt_user_for_name_conflict(source_path, dest_path)
            if choice == "skip":
                return skip("user choice")
            if choice == "keep":
                final = beside()
                return Placement(
                    final,
                    [],
                    f" [RENAMED - user choice -> {final.name}]",
                    redirect_path,
                )
            if choice == "conflicts":
                final = to_conflicts()
                return Placement(
                    final,
                    [],
                    f" [NAME CONFLICT - user choice -> {final}]",
                    redirect_path,
                )
            raise ValueError(f"Unexpected interactive choice: {choice!r}")

        raise ValueError(f"Unhandled duplicate mode: {duplicate_handling!r}")

    # ---- Case A: nothing in the way --------------------------------------
    return Placement(dest_path, [], "", redirect_path)


def handle_file_operation(
    source_path: Path,
    dest_path: Path,
    action: str,
    duplicate_handling: str,
    hash_cache,
    redirect_path: Path,
    duplicate_keyword: str,
    dryrun: bool,
    logger,
    creation_date,
    comment: str,
    space: int,
    filename: str,
    flag_action: str,
    fast_exif=False,
    conflict_path: Path = None,
    image_index=None,
    removed=None,
    accept_removed=False,
):
    """
    Place one incoming file, with duplicate and name-conflict handling.

    Content identity is decided by SHA-256 and, when image_index is given, by
    equality of the decoded pixels. A file that merely shares a name with an
    existing file is a name conflict, not a duplicate, and the existing file is
    left exactly as it is. See resolve_destination().

    Fails closed: if the source or an occupied destination cannot be read to
    compare content, or if the chosen destination turns out to exist, the
    incoming file is left where it is and nothing is overwritten.

    Returns:
        int: 1 if file was processed successfully, 0 otherwise
    """
    # ---- Find identical content already in the target --------------------
    source_hash = None
    content_duplicates = []
    if hash_cache:
        source_hash = calculate_file_hash(source_path)
        if not source_hash:
            logger.error(f"Cannot read {source_path} to compare content; left in place")
            return 0
        # Copy the list (demotions mutate the cache) and drop stale entries.
        content_duplicates = [
            p
            for p in hash_cache.find_duplicates(source_path, source_hash)
            if p.exists()
        ]

    # ---- Find the same picture stored with different bytes ---------------
    picture = None
    pixel_duplicates = []
    if image_index and not content_duplicates:
        picture = image_index.examine(source_path)
        if picture:
            pixel_duplicates = image_index.same_pixels(picture)

    # ---- Was it removed on purpose? --------------------------------------
    kept_instead = None
    accepted = False
    if removed and not content_duplicates and not pixel_duplicates:
        pixel_sha = picture.pixel_sha if picture and picture.status == "ok" else ""

        def in_target(file_hash, pixels):
            files = [
                p for p in hash_cache.hash_to_files.get(file_hash, ()) if p.exists()
            ]
            if not files and pixels and image_index:
                files = image_index.confirmed(pixels)
            return files

        listed, kept = removed.find_kept(source_hash, pixel_sha, in_target)
        if listed and not kept:
            logger.info(
                f"  REMOVED EARLIER: {filename} was removed on purpose, but the photo "
                "kept in its place is not in the target; filed normally"
            )
        elif listed and accept_removed:
            accepted = True
            logger.info(
                f"  REMOVED EARLIER: {filename} was removed on purpose in favour of "
                f"{kept}; filed because of --accept-removed"
            )
        elif listed:
            kept_instead = kept
            logger.info(
                f"  REFUSED: {filename} was removed on purpose; kept copy is {kept}"
            )

    # ---- Is the natural destination occupied, and by what? ---------------
    # Never trust the name: hash the occupant unless the cache already says
    # it is identical. This also covers -N, where there is no cache at all.
    name_conflict = False
    dest_is_duplicate = False
    if dest_path.exists():
        if dest_path in content_duplicates:
            dest_is_duplicate = True
        else:
            if source_hash is None:
                source_hash = calculate_file_hash(source_path)
            dest_hash = calculate_file_hash(dest_path)
            if not source_hash or not dest_hash:
                logger.error(
                    f"Cannot compare {source_path} with existing {dest_path}; "
                    "left in place"
                )
                return 0
            if dest_hash == source_hash:
                content_duplicates.append(dest_path)
                dest_is_duplicate = True
            elif dest_path not in pixel_duplicates:
                name_conflict = True

    # Look-alikes never change where a file goes; they are noted and recorded.
    similar = []
    if picture and not content_duplicates and not pixel_duplicates and not kept_instead:
        similar = image_index.find_similar(source_path, picture)

    # ---- Log what was found ----------------------------------------------
    for dup_path in content_duplicates:
        logger.info(
            f"  DUPLICATE CONFLICT: {filename} matches existing file {dup_path} (reason: identical content)"
        )
    if dest_is_duplicate:
        logger.info(
            f"  DUPLICATE CONFLICT: {filename} -> {dest_path} (reason: filename AND content match)"
        )
    for dup_path in pixel_duplicates:
        logger.info(
            f"  DUPLICATE CONFLICT: {filename} matches existing file {dup_path} (reason: same pixels, different bytes)"
        )
    alike = image_index.look_alikes(similar) if similar else []
    for match in alike:
        logger.info(
            f"  SIMILAR: {filename} looks like {match.path} (difference {match.detail:.0f})"
        )
    if name_conflict and not kept_instead:
        logger.info(
            f"  NAME CONFLICT: {filename} -> {dest_path} (different content; not a duplicate)"
        )

    # ---- Decide ----------------------------------------------------------
    placement = resolve_destination(
        source_path=source_path,
        dest_path=dest_path,
        duplicate_handling=duplicate_handling,
        hash_cache=hash_cache,
        redirect_path=redirect_path,
        conflict_path=conflict_path,
        duplicate_keyword=duplicate_keyword,
        logger=logger,
        creation_date=creation_date,
        source_hash=source_hash,
        content_duplicates=content_duplicates,
        name_conflict=name_conflict,
        fast_exif=fast_exif,
        comment=comment,
        space=space,
        pixel_duplicates=pixel_duplicates,
        kept_instead=kept_instead,
    )
    if placement.dest is None:
        return 0

    final_dest_path = placement.dest
    files_to_demote = placement.demote
    duplicate_action = placement.note
    if alike and not duplicate_action:
        more = f" and {len(alike) - 1} more" if len(alike) > 1 else ""
        duplicate_action = f" [SIMILAR to {alike[0].path.name}{more}]"
    if accepted:
        duplicate_action += " [ACCEPTED - was removed on purpose]"
    redirect_path = placement.redirect_path

    # ---- Act -------------------------------------------------------------
    try:
        # First, demote existing identical files if the incoming one is master
        if files_to_demote and not dryrun:
            for demoted_file in files_to_demote:
                # Determine where to move the demoted file
                if duplicate_handling in ("redirect", "interactive"):
                    # Move to redirect directory
                    if not redirect_path:
                        redirect_path = setup_redirect_directory(
                            demoted_file.parent.parent, "Duplicates", logger
                        )

                    demoted_dest = redirect_path / demoted_file.name
                    if demoted_dest.exists():
                        demoted_dest = generate_unique_duplicate_filename(
                            redirect_path, demoted_file.name, duplicate_keyword
                        )
                else:
                    # Rename in place
                    demoted_dest = generate_duplicate_filename(
                        demoted_file, duplicate_keyword
                    )
                    if demoted_dest.exists():
                        demoted_dest = generate_unique_filename(demoted_dest)

                try:
                    # Move the demoted file
                    demoted_dest.parent.mkdir(parents=True, exist_ok=True)
                    transfer_file(demoted_file, demoted_dest, "move", None, logger)
                    logger.info(f"    DEMOTED: {demoted_file.name} -> {demoted_dest}")

                    # Update hash cache - remove old location; keep the new
                    # one only if it is still inside the target tree.
                    if hash_cache:
                        hash_cache.invalidate_file(demoted_file)
                        if _is_within(demoted_dest, hash_cache.target_dir):
                            demoted_hash = calculate_file_hash(demoted_dest)
                            if demoted_hash:
                                hash_cache.add_file(demoted_dest, demoted_hash)

                except Exception as e:
                    logger.error(
                        f"Failed to demote {demoted_file} to {demoted_dest}: {e}"
                    )
                    # Continue with other demotions even if one fails

        # Log demotion actions even in dry run mode
        if files_to_demote and dryrun:
            for demoted_file in files_to_demote:
                logger.info(f"    WOULD DEMOTE: {demoted_file.name} [DRY RUN]")

        if not dryrun:
            # Last line of defence: nothing in this function may overwrite an
            # existing file. Reached only if a demotion above failed or the
            # destination appeared since it was chosen.
            if final_dest_path.exists():
                logger.error(
                    f"Refusing to overwrite existing file {final_dest_path}; "
                    f"{source_path} left in place"
                )
                return 0

            # Ensure destination directory exists
            final_dest_path.parent.mkdir(parents=True, exist_ok=True)

            transfer_file(source_path, final_dest_path, action, source_hash, logger)

            # Record the new file in the hash cache - but only if it landed in
            # the target tree. A file sent to a redirect or conflicts folder
            # outside the target is not part of the collection, and counting
            # it would make a later identical file look like a duplicate of
            # something the collection does not hold.
            if (
                hash_cache
                and source_hash
                and _is_within(final_dest_path, hash_cache.target_dir)
            ):
                hash_cache.add_file(final_dest_path, source_hash)
                if image_index and picture:
                    image_index.add(source_hash, picture, similar)

        # Format timestamp in MariaDB format (YYYY-MM-DD HH:MM:SS)
        timestamp = creation_date.strftime("%Y-%m-%d %H:%M:%S")

        # Log the operation with full source path for traceability
        logger.info(
            f"  {source_path}  {comment:>{space}}  {timestamp} {flag_action:>3} {final_dest_path.parent}{duplicate_action}"
            + (" [DRY RUN]" if dryrun else "")
        )

        return 1

    except Exception as e:
        logger.error(f"Failed to {flag_action} {source_path} to {final_dest_path}: {e}")
        return 0


def prompt_user_for_duplicate_action(
    source_path: Path,
    dest_path: Path,
    has_content_duplicate: bool,
    content_duplicates: list,
    logger,
):
    """
    Prompt user interactively for how to handle a duplicate file.

    Returns:
        str: User's choice - 'skip', 'overwrite', 'rename', or 'redirect'
    """
    print(f"\nDuplicate detected for: {source_path.name}")
    print(f"Target location: {dest_path}")

    if has_content_duplicate:
        print("Content duplicates found at:")
        for dup_path in content_duplicates:
            print(f"  - {dup_path}")

    if dest_path.exists():
        print(f"Filename conflict at: {dest_path}")

    while True:
        print("\nChoose action:")
        print("  s) Skip this file")
        print("  o) Overwrite existing file(s)")
        print("  r) Rename with suffix")
        print("  R) Redirect to duplicates directory")
        raw = input("Your choice [s/o/r/R]: ").strip()

        # "R" and "r" are different answers, so test the capital before
        # lower-casing. (Before v2.4.0 "R" was lower-cased and meant rename.)
        if raw == "R" or raw.lower() == "redirect":
            return "redirect"
        choice = raw.lower()
        if choice in ["s", "skip"]:
            return "skip"
        elif choice in ["o", "overwrite"]:
            return "overwrite"
        elif choice in ["r", "rename"]:
            return "rename"
        else:
            print("Invalid choice. Please enter s, o, r, or R.")


def prompt_user_for_name_conflict(source_path: Path, dest_path: Path):
    """
    Prompt for a file whose name is taken by a DIFFERENT file in the target.

    There is deliberately no overwrite choice: the two files are different
    photos and the existing one is never replaced.

    Returns:
        str: 'skip', 'keep' (store beside the existing file under a new name),
             or 'conflicts' (send to the conflicts folder)
    """
    print(f"\nName conflict for: {source_path.name}")
    print(f"A different file already exists at: {dest_path}")
    print("The two files have different content; this is not a duplicate.")

    while True:
        print("\nChoose action:")
        print("  s) Skip this file (leave it in the source)")
        print("  k) Keep both (store the incoming file under a new name)")
        print("  c) Send the incoming file to the conflicts folder")
        choice = input("Your choice [s/k/c]: ").strip().lower()

        if choice in ["s", "skip"]:
            return "skip"
        elif choice in ["k", "keep"]:
            return "keep"
        elif choice in ["c", "conflicts"]:
            return "conflicts"
        else:
            print("Invalid choice. Please enter s, k, or c.")


def recursive_walk(
    source_dir: Path,
    destination_dir: Path,
    ext_list,
    action,
    exif_only,
    logger,
    dryrun=False,
    duplicate_handling="skip",
    no_comprehensive_check=False,
    redirect_dir="Duplicates",
    duplicate_keyword="duplicate",
    hash_cache=None,
    fast_exif=False,
    conflict_dir=_DEFAULT_CONFLICT_DIR,
    image_index=None,
    removed=None,
    accept_removed=False,
):
    """
    Recursively walk through directories and process matching files.

    Args:
        source_dir (Path): Source directory to scan
        destination_dir (Path): Destination directory for processed files
        ext_list (list or None): List of file extensions to process, or None to process all file types
        action (str): Action to perform ("move" or "copy")
        exif_only (str): How to handle files without EXIF data
        logger (logging.Logger): Logger for recording operations
        dryrun (bool): Whether to simulate operations without making changes

    This function traverses all directories under source_dir, identifying files
    with matching extensions and processing them according to the specified action.
    It keeps track of statistics and reports progress.
    """
    # Initialize redirect path if using redirect duplicate handling
    redirect_path = None
    if duplicate_handling == "redirect":
        redirect_path = setup_redirect_directory(destination_dir, redirect_dir, logger)
    elif duplicate_handling == "interactive":
        # Interactive mode can redirect too. Honour -R (it used to be ignored
        # here, always falling back to <target>/Duplicates) but do not create
        # the directory unless the user actually picks redirect.
        redirect_path = Path(redirect_dir)
        if not redirect_path.is_absolute():
            redirect_path = destination_dir / redirect_path

    # Folder for files whose name is taken by a DIFFERENT file in the target.
    # Resolved like the redirect directory (relative = under the target) but
    # only created when a conflict is actually filed there.
    conflict_path = Path(conflict_dir)
    if not conflict_path.is_absolute():
        conflict_path = destination_dir / conflict_path

    # Initialize counters for statistics
    total_files = 0
    processed_files = 0
    walk_start = time.monotonic()
    dry_label = "[DRY RUN] " if dryrun else ""
    print(f"{dry_label}Processing files ({action})...", flush=True)

    # Walk through all directories and files recursively
    for folderName, _, filenames in os.walk(source_dir):
        logger.info(f"Source Folder: {folderName}")

        # Process each file in the current folder
        for filename in filenames:
            file_extension = Path(filename).suffix.lower()

            # Check if file should be processed (either matching extension or all files mode)
            if ext_list is None or file_extension in ext_list:
                total_files += 1
                elapsed = time.monotonic() - walk_start
                print(
                    f"\r\033[K  [{elapsed:.1f}s] {total_files} scanned, {processed_files} processed: {filename[:40]}",
                    end="",
                    flush=True,
                )

                # Process the file and update count if successful
                processed_files += moveFile(
                    Path(folderName),
                    filename,
                    destination_dir,
                    action,
                    exif_only,
                    logger,
                    dryrun,
                    duplicate_handling,
                    hash_cache,
                    redirect_path,
                    duplicate_keyword,
                    fast_exif=fast_exif,
                    conflict_path=conflict_path,
                    image_index=image_index,
                    removed=removed,
                    accept_removed=accept_removed,
                )

                # Report progress periodically to log
                if total_files % 100 == 0:
                    logger.info(f"Processed {processed_files} files so far...")

    # Log final statistics
    elapsed = time.monotonic() - walk_start
    print(
        f"\r\033[K  Done: {total_files} files scanned, {processed_files} processed in {elapsed:.1f}s"
    )
    logger.info(f"Total files matched: {total_files}, processed: {processed_files}")


def moveFile(
    folder: Path,
    filename: str,
    destination_dir: Path,
    action: str,
    exif_only: str,
    logger,
    dryrun=False,
    duplicate_handling="skip",
    hash_cache=None,
    redirect_path=None,
    duplicate_keyword="duplicate",
    fast_exif=False,
    conflict_path=None,
    image_index=None,
    removed=None,
    accept_removed=False,
):
    """
    Move or copy a file to the destination directory, organizing by date.

    Args:
        folder (Path): Directory containing the file
        filename (str): Name of the file to process
        destination_dir (Path): Base destination directory
        action (str): "move" or "copy"
        exif_only (str): How to handle files without EXIF data
        logger (logging.Logger): Logger for recording operations
        dryrun (bool): Whether to simulate operations without making changes

    Returns:
        int: 1 if file was processed, 0 otherwise

    This function extracts the creation date from the file (either from EXIF
    or file system), creates a destination folder based on the date, and
    then copies or moves the file to that destination.
    """
    # Construct full path to the file
    fullpath = folder / filename

    # Try to get creation date from EXIF metadata
    _get_date = get_created_date_fast if fast_exif else get_created_date
    try:
        cd = _get_date(fullpath, logger)
    except Exception as e:
        logger.error(f"Error extracting date from {fullpath}: {e}")
        return 0

    # Default comment indicates EXIF metadata is present
    comment = " " * 9

    # If no EXIF data found, potentially fall back to file system date
    if not cd:
        # If no EXIF, fallback to file system modification time
        try:
            cd = datetime.datetime.fromtimestamp(fullpath.stat().st_mtime)
            comment = " no EXIF "  # Mark files without EXIF data
        except Exception as e:
            logger.error(f"Failed to get file system date for {fullpath}: {e}")
            return 0

    # Format the date for destination folder naming
    try:
        created_date = cd.strftime("%Y_%m_%d")
    except Exception as e:
        logger.error(f"Failed to format date for {fullpath}: {e}")
        return 0

    # Calculate space for log formatting
    space = 40 - len(filename)
    if space <= 0:
        space = 4

    # Define destination folder based on date
    destf = destination_dir / created_date

    # Handle files based on EXIF status and user preferences
    # exifOnly logic: skip, only process, or fallback for files without EXIF
    if not comment.isspace() and exif_only == "yes":
        # Skip files without EXIF if exifOnly is "yes"
        logger.info(f"  {fullpath}  {comment:>{space}}    skipped")
        return 0
    else:
        # Determine action label for logging
        flagM = "moved" if action == "move" else "copied"

        # Process file based on exifOnly setting
        if (
            exif_only == "no"  # Process all files
            or (exif_only == "yes" and comment.isspace())  # Only files with EXIF
            or (exif_only == "fs" and not comment.isspace())  # Only files without EXIF
        ):
            # Create destination directory if it doesn't exist
            try:
                if not destf.exists():
                    if not dryrun:
                        destf.mkdir(parents=True, exist_ok=True)
                    logger.info(f"created new destination subdir: {destf}")
            except Exception as e:
                logger.error(f"Failed to create destination subdir {destf}: {e}")
                return 0

            # Define full destination file path
            dest_file_path = destf / filename

            # Comprehensive duplicate detection and handling
            return handle_file_operation(
                fullpath,
                dest_file_path,
                action,
                duplicate_handling,
                hash_cache,
                redirect_path,
                duplicate_keyword,
                dryrun,
                logger,
                cd,
                comment,
                space,
                filename,
                flagM,
                fast_exif=fast_exif,
                conflict_path=conflict_path,
                image_index=image_index,
                removed=removed,
                accept_removed=accept_removed,
            )
        elif exif_only == "fs" and comment.isspace():
            # Skip files with EXIF when exifOnly is "fs" (only process files without EXIF)
            logger.info(f"  {fullpath}  {comment:>{space}}    skipped")
            return 0
    return 0


def print_examples():
    """
    Print usage examples to the user.

    This function extracts and displays the examples section from the module's docstring.
    It's used when the --examples flag is provided.
    """
    # Extract the examples section from the module docstring
    doc_lines = __doc__.split("\n")
    examples_start = doc_lines.index("USAGE EXAMPLES:")
    examples_end = next(
        (
            i
            for i, line in enumerate(doc_lines[examples_start:], examples_start)
            if line.startswith("See --help")
        ),
        len(doc_lines),
    )

    examples = "\n".join(doc_lines[examples_start : examples_end + 1])
    print(examples)


class VersionedArgumentParser(argparse.ArgumentParser):
    """Custom ArgumentParser that displays version on error when no arguments provided."""

    def error(self, message):
        """Override error method to show version before error message."""
        # Check if this is a "required arguments" error with no args provided
        if "required" in message and len(sys.argv) == 1:
            sys.stderr.write(f"orgphoto {myversion}\n\n")
            sys.stderr.write(f"error: {message}\n")
            sys.stderr.write("Try 'op.py --help' for more information.\n")
        else:
            sys.stderr.write(f"{self.prog}: error: {message}\n")
            sys.stderr.write(f"Try '{self.prog} --help' for more information.\n")
        sys.exit(2)


def parse_arguments(args=None):
    """
    Parse command line arguments using argparse.

    Args:
        args (list, optional): Command line arguments. Defaults to None.

    Returns:
        argparse.Namespace: Parsed arguments

    This function handles command line argument parsing, including special
    handling for the --examples flag which can be used without required positional arguments.
    """
    # First check if --examples is in the args
    if args is None:
        args = sys.argv[1:]

    # Special handling for --examples flag to bypass required arguments
    if "--examples" in args:
        print_examples()
        sys.exit(0)

    # Regular argument parsing with custom parser that shows version on error
    parser = VersionedArgumentParser(
        prog="op.py",
        description="Organize files by date with comprehensive duplicate detection. Scans source directory recursively, extracts creation dates from EXIF metadata or filesystem, and organizes files into date-based subdirectories (YYYY_MM_DD). Supports all file types recognized by hachoir library with advanced duplicate handling strategies.",
        epilog="""
WAYS TO RUN:
  op.py -m|-c [options] SOURCE_DIR DEST_DIR     file photos
  op.py -O [options] TARGET                     refresh the cache and exit
  op.py --similar-report FILE.csv TARGET        list same and similar photos
  op.py --audit-redirect DIR [options] TARGET   check a duplicates folder

GOOD TO KNOW:
  - Nothing is ever overwritten, and only -m removes files from the source.
  - If neither -m nor -c is given, the script offers a dry run.
  - All file types are processed unless -j is given, but files without an EXIF
    date are skipped unless -x no is given.
  - Everything is logged to events.log in the destination directory.

NOTES IN THE LOG:
  [REDIRECTED - ...]      a duplicate was set aside in the redirect directory
  [NAME CONFLICT -> ...]  name taken by a different file; set aside
  [SIMILAR to ...]        filed normally; looks like another photo
  [REFUSED - ...]         removed on purpose earlier; set aside
  [ACCEPTED - ...]        removed on purpose earlier; filed, --accept-removed
  AUDIT ...               result of --audit-redirect for one file

EXIT CODES:
  0  finished. Files that could not be filed stay in the source; the log has
     an ERROR line for each
  1  stopped: a directory, list or report file could not be used
  2  wrong options

Use --examples for worked examples.
Documentation: https://github.com/johnzastrow/orgphoto""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # Groups only change how --help is laid out
    filing = parser.add_argument_group("filing")
    dupes = parser.add_argument_group("duplicates and name conflicts")
    images = parser.add_argument_group("same or similar pictures")
    removed = parser.add_argument_group("photos removed on purpose")
    audit = parser.add_argument_group("checking a duplicates folder")
    cache = parser.add_argument_group("hash cache and speed")

    # Required positional arguments
    parser.add_argument(
        "source_dir",
        nargs="?",
        default=None,
        help="Source directory containing files to organize, including all its subdirectories. Example: '/Users/photos/unsorted' or 'C:\\Photos\\Import'. Omit with --cache-only, --similar-report and --audit-redirect.",
        metavar="SOURCE_DIR",
    )

    parser.add_argument(
        "destination_dir",
        nargs="?",
        default=None,
        help="Destination directory where files are placed in date-based subdirectories (YYYY_MM_DD). Created if it does not exist. Example: '/Users/photos/organized' or 'C:\\Photos\\Archive'. With --cache-only, --similar-report and --audit-redirect this is the only directory given: the existing collection.",
        metavar="DEST_DIR",
    )

    # Create a mutually exclusive group for move/copy options
    group = filing.add_mutually_exclusive_group()
    group.add_argument(
        "-m",
        "--move",
        action="store_true",
        help="Move files from source to destination. On the same drive this is a rename. To another drive the file is copied, the copy is read back and compared with the source (SHA-256), and only then is the source deleted. Cannot be used with --copy.",
    )

    group.add_argument(
        "-c",
        "--copy",
        action="store_true",
        help="Copy files from source to destination and keep the originals. Every copy is read back and compared with the source (SHA-256). Cannot be used with --move.",
    )

    # Other optional arguments
    filing.add_argument(
        "-j",
        "--extensions",
        default=None,
        help="File extensions to process, comma-separated without dots. Examples: 'jpg,png,heic' for photos, 'mp4,mov,avi' for videos, 'jpg,png,mp4,mov' for mixed media. Supports all 33+ formats recognized by hachoir library including images (jpg, png, gif, heic, tiff), videos (mp4, mov, avi, flv), audio (mp3, wav, flac), and documents (pdf). If this option is omitted, ALL files in the source directory tree are processed regardless of extension [default: all types]",
        metavar="EXT",
        dest="extense",
    )

    filing.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose logging with detailed information about each file operation, duplicate detection results, hash calculations, and comprehensive processing statistics. Useful for troubleshooting and understanding exactly what the script is doing. Output is saved to events.log in destination directory.",
    )

    filing.add_argument(
        "-x",
        "--exifOnly",
        choices=["yes", "no", "fs"],
        default="yes",
        help="Control how files without EXIF metadata are handled: 'yes' (default) = skip files with no EXIF date, only process files with embedded metadata timestamps; 'no' = process ALL files, using EXIF date when available or filesystem modification date as fallback; 'fs' = only process files WITHOUT EXIF data using filesystem dates. Use 'no' for comprehensive processing including documents/videos, 'yes' for photos with reliable timestamps, 'fs' for files that may have been modified but lack metadata.",
    )

    filing.add_argument(
        "-d",
        "--dryrun",
        action="store_true",
        help="Dry run: go through all steps and log what would happen, marked '[DRY RUN]', without moving or copying any photo. The hash cache, events.log and missing directories are still created. Use it to preview a run with new settings.",
    )

    dupes.add_argument(
        "-D",
        "--duplicate-handling",
        default="skip",
        choices=_DUPLICATE_MODES,
        metavar="MODE",
        help="What to do with an incoming file that is a content duplicate (identical SHA-256 already in the target) or a name conflict (its name is taken by a DIFFERENT file). A name conflict is never treated as a duplicate and the existing file is never touched. 'skip' (default) = leave the incoming file in the source in both cases; 'content' = skip identical content, store a name conflict beside the existing file with a '_duplicate' suffix; 'rename' = always store the incoming file, with a '_duplicate' suffix; 'overwrite' = kept for compatibility, behaves like rename: nothing is ever overwritten; 'interactive' = prompt for each case; 'redirect' = move duplicates to the redirect directory (-R) and name conflicts to the conflicts directory (--conflict-dir).",
        dest="duplicate_handling",
    )

    cache.add_argument(
        "-N",
        "--no-comprehensive-check",
        action="store_true",
        help="Disable comprehensive SHA-256 content checking for significant performance improvement. By default, every incoming file is checked against ALL existing target files for true duplicate detection. With this flag only a file that occupies the destination name is compared (still by content, never by name alone), which is dramatically faster for large target directories (>50,000 files) but misses content duplicates stored under a different name or date. Use for speed when content accuracy is less critical.",
        dest="no_comprehensive_check",
    )

    dupes.add_argument(
        "-R",
        "--redirect-dir",
        default="Duplicates",
        help="Directory for duplicates with '-D redirect', and for photos refused by --removed-list. Relative (created under the destination) or absolute. Files are placed directly in it, without date folders; a taken name gets the -K keyword. A directory outside the destination is recommended, because files under the destination count as part of the collection. Examples: 'MyDuplicates', '/backup/duplicates' [default: Duplicates]",
        dest="redirect_dir",
    )

    dupes.add_argument(
        "--conflict-dir",
        default=_DEFAULT_CONFLICT_DIR,
        help="Directory for NAME CONFLICTS in '-D redirect' mode: an incoming file whose name and date folder are already taken by a DIFFERENT file (different content). Such a file is not a duplicate, so it is never sent to the redirect directory and the existing file is never touched; it is filed here under its YYYY_MM_DD folder for you to place by hand. Can be relative (created under destination) or an absolute path. Created only when first needed [default: NameConflicts]",
        dest="conflict_dir",
        metavar="DIR",
    )

    dupes.add_argument(
        "-K",
        "--duplicate-keyword",
        default="duplicate",
        help="Custom keyword inserted into filenames for duplicate handling. Used with '-D rename', '-D redirect', and '-D content' modes. Examples: 'copy' creates 'photo_copy.jpg', 'version' creates 'photo_version.jpg', 'alt' creates 'photo_alt.jpg'. Multiple duplicates get incremental numbers: 'photo_copy_001.jpg', 'photo_copy_002.jpg'. Keep short to avoid long filenames [default: duplicate]",
        dest="duplicate_keyword",
    )

    cache.add_argument(
        "-C",
        "--cache-dir",
        default=None,
        help="Directory to store the cache database (.orgphoto_cache.db): file hashes, image fingerprints and similar pairs. Defaults to the target directory. Use this to place the cache on a faster drive (e.g. SSD) when photos are on a slower drive (HDD). Give the same directory in every run, also with --similar-report and --audit-redirect. Example: -C /fast_ssd/cache",
        dest="cache_dir",
        metavar="DIR",
    )

    filing.add_argument(
        "--no-fast-exif",
        action="store_true",
        help="Disable fast EXIF extraction via exifread and use hachoir for all files. "
        "By default, exifread is used for image files (JPEG, TIFF, HEIC, RAW) because it "
        "reads only the file header instead of parsing the entire file (5-50x faster), "
        "with automatic fallback to hachoir for video/audio or on failure. "
        "Use this flag to force hachoir-only extraction if exifread produces unexpected results.",
        dest="no_fast_exif",
    )

    cache.add_argument(
        "-B",
        "--benchmark",
        action="store_true",
        help="Print hash cache build timing to the console. Shows how long the cache build took, how many files were reused from the persistent cache vs. freshly hashed, and the speedup compared to a full rehash. Useful for verifying the benefit of the persistent SQLite cache.",
        dest="benchmark",
    )

    cache.add_argument(
        "-O",
        "--cache-only",
        action="store_true",
        help="Build or refresh the hash cache (.orgphoto_cache.db) for a target directory and exit, without copying or moving any files. Intended to be scheduled (cron / Task Scheduler) so that later copy/move jobs find the cache already warm. With --image-match it also builds the image index. Pass the target directory as the single positional argument. Honors -C, -B, -v, --image-match, --workers and --import-fingerprints. Incompatible with -m/-c/-d/-N.",
        dest="cache_only",
    )

    images.add_argument(
        "--image-match",
        default="off",
        choices=("off", "pixels", "similar"),
        help="Compare what is in the image, not only the file bytes. 'off' (default) = bytes only; 'pixels' = an incoming image whose decoded picture is identical to one in the target (for example the untagged original of a photo that was tagged later) is handled as a duplicate by the -D mode, and the copy in the target always stays; 'similar' = also record look-alikes (resized, re-compressed, converted, burst shots) as pairs and groups in the cache database. Look-alikes are always filed normally. The first run reads every image in the target, which can take hours; -O can do this ahead of time. Also used by --removed-list and --audit-redirect. Cannot be used with -N. RAW and video files are compared by bytes only.",
        dest="image_match",
    )

    images.add_argument(
        "--workers",
        type=_worker_count,
        default=4,
        metavar="N",
        help="Number of threads that decode images for --image-match, 1-64 [default: 4]",
    )

    images.add_argument(
        "--import-fingerprints",
        default=None,
        metavar="FILE",
        help="With -O: load image fingerprints computed on another machine from a copy of the same files, so they need not be computed here. Only rows whose file SHA-256 exists in the target are used.",
        dest="import_fingerprints",
    )

    images.add_argument(
        "--similar-report",
        default=None,
        metavar="FILE.csv",
        help="Write all groups of same and similar photos recorded in the cache database to a CSV file and exit. Pass the target directory as the single positional argument. Photos are not read or changed. Needs an earlier run with --image-match similar; add -C if that run used it.",
        dest="similar_report",
    )

    removed.add_argument(
        "--removed-list",
        default=None,
        metavar="FILE",
        help="Refuse photos that were removed from the target on purpose and arrive again, for example from a phone. FILE is the list written by a clean-up tool (an SQLite file; format in docs/removed-photos.md). A listed photo goes to the redirect directory with '-D redirect' and stays in the source in every other mode. It is refused only while the photo kept in its place is in the target; otherwise it is filed normally. If the list is missing or damaged, the run stops before anything is filed. Add --image-match to also recognise the photo after its metadata changed. Cannot be used with -N.",
        dest="removed_list",
    )

    removed.add_argument(
        "--accept-removed",
        action="store_true",
        help="With --removed-list: file listed photos anyway, for this run only. Each one is marked '[ACCEPTED - was removed on purpose]' in the log.",
        dest="accept_removed",
    )

    audit.add_argument(
        "--audit-redirect",
        default=None,
        metavar="DIR",
        help="Check which files in DIR, for example the redirect directory, are really in the target, and exit. A relative DIR is taken from the current directory, not from the target. Pass the target directory as the single positional argument. Results: 'identical' = the same file is in the target; 'same picture' = the same picture with other metadata, so check tags before deleting; 'looks alike' = NOT in the target, but something similar is; 'unique' = NOT in the target; 'unreadable' = could not be checked. 'same picture' needs --image-match pixels or similar, and 'looks alike' needs similar. No photo is moved or changed. Cannot be used with -m, -c, -O, -N or --similar-report.",
        dest="audit_redirect",
    )

    audit.add_argument(
        "--audit-report",
        default=None,
        metavar="FILE.csv",
        help="With --audit-redirect: also write the result, size and matching file for every file checked to a CSV file. An existing file of that name is replaced.",
        dest="audit_report",
    )

    parser.add_argument(
        "--examples",
        action="store_true",
        help="Show worked examples for every feature and exit.",
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Show program version and exit",
    )

    # Parse the arguments
    parsed_args = parser.parse_args(args)
    if parsed_args.image_match != "off" and parsed_args.no_comprehensive_check:
        parser.error("--image-match needs the hash cache and cannot be used with -N")
    if parsed_args.import_fingerprints and not parsed_args.cache_only:
        parser.error("--import-fingerprints can only be used with -O/--cache-only")
    if parsed_args.similar_report and (parsed_args.move or parsed_args.copy):
        parser.error("--similar-report cannot be combined with -m or -c")
    if parsed_args.similar_report and not parsed_args.similar_report.lower().endswith(
        ".csv"
    ):
        # Guards against naming a photo or the cache database by mistake
        parser.error("--similar-report needs a file name ending in .csv")
    if parsed_args.removed_list and parsed_args.no_comprehensive_check:
        parser.error("--removed-list needs the hash cache and cannot be used with -N")
    if parsed_args.accept_removed and not parsed_args.removed_list:
        parser.error("--accept-removed needs --removed-list")
    if parsed_args.audit_redirect and (
        parsed_args.move
        or parsed_args.copy
        or parsed_args.cache_only
        or parsed_args.similar_report
        or parsed_args.no_comprehensive_check
    ):
        parser.error(
            "--audit-redirect cannot be combined with -m, -c, -O, -N or --similar-report"
        )
    if parsed_args.audit_report and not parsed_args.audit_redirect:
        parser.error("--audit-report needs --audit-redirect")
    if parsed_args.audit_report and not parsed_args.audit_report.lower().endswith(
        ".csv"
    ):
        parser.error("--audit-report needs a file name ending in .csv")
    return parsed_args


def _worker_count(text: str) -> int:
    """argparse type for --workers."""
    value = int(text)
    if not 1 <= value <= 64:
        raise argparse.ArgumentTypeError("must be between 1 and 64")
    return value


def _open_image_index(parsed_args, hash_cache, logger):
    """Build the image index for --image-match, or return None when it is off."""
    if parsed_args.image_match == "off":
        return None
    # Imported here so that runs without image matching start as fast as before
    import image_match

    index = image_match.ImageIndex(
        hash_cache, logger, mode=parsed_args.image_match, workers=parsed_args.workers
    )
    index.refresh()
    return index


def _run_similar_report(parsed_args):
    """Write the --similar-report CSV from the cache database, then exit."""
    import image_match

    target_str = parsed_args.destination_dir or parsed_args.source_dir
    if not target_str:
        print("error: --similar-report requires a target directory", file=sys.stderr)
        sys.exit(2)
    target_dir = Path(target_str).expanduser().resolve()
    cache_dir = Path(parsed_args.cache_dir or target_dir).expanduser().resolve()
    out_path = Path(parsed_args.similar_report).expanduser()
    try:
        result = image_match.write_report(
            cache_dir / TargetHashCache._DB_FILENAME, target_dir, out_path
        )
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"{result['groups']} groups, {result['files']} files written to {out_path}")


def _audit_file(path: Path, audit_dir: Path, hash_cache, image_index, logger):
    """
    Compare one set-aside file with the target.

    Returns (result, match): "identical", "same picture", "looks alike",
    "unique" or "unreadable", and the matching file if there is one. Only the
    first two mean that the target holds this photo.
    """

    def elsewhere(files):
        # The audited folder may be inside the target and match itself
        return [p for p in files if p.exists() and not _is_within(p, audit_dir)]

    file_hash = calculate_file_hash(path)
    if not file_hash:
        return "unreadable", None
    # The index may be a moment old, so read the matching file as well
    for match in elsewhere(hash_cache.hash_to_files.get(file_hash, ())):
        if calculate_file_hash(match) == file_hash:
            return "identical", match
    picture = image_index.examine(path) if image_index else None
    if picture:
        same = elsewhere(image_index.same_pixels(picture))
        if same:
            return "same picture", same[0]
        similar = image_index.look_alikes(image_index.find_similar(path, picture))
        similar = [s.path for s in similar if not _is_within(s.path, audit_dir)]
        if similar:
            return "looks alike", similar[0]
    return "unique", None


def _run_audit(parsed_args):
    """--audit-redirect: report which set-aside files the target really holds."""
    target_str = parsed_args.destination_dir or parsed_args.source_dir
    if not target_str:
        print("error: --audit-redirect requires a target directory", file=sys.stderr)
        sys.exit(2)
    target_dir = Path(target_str).expanduser().resolve()
    audit_dir = Path(parsed_args.audit_redirect).expanduser().resolve()
    for folder in (target_dir, audit_dir):
        if not folder.is_dir():
            print(f"error: directory does not exist: {folder}", file=sys.stderr)
            sys.exit(1)
    if _is_within(target_dir, audit_dir):
        print("error: the audited folder contains the target", file=sys.stderr)
        sys.exit(2)

    logger = set_up_logging(target_dir, parsed_args.verbose)
    logger.info("=" * 80)
    logger.info(f"orgphoto - Audit of {audit_dir} against {target_dir}")
    logger.info(f"Version: {__version__}")
    cache_dir = None
    if parsed_args.cache_dir is not None:
        cache_dir = Path(parsed_args.cache_dir).expanduser().resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
    hash_cache = TargetHashCache(target_dir, logger, cache_dir=cache_dir)
    image_index = _open_image_index(parsed_args, hash_cache, logger)

    files = sorted(p for p in audit_dir.rglob("*") if p.is_file())
    rows = []
    for n, path in enumerate(files, 1):
        rows.append(
            (path, *_audit_file(path, audit_dir, hash_cache, image_index, logger))
        )
        print(f"\r\033[K  {n} of {len(files)} checked", end="", flush=True)
    if image_index:
        image_index.close()
    hash_cache.close()

    meaning = {
        "identical": "the target holds the same file",
        "same picture": "the target holds the same picture, other metadata",
        "looks alike": "NOT in the target; something similar is",
        "unique": "NOT in the target",
        "unreadable": "could not be read",
    }
    print(f"\n\n{len(files)} files in {audit_dir}")
    for result, text in meaning.items():
        count = sum(r[1] == result for r in rows)
        print(f"  {count:6}  {result:13} {text}")
        logger.info(f"Audit: {count} {result}")
    for path, result, match in rows:
        logger.info(f"  AUDIT {result}: {path}" + (f" = {match}" if match else ""))
    if parsed_args.image_match == "off":
        print("  Without --image-match, a photo tagged later counts as unique.")
    failed = False
    if parsed_args.audit_report:
        out_path = Path(parsed_args.audit_report).expanduser()
        try:
            with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["result", "file", "bytes", "match_in_target"])
                for path, result, match in rows:
                    size = path.stat().st_size if path.exists() else ""
                    writer.writerow([result, path, size, match or ""])
            print(f"Full list: {out_path}")
        except OSError as e:
            print(f"error: cannot write {out_path}: {e}", file=sys.stderr)
            failed = True
    logger.info("=" * 80)
    logging.shutdown()
    if failed:
        sys.exit(1)


def _run_cache_only(parsed_args):
    """Build or refresh the persistent hash cache for a target dir, then exit.

    Accepts one positional argument (the target directory). If both positionals
    are supplied, DEST_DIR wins and SOURCE_DIR is ignored with a warning, so a
    cron entry can reuse the same argument layout as a copy job.
    """
    # Reject flags that don't make sense for cache-only mode.
    incompatible = []
    if parsed_args.move:
        incompatible.append("-m/--move")
    if parsed_args.copy:
        incompatible.append("-c/--copy")
    if parsed_args.dryrun:
        incompatible.append("-d/--dryrun")
    if parsed_args.no_comprehensive_check:
        incompatible.append("-N/--no-comprehensive-check")
    if incompatible:
        print(
            f"error: --cache-only is incompatible with: {', '.join(incompatible)}",
            file=sys.stderr,
        )
        sys.exit(2)

    # Pick the target. DEST_DIR wins when both are passed.
    if parsed_args.destination_dir:
        target_str = parsed_args.destination_dir
        if parsed_args.source_dir:
            print(
                f"warning: --cache-only ignores SOURCE_DIR ('{parsed_args.source_dir}')",
                file=sys.stderr,
            )
    elif parsed_args.source_dir:
        target_str = parsed_args.source_dir
    else:
        print(
            "error: --cache-only requires a target directory argument",
            file=sys.stderr,
        )
        sys.exit(2)

    target_dir = Path(target_str).expanduser().resolve()
    if not target_dir.exists() or not target_dir.is_dir():
        print(
            f"error: target directory does not exist: {target_dir}",
            file=sys.stderr,
        )
        sys.exit(1)

    logger = set_up_logging(target_dir, parsed_args.verbose)
    start_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logger.info("=" * 80)
    logger.info("orgphoto - Hash Cache Refresh")
    logger.info(f"Version: {__version__}")
    logger.info(f"Session Started: {start_time}")
    logger.info(f"Target: {target_dir}")
    logger.info("=" * 80)

    cache_dir = None
    if parsed_args.cache_dir is not None:
        cache_dir = Path(parsed_args.cache_dir).expanduser().resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)

    hash_cache = TargetHashCache(target_dir, logger, cache_dir=cache_dir)

    stats = hash_cache.get_build_stats()
    if stats:
        # In cache-only mode, benchmark stats are the whole point — always print.
        print("\n--- Hash Cache Refresh ---")
        print(f"Target              : {target_dir}")
        print(f"Cache DB            : {hash_cache.db_path}")
        print(f"Total files indexed : {stats['total_files']}")
        print(f"Reused from cache   : {stats['reused']}")
        print(f"Freshly hashed      : {stats['hashed']}")
        print(f"Stale entries purged: {stats['stale_removed']}")
        print(f"Elapsed time        : {stats['elapsed_seconds']:.3f}s")
        if stats["reused"] > 0 and stats["total_files"] > 0:
            pct = stats["reused"] / stats["total_files"] * 100
            print(f"Cache hit rate      : {pct:.1f}%")
        print("--------------------------\n")

    failed = False
    if parsed_args.import_fingerprints:
        import image_match

        seed = Path(parsed_args.import_fingerprints).expanduser()
        index = image_match.ImageIndex(hash_cache, logger)
        try:
            result = index.import_seed(seed)
            print(
                f"Imported {result['imported']} fingerprints and {result['pairs']} pairs "
                f"({result['skipped']} rows not applicable)"
            )
        except ValueError as e:
            logger.error(f"Cannot import {seed}: {e}")
            print(f"error: cannot import {seed}: {e}", file=sys.stderr)
            failed = True
        index.close()
    # After a failed import, do not start a build that takes hours unasked
    if not failed:
        index = _open_image_index(parsed_args, hash_cache, logger)
        if index:
            index.close()

    hash_cache.close()

    end_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logger.info("=" * 80)
    logger.info(f"Session Ended: {end_time}")
    logger.info("=" * 80)
    logger.info("")
    logging.shutdown()
    if failed:
        sys.exit(1)


def main(args=None):
    """
    Main entry point for the script.

    Args:
        args (list, optional): Command line arguments. Defaults to None.

    This function orchestrates the entire process: parsing arguments,
    setting up logging, validating directories, and initiating the file processing.
    It also handles user interaction when required actions aren't specified.
    """
    # Parse command line arguments
    parsed_args = parse_arguments(args)

    # Cache-only mode: build/refresh the hash cache and exit. Branches early
    # because this mode has different positional requirements (one target dir
    # instead of source + dest) and skips all copy/move logic.
    if parsed_args.similar_report:
        _run_similar_report(parsed_args)
        return
    if parsed_args.cache_only:
        _run_cache_only(parsed_args)
        return
    if parsed_args.audit_redirect:
        _run_audit(parsed_args)
        return

    # Normal mode requires both positionals.
    if parsed_args.source_dir is None or parsed_args.destination_dir is None:
        print(
            "error: SOURCE_DIR and DEST_DIR are required (only --cache-only, "
            "--similar-report and --audit-redirect take a single directory)",
            file=sys.stderr,
        )
        sys.exit(2)

    # Normalize and validate extensions
    if parsed_args.extense is None:
        # Process all file types - use None to indicate no extension filtering
        ext_list = None
    else:
        ext_list = normalize_extensions(parsed_args.extense)

    # Determine action: move, copy, or prompt user
    move_flag = parsed_args.move
    copy_flag = parsed_args.copy
    dryrun = parsed_args.dryrun
    action = None

    # Set action based on flags
    if move_flag:
        action = "move"
    elif copy_flag:
        action = "copy"
    else:
        # Neither move nor copy specified: prompt user
        print(f"orgphoto {myversion}")
        print("Warning: Neither --move nor --copy specified.")
        print(
            "Would you like to run in dryrun mode simulating moving files? [Y/n]: ",
            end="",
        )
        try:
            user_input = input().strip().lower()
        except EOFError:
            user_input = "y"
        if user_input in ("", "y", "yes"):
            dryrun = True
            action = "move"
            print("Running in dryrun mode simulating moving files.")
        else:
            print("No action selected. Exiting.")
            sys.exit(1)

    # Convert string paths to Path objects and resolve them
    source_dir = Path(parsed_args.source_dir).expanduser().resolve()
    destination_dir = Path(parsed_args.destination_dir).expanduser().resolve()

    # Read the list first: if it was asked for but cannot be used, nothing may be
    # filed, or removed photos would quietly come back.
    removed = None
    if parsed_args.removed_list:
        from removed_list import RemovedList

        list_path = Path(parsed_args.removed_list).expanduser()
        try:
            removed = RemovedList(list_path)
        except (ValueError, OSError) as e:
            print(f"error: cannot use {list_path}: {e}", file=sys.stderr)
            sys.exit(1)

    # Set up logging to a file in the destination directory
    logger = set_up_logging(destination_dir, parsed_args.verbose)

    # Log script start with comprehensive version information
    start_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logger.info("=" * 80)
    logger.info("orgphoto - Photo Organization Tool")
    logger.info(f"Version: {__version__} (Release Date: {__release_date__})")
    logger.info(f"Session Started: {start_time}")
    logger.info("=" * 80)
    logger.debug("Command-line options: %s", vars(parsed_args))

    if removed:
        logger.info(f"List of removed photos: {removed.count} entries")

    # Validate source and destination directories
    validate_args(source_dir, destination_dir, logger)

    # Log extension processing mode
    if ext_list is None:
        logger.info("Processing ALL file types supported by hachoir")
    else:
        logger.info(f"Processing files with extensions: {', '.join(ext_list)}")

    # Ensure destination directory exists
    try:
        if not destination_dir.exists():
            destination_dir.mkdir(parents=True, exist_ok=True)
            logger.info("created: %s", destination_dir)
    except Exception as e:
        logger.error(f"Failed to create destination directory {destination_dir}: {e}")
        sys.exit(1)

    # Resolve cache directory for persistent hash DB
    cache_dir = None
    if parsed_args.cache_dir is not None:
        cache_dir = Path(parsed_args.cache_dir).expanduser().resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)

    # Initialize hash cache for comprehensive duplicate detection (unless disabled)
    hash_cache = None
    if not parsed_args.no_comprehensive_check:
        hash_cache = TargetHashCache(destination_dir, logger, cache_dir=cache_dir)

        # Print benchmark info to console if requested
        if parsed_args.benchmark:
            stats = hash_cache.get_build_stats()
            if stats:
                print("\n--- Hash Cache Benchmark ---")
                print(f"Total files indexed : {stats['total_files']}")
                print(f"Reused from cache   : {stats['reused']}")
                print(f"Freshly hashed      : {stats['hashed']}")
                print(f"Stale entries purged: {stats['stale_removed']}")
                print(f"Elapsed time        : {stats['elapsed_seconds']:.3f}s")
                if stats["reused"] > 0 and stats["total_files"] > 0:
                    pct = stats["reused"] / stats["total_files"] * 100
                    print(f"Cache hit rate      : {pct:.1f}%")
                print("----------------------------\n")

    image_index = _open_image_index(parsed_args, hash_cache, logger)

    # Determine EXIF extraction mode (fast exifread by default, hachoir as fallback)
    fast_exif = not parsed_args.no_fast_exif
    if fast_exif and not _HAS_EXIFREAD:
        fast_exif = False

    recursive_walk(
        source_dir,
        destination_dir,
        ext_list,
        action,
        parsed_args.exifOnly,
        logger,
        dryrun,
        duplicate_handling=parsed_args.duplicate_handling,
        no_comprehensive_check=parsed_args.no_comprehensive_check,
        redirect_dir=parsed_args.redirect_dir,
        duplicate_keyword=parsed_args.duplicate_keyword,
        hash_cache=hash_cache,
        fast_exif=fast_exif,
        conflict_dir=parsed_args.conflict_dir,
        image_index=image_index,
        removed=removed,
        accept_removed=parsed_args.accept_removed,
    )
    if image_index:
        image_index.close()

    # Log script end
    end_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logger.info("=" * 80)
    logger.info(f"Session Ended: {end_time}")
    logger.info("=" * 80)
    logger.info("")  # Add blank line between sessions

    # Close hash cache database connection
    if hash_cache is not None:
        hash_cache.close()

    # Ensure all log messages are written
    logging.shutdown()


if __name__ == "__main__":
    main()
