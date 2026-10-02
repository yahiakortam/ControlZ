# Validation record — ControlZ 0.3

Validated October 2, 2026 on the local Mac.

- **65 tests pass**, including 21 protected-run tests and the 44 existing recovery
  tests. Real child processes mutate disposable projects and one exits abruptly
  after publishing a restored file; a fresh process resumes successfully.
- Native AppKit/WKWebView validation used a separate app bundle and private test
  data. The folder picker captured three generated files, exposed runner choices,
  and launched the independent protected Terminal runner.
- A generated subprocess run deleted an untracked file and overwrote two files.
  One received a later human edit. The UI disabled its recovery checkbox, showed
  a correct text diff for another file, previewed exact destinations, and restored
  the two selected items. Disk assertions verified both originals, the preserved
  current version, and the untouched human edit.
- Production 0.3 opens on Protected runs, preserving the existing Documents and
  Downloads folder-history configuration. Existing large-file coverage gaps
  remain visible; this release does not silently expand monitoring.
- Claude Code is not installed in this environment. Its launch path is integrated
  but a live authenticated Claude task was not tested. Protected Terminal launch
  was verified; mutations were exercised with disposable subprocess fixtures.
- No head-to-head competitor benchmark, process attribution, automatic merge,
  security-isolation claim, or new long-duration battery test is implied.

## Historical validation — ControlZ 0.2


Validated on the development Mac, 2026-09-24. These results describe the tested
workloads, not a guarantee of universal undo or long-term production reliability.

## Automated correctness

44 tests pass. The suite performs real filesystem operations in temporary roots:

- Deleted project recovery after restarting the history engine.
- Actual child-process exit immediately after publishing a restored file, followed
  by journal recovery and byte-for-byte verification of the complete project.
- Interrupted staging and interrupted preservation of a newer version.
- Atomic editor saves, modified-file recovery, file/folder moves and renames.
- Preflight conflicts and a concurrent writer creating a destination after preview.
- Read-only folder recovery with nested files and finalized permissions.
- Symlink ancestors, replaced roots, missing volumes, unreadable scans and corrupt versions.
- Compression/chunk sharing, budget exhaustion, free-disk failure, retention expiry,
  baseline/incomplete-job pinning and legacy database backup/migration.
- Real FSEvents delivery, targeted subtree reconciliation, app/package inventory
  changes and configuration comparison.

## Sustained disposable workload

The latest machine-readable results are in `validation-report.json`.

- 122.338 seconds; 44 complete project creation/deletion/recovery cycles.
- 1,760 restored files verified against their expected SHA-256 hashes.
- 1,761 stored versions passed integrity verification; zero capture failures.
- Mean deletion detection: 0.89 seconds; maximum: 0.94 seconds.
- Peak workload process RSS: 55,590,912 bytes.
- Workload process CPU: 34.913 seconds, including file generation, polling assertions,
  recovery, hashing and integrity audit. This is not the app's idle CPU measurement.

## Native interface verification

Used a separate bundle identifier and disposable history/discovery directories.
No example history was seeded into the user's database.

- Visually inspected the dark timeline and Protection screen.
- Opened a 15-item deletion action preview, confirmed recovery, then checked all
  13 restored file contents and the two directories on disk.
- Exercised Protection and time-window Investigate through native accessibility controls.
- Used Protect this Mac to enroll generated Documents and Projects locations;
  verified configuration, app and Homebrew baselines.
- Changed a generated app's bundle version, added a package receipt and edited a
  shell configuration. All three appeared automatically in the timeline.
- Opened Compare and verified the exact configuration before/after diff.
- Fixed unnecessary timeline rebuilding discovered during this test, preserving
  stable controls when backend state has not changed.

## Remaining release gates

A longer real-world trial is still needed for battery impact, large libraries,
external/cloud storage, and interactions with many third-party applications.
Developer ID signing/notarization, automatic login launch, full metadata recovery,
all-volume coverage and automatic app/package rollback are not part of this build.
These limits are exposed in the app and README; unsupported actions stay history only.
