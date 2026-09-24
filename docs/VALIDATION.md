# Validation record — ControlZ 0.2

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
