# Changelog

All notable changes to **orgphoto** are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Releases since v2.0.0 are tagged in git (`v<MAJOR>.<MINOR>.<PATCH>`) and have
matching GitHub Releases with the prebuilt Windows `op.exe` attached as of v2.2.2.

---

## [Unreleased]

Open issues and PRs:
- https://github.com/johnzastrow/orgphoto/issues
- https://github.com/johnzastrow/orgphoto/pulls

---

## [2.6.0] — 2026-12-14

### Added
- **`--removed-list FILE`**: refuse photos that were removed from the collection
  on purpose, for example by a clean-up tool, when a phone or inbox sends them
  again. A listed photo goes to the redirect directory with `-D redirect` and
  stays in the source in every other mode. It is refused only while the photo
  kept in its place is in the target; otherwise it is filed normally. If the
  list cannot be read, the run stops before anything is filed.
- **`--accept-removed`**: file listed photos anyway, for one run.
- **`--audit-redirect DIR`**: read-only check of which files in a duplicates
  folder the target really holds. Before v2.4.0 unique photos could be sent
  there. `--audit-report FILE.csv` lists the result for every file.
- New module `removed_list.py`. See `docs/removed-photos.md`.

### Changed
- **The source is deleted only after its copy was verified.** Files copied, or
  moved between drives, are read back and compared by SHA-256 first. This adds
  one read of each new file.
- An interrupted copy no longer leaves a partial file under the photo's name.
- `--help` is grouped by topic and covers every option, the ways to run the
  program, the notes in the log and the exit codes. `--examples` has examples
  for every feature, including image matching, removed photos and the audit.
- Corrected help and docs: the redirect directory has no date folders,
  `overwrite` overwrites nothing, and a dry run still writes the cache and log.
- If the source cannot be deleted after a verified copy, the file counts as
  filed and a warning is logged.

---

## [2.5.0] — 2026-12-13

### Added
- **`--image-match pixels|similar`** (default `off`): compare what is in the
  image, not only the file bytes.
  - `pixels`: an incoming image whose decoded picture equals one in the target
    is handled as a duplicate by the `-D` mode, whatever its name, date or
    metadata. The usual cause is a photo tagged after it was filed: tagging
    changes the bytes, so the returning original no longer matched. The copy in
    the target always stays.
  - `similar`: also finds look-alikes (resized, re-compressed, converted).
    They are always filed normally; every pair is recorded in the cache
    database, and the pairs are combined into groups of any size.
- **`--similar-report FILE.csv`**: list all groups of same and similar photos,
  largest first. Reads the cache database only.
- **`--import-fingerprints FILE`** (with `-O`): load fingerprints computed on
  another machine from a copy of the same files.
- **`--workers N`**: decoding threads (default 4).
- New module `image_match.py`; new dependencies `pillow` and `pi-heif`.
- See `docs/image-matching.md`.

### Changed
- **digiKam's trash folder (`.dtrash`) is no longer part of the collection**,
  in every mode. A photo whose only match was a trashed copy used to be called
  a duplicate. A photo you deleted on purpose is now filed again if it arrives
  again.
- `op.exe` is larger because it contains image decoders.

### Documentation
- `docs/performance.md`: added image decoding benchmarks (hard disk library,
  threads versus processes, free-threaded Python) as design notes.
- `docs/performance.md`: corrected the `-N` and `overwrite` descriptions,
  which still described behaviour from before v2.4.0.

---

## [2.4.0] — 2026-12-13

Safety release. **Behaviour changes** in every `-D` mode; read "Changed" before
upgrading a scheduled job.

### Fixed
- **A filename match was treated as a duplicate.** A file whose name and date
  folder matched an existing file went through master selection even when its
  content was different. With `-D redirect` a unique photo was sent to the
  duplicates directory, and when the incoming file had the older date it was
  the photo *already in the target* that was moved out. With `-D rename`, and
  with the default `-D skip` when the incoming file was older, the existing
  file was renamed `_duplicate`. Content identity is now decided only by
  SHA-256, and in a name conflict the existing file is never moved, renamed
  or replaced.
- **Default `skip` mode created duplicates.** When an incoming file had the
  same content as an existing file but a "better" name, the existing file was
  renamed `_duplicate` and the incoming one copied in, leaving two identical
  files. `skip` and `content` now leave the target untouched.
- **A misspelt `-D` value overwrote files.** An unknown mode (for example
  `-D redirct`) fell through every branch and the incoming file replaced the
  existing one. `-D` is now validated by the argument parser (exit code 2
  before anything is touched) and the dispatcher raises on an unknown mode.
- **Identical files swapped places on re-import.** A master-score tie went to
  the incoming file, so importing an identical, identically named file moved
  the existing copy to the duplicates directory and put the new copy in its
  place. Ties now go to the existing file.
- **Interactive `R` (redirect) was read as `r` (rename).**
- **Interactive mode ignored `-R`** and always redirected to
  `<target>/Duplicates`.
- **Duplicate keywords matched substrings.** `Salt.jpg` (alt),
  `copyright.jpg` (copy) and similar names were scored as copies and lost
  master selection. Markers now match whole tokens at the end of the name
  (`photo_copy`, `photo copy 2`, `photo (1)`, `photo_duplicate_001`) or a
  leading `Copy of`. A trailing space-number counts only for one or two
  digits, so `Trip 2019.jpg` is no longer flagged.
- **Files placed outside the target were recorded in the hash cache**, so a
  redirect directory on another path was treated as part of the collection
  for the rest of the run.
- The log header printed a fixed release date (2026-05-12).

### Added
- **`--conflict-dir DIR`** (default `NameConflicts`, relative to the target or
  absolute). In `-D redirect` mode an incoming file whose name is taken by a
  different file is filed here under its `YYYY_MM_DD` folder, for manual
  filing. Created only when first needed, never in a dry run.
- Log line `NAME CONFLICT: <name> -> <path> (different content; not a
  duplicate)` and move note `[NAME CONFLICT -> <path>]`.
- Interactive prompt for name conflicts: skip / keep both / conflicts folder.
- `test_conflicts.py`: 29 tests pinning the rules above.

### Changed
- **`-D overwrite` no longer overwrites anything.** Identical content needs no
  replacing and different content is a different file, so the incoming file
  is stored under a `_duplicate` name. As a last line of defence, no file
  operation will write over an existing destination.
- **Promotion** of an incoming file to master now happens only in `rename`,
  `redirect` and `interactive` modes, only among identical files, and never
  when the destination is held by a different file.
- `-D skip` with a name conflict always leaves the incoming file in the
  source (previously it depended on which file was older).
- With `-N`, a file occupying the destination is compared by content rather
  than assumed to be a duplicate.
- Log wording: the old `DUPLICATE CONFLICT: ... (reason: filename exists)`
  line is replaced by the `NAME CONFLICT` line, or by `(reason: filename AND
  content match)` when the content is identical. Scripts that parse
  `events.log` may need a new category for `NAME CONFLICT`.
- Two tests in `test_v210.py` that asserted the old demotion of a
  different-content file were rewritten.

### Upgrade notes
- If earlier versions ran with `-D redirect`, the redirect directory may
  contain unique photos. Check its contents against the target before
  deleting from it.
- Scheduled `-D redirect` jobs: add `--conflict-dir` if name conflicts should
  go somewhere other than `<target>/NameConflicts`.

---

## [2.3.0] — 2026-10-26

### Added
- **Video recording dates that hachoir misses.** hachoir rejects many modern
  iPhone `.MOV` files outright ("Unknown MOV file type"), so they had no
  metadata date and the default `-x yes` skipped them on every run; with
  `-x no` they were filed by the file's modified date, which on a sync share
  is the upload date, not the recording date. `get_created_date` now falls
  back to reading the QuickTime `moov/mvhd` atom directly for `.mov`, `.mp4`,
  `.m4v` and `.3gp` whenever hachoir finds no plausible date. Only atom
  headers are read, so it stays fast for large videos. The atom's UTC time is
  converted to local time, matching the local-time EXIF dates of photos, so a
  video recorded in the evening is filed under the day it was recorded.
  Zero/1904 times are still rejected as bogus. Files hachoir already dates
  correctly are unaffected.

---

## [2.2.6] — 2026-10-02

### Changed
- **Dependencies:** hachoir 3.4.0, PyInstaller 6.22.3, ruff 0.16, pytest 9.1;
  GitHub Actions checkout v7, setup-uv v7, upload-artifact v7,
  download-artifact v8, action-gh-release v3 (Dependabot #24-#28, #36-#38).
- `uv.lock` is regenerated; it had drifted from `pyproject.toml`, so CI's
  `uv sync --frozen` was not installing what pyproject asked for. Dependabot
  now uses the `uv` ecosystem, which updates the lock with each bump.
- ruff's rule selection is pinned (`E4`, `E7`, `E9`, `F`) so ruff 0.16's wider
  defaults do not fail CI.

### Fixed
- Removed an unused `duplicate_action` variable in `process_file` (ruff F841).

---

## [2.2.5] — 2026-05-12

### Fixed
- **Cross-platform fix for the v2.2.4 master-score guard.** Linux's `mktime()`
  accepts pre-1970 datetimes and returns a negative timestamp, so the
  `try/except OSError` guard added in v2.2.4 never fired there. A
  sub-threshold date that slipped past upstream sanitation would yield a
  real (very negative) `.timestamp()` and *win* the "oldest wins" master
  tiebreaker instead of losing it. CI caught this when the v2.2.4 push
  failed Linux tests in `TestBogusMetadataDates`. `calculate_master_score`
  now checks `creation_date < _MIN_REASONABLE_DATE` *before* calling
  `.timestamp()`, so sub-threshold dates yield the `float('inf')` sentinel
  on both Windows and Linux. v2.2.4 was tagged in git history but never
  produced a working build artifact.

---

## [2.2.4] — 2026-05-12

### Fixed
- **Crash on files with bogus pre-1970 metadata dates** (e.g. QuickTime/MP4
  files whose `creation_time` atom is zero, which parses to 1904-01-01).
  `calculate_master_score()` called `datetime.timestamp()`, which on Windows
  delegates to `mktime()` and raises `OSError [Errno 22]` for any pre-epoch
  datetime — taking down the whole move/copy job mid-batch. Reported during a
  real `-m -D redirect` run on a 166k-file library that contained at least
  one MP4 with a zero `creation_time` atom.

### Changed
- `get_created_date()` and `get_created_date_fast()` now reject metadata
  creation dates earlier than `_MIN_REASONABLE_DATE` (1990-01-01) and return
  None, so the caller falls back to filesystem mtime. This catches the
  common QuickTime 1904-epoch case as well as Unix-epoch (1970-01-01) zero
  values without requiring per-format special-casing.
- `calculate_master_score()` wraps `.timestamp()` in `try/except OSError`
  (and `OverflowError`/`ValueError`) as a defensive guard. Any pre-1970
  date that slips past upstream sanitation now yields a `float('inf')`
  sentinel — the file loses the date tiebreaker instead of crashing the run.

### Internal
- 8 new regression tests in `TestBogusMetadataDates` (`test_op.py`) covering
  the plausibility helper, both date extractors, and `calculate_master_score`
  with 1904 dates. Suite is now 71 tests (was 63).

---

## [2.2.3] — 2026-05-11

### Changed
- **Documentation reorganization.** README slimmed from 1063 lines to <70:
  logo, one-paragraph summary, highlights, quick-start, links to deep-dive
  docs, build/release badges. All long-form content moved into eight focused
  files under `docs/`:
  - `docs/usage.md` — full CLI synopsis + option table
  - `docs/usage-examples.md` — 30+ worked examples
  - `docs/duplicate-handling.md` — all `-D` modes, redirect layout, comprehensive checking
  - `docs/master-selection.md` — v2.0 master-file logic
  - `docs/performance.md` — cache tuning, `-N`/`-O`/`-C`/`-B`, scheduled refresh
  - `docs/installation.md` — uv / pip / prebuilt `.exe`
  - `docs/building.md` — CI workflow + local Windows build
  - `docs/file-formats.md` — exifread vs hachoir routing matrix
- README logo now uses an `<img width="150">` tag so it renders at a sane
  size on GitHub.
- Smaller `doc/logo.png` asset (38 KB → 9 KB).

### Added
- **CHANGELOG.md** in Keep-a-Changelog format, covering every release from
  v1.3.x through current with proper "Added / Changed / Fixed / Removed"
  sections and tag-comparison links to GitHub.

### Removed
- 12 stale files (~12 MB freed): `main.py` (only printed "Hello"),
  `MANIFEST.in`, `pyinstallerconfig.json` (with a hardcoded path from
  another machine), `pm.png`, the old v2.0.1 `dist/op.exe` (superseded by
  GitHub Releases), three v1.x test scaffold files (`test_simple.py`,
  `test_integration.py`, `run_tests.py` — coverage already duplicated in
  `test_op.py` and `test_v210.py`), three unreferenced log screenshots, and
  `doc/cassette.tape`. Test suite dropped from 71 → 63 with **zero**
  coverage loss.
- `requirements.md` — superseded by `CHANGELOG.md`.

### Internal
- `dist/` added to `.gitignore` so future local PyInstaller builds can't be
  committed by accident.
- No code changes to `op.py` behavior in this release.

---

## [2.2.2] — 2026-05-11

### Fixed
- **SQLite handle leak when `TargetHashCache` init fails.**
  `_init_db()` now closes a partially-opened `sqlite3.Connection` in its `except`
  clause before setting `self.conn = None`, and `__init__()` closes the cache (via
  `self.close()`) if `_build_cache()` raises. Without these fixes, a corrupt DB
  file or a crash during cache build would orphan the underlying file handle.
  Linux silently allowed deleting the open files; Windows raised `WinError 32`
  on tempdir cleanup or any later attempt to remove the cache file. No behavior
  change on the happy path.
- Hardened `TestSetupLoggerHandlerLeak` so it no longer `shutil.rmtree`s an
  open log file and so its path comparison is robust to Windows 8.3 short
  names (`RUNNER~1` vs `runneradmin`).

### Added
- **CI: GitHub Actions Windows build.** `.github/workflows/build.yml` runs the
  full pytest suite on Linux (Ubuntu) **and** Windows, builds `op.exe` on
  `windows-latest` with `--collect-all hachoir --collect-all exifread`,
  smoke-tests it, and uploads it as a 30-day artifact named
  `op-windows-<sha>`. Tagged pushes (`v*`) also publish a GitHub Release with
  the `.exe` auto-attached and release notes generated from git history.

### Removed
- 12 stale files (~12 MB freed): `main.py`, `MANIFEST.in`, `pyinstallerconfig.json`,
  `pm.png`, the old `dist/op.exe` (v2.0.1), `test_simple.py`, `test_integration.py`,
  `run_tests.py`, and three unreferenced log screenshots. The v1.x test
  scaffolding removal drops the suite from 71 → 63 tests with zero coverage
  loss — those tests duplicated `test_op.py` / `test_v210.py` coverage.

### Internal
- `dist/` added to `.gitignore` so local PyInstaller output no longer risks
  being committed.

---

## [2.2.1] — 2026-05-11

### Fixed
- **Crash-safe cache builds.** `_build_cache()` now commits to SQLite every
  1000 freshly-hashed files via a new `_flush_inserts()` helper, instead of
  buffering everything in memory until the walk completes. A crash, kill, or
  power loss during a multi-hour build on a 200k-file tree now loses at most
  ~1000 files of work; the next run resumes from where it left off via the
  existing mtime+size cache-hit logic. ~200 extra commits on a 200k-file
  build (~1s overhead) — negligible compared to the hours protected.
- New class constant `TargetHashCache._COMMIT_BATCH_SIZE = 1000` gates the
  flush cadence.
- Stale deletions still happen once at the end of the walk — they require the
  full walk to know what's actually gone.

### Added
- Regression test `TestIncrementalCommit` shrinks the batch size, injects a
  `RuntimeError` into `calculate_file_hash` partway through, and verifies
  that a subsequent build reuses the partially-persisted rows instead of
  rehashing them.

---

## [2.2.0] — 2026-05-11

### Added
- **`-O` / `--cache-only` mode.** Build or refresh the SQLite hash cache for a
  target directory and exit, **without copying or moving any files**. Pass the
  target as the single positional argument; `SOURCE_DIR` is unused. Honors
  `-C` / `-B` / `-v`. Incompatible with `-m` / `-c` / `-d` / `-N` (exits 2).
  If both positionals are supplied, `DEST_DIR` wins and `SOURCE_DIR` is
  ignored with a stderr warning so a cron entry can reuse a copy-job's
  argument layout.

  Designed to be scheduled via cron / Task Scheduler so subsequent copy jobs
  always find a warm cache. Especially valuable for stable backup trees with
  100k+ files where the first cache build is hours of I/O but every
  subsequent build only rehashes new or modified files.

  Example cron entry:
  ```cron
  0 2 * * * cd /opt/orgphoto && uv run op.py --cache-only /backups/photos
  ```

### Added — tests
- `TestCacheOnlyMode` (8 tests): DB creation, second-run reuse, custom cache
  dir, rejection of incompatible flags, requirement of a target argument,
  nonexistent-target handling, source-arg-ignored warning.
- `TestNormalModeRequiresBothPositionals` — without `-O`, both `SOURCE_DIR`
  and `DEST_DIR` must be supplied (exits 2 with a clear error if not).

---

## [2.1.1] — 2026-05-11

### Fixed
- **Logger handler leak in `set_up_logging()`.** The function now closes and
  detaches stale `FileHandler`s from earlier invocations before attaching the
  new one. Before this fix, calling `set_up_logging()` twice in the same
  Python process (or test invocation) would leave the original handler
  attached, pointing at a deleted log file in a previous destination, and the
  next `logger.info()` call would raise `FileNotFoundError`.
- Removed two stale `test_op.py` tests for v1.x duplicate-mode behavior that
  the v2.0 master-selection feature had superseded; `test_v210.py` already
  has correct v2.0+ coverage in `TestIntegrationFixed`.

### Added
- Regression test `TestSetupLoggerHandlerLeak::test_second_call_replaces_stale_handler`.

---

## [2.1.0] — 2026-02-08

### Added
- **Persistent SQLite hash cache.** SHA-256 hashes are stored in
  `.orgphoto_cache.db` in the target directory and reused across runs. Each
  entry records `(file_path, file_hash, file_size, file_mtime)`; on
  subsequent runs, files whose size + mtime match the cached values skip the
  expensive hash recomputation. Reduces startup on large libraries from
  minutes to seconds.
- **Fast EXIF extraction (default).** Image files (JPEG, TIFF, PNG, WebP,
  HEIC/HEIF) and RAW formats (CR2, CR3, NEF, ARW, DNG, ORF, RW2, RAF, PEF,
  SRW) now route through `exifread`, which reads only the file header — 5-50x
  faster than hachoir's full parse. Falls back to hachoir for video/audio or
  on exifread failure. Disable globally with `--no-fast-exif`.
- **HEIC and RAW format support** that hachoir does not provide on its own.
- `-C` / `--cache-dir DIR` — place `.orgphoto_cache.db` on a different (faster)
  drive than the target. Useful when target is on a slow HDD or NAS.
- `-B` / `--benchmark` — print cache build timing and hit-rate statistics to
  the console.
- Console progress output during both hash cache building and file
  processing.

### Internal
- Comprehensive `test_v210.py` test suite covering the new cache, fast EXIF,
  console progress, and `-B` / `-C` / `-N` / `--no-fast-exif` flags.

---

## [2.0.2] — 2025

### Changed
- Log entries now include the full source path instead of just the filename,
  for better traceability when consolidating multiple archives.

---

## [2.0.1] — 2025-10-14

### Changed
- Enhanced log session headers: 80-character separator lines, clear version
  information, ISO timestamps for session start/end, blank lines between
  sessions for readability.

---

## [2.0.0] — 2025-10-14

### Added — **MAJOR**: Intelligent Master File Selection

When duplicates are detected, orgphoto now automatically determines which file
should be the "master" (definitive version) using a three-tier priority system:

1. **No duplicate keywords** — files with names like `photo_copy.jpg`,
   `vacation (1).jpg`, `sunset_duplicate.jpg`, `image_backup.jpg`, etc. are
   demoted relative to files without those markers.
2. **Shortest filename** — among same-keyword-status files, the shorter name
   wins (originals tend to be shorter).
3. **Oldest creation/modification date** — if names are equally simple, the
   older file wins (first-created tends to be the original).

When the incoming file is the better master, the existing file is **demoted**
according to the active duplicate-handling mode (skip/rename/redirect). When
the existing file is the better master, it is **protected** from being
overwritten even in overwrite mode.

Comprehensive logging records the selection criteria, non-master files, and
the demotion / retention action for every conflict.

### Added — duplicate handling modes
- `-D content` — skip if SHA-256 matches, rename if same filename but
  different content.
- `-D interactive` — prompt for each conflict with full context (filename,
  content match, file sizes, dates) and per-file action choice.
- `-D redirect` — move duplicates to a separate directory structure that
  mirrors the date-based layout.
- `-R DIR` / `--redirect-dir` — directory for redirected duplicates
  (default `Duplicates`).
- `-K WORD` / `--duplicate-keyword` — keyword inserted into duplicate
  filenames (default `duplicate`, e.g. `photo_duplicate.jpg`).
- `-N` / `--no-comprehensive-check` — disable SHA-256 checking for speed on
  very large target directories.

---

## [1.6.0] — 2025

### Added
- Detailed conflict logging showing duplicate file paths and whether the
  conflict is by filename, content, or both.

---

## [1.5.1] — 2025

### Fixed
- Version output appearing multiple times in some invocations.

---

## [1.5.0] — 2025

### Added
- Version displayed in `--help` output header and when run without arguments,
  so users can confirm at a glance which build they're running.

---

## [1.4.1] — 2025

### Changed
- Documentation and README expanded with new features and examples.

---

## [1.4.0] — 2025

### Changed
- **All file types processed by default.** Omitting `-j` / `--extensions` no
  longer restricts processing to a hard-coded list — every file in the
  source tree is considered. Provide `-j` only when you want to filter.

### Added
- Comprehensive help text for all options, with examples in `--examples`.

---

## [1.3.x] — earlier 2025

### Added
- Original comprehensive (SHA-256) duplicate detection system. Builds an
  in-memory hash map of the target tree at startup and compares each
  incoming file against it.

---

[Unreleased]: https://github.com/johnzastrow/orgphoto/compare/v2.2.3...HEAD
[2.2.3]: https://github.com/johnzastrow/orgphoto/compare/v2.2.2...v2.2.3
[2.2.2]: https://github.com/johnzastrow/orgphoto/compare/v2.2.1...v2.2.2
[2.2.1]: https://github.com/johnzastrow/orgphoto/compare/v2.2.0...v2.2.1
[2.2.0]: https://github.com/johnzastrow/orgphoto/compare/v2.1.1...v2.2.0
[2.1.1]: https://github.com/johnzastrow/orgphoto/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/johnzastrow/orgphoto/compare/v2.0.2...v2.1.0
[2.0.2]: https://github.com/johnzastrow/orgphoto/compare/v2.0.1...v2.0.2
[2.0.1]: https://github.com/johnzastrow/orgphoto/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/johnzastrow/orgphoto/compare/v1.6.0...v2.0.0
