# ControlZ

**Your Mac, with a way back.** A working macOS folder history app with local recovery copies, a grouped timeline, and conservative restore previews.

## Open the app

Open `dist/ControlZ.app`, then choose **Protect a folder**. Start with a small project or documents folder. Initial recovery copies are created before monitoring begins. The timeline starts empty: no fabricated events are included.

The app includes its Python runtime and dependencies and can be moved to Applications. This build targets Apple Silicon, macOS 12 or later. It is a local development build, not Developer ID signed or notarized for distribution.

Closing the window leaves monitoring running. Use the menu bar **↶ → Open ControlZ** to return, or **Quit ControlZ** to stop. Automatic login launch is not configured.

## What works

- Native AppKit window, folder picker, menus and menu bar presence; local WKWebView interface with dark, light and system appearance.
- Event-driven FSEvents monitoring, with 0.8–4 second coalescing and metadata reconciliation. No filesystem polling loop.
- Persistent SQLite history and content-addressed SHA-256 recovery copies.
- File creation/deletion/modification, file and folder moves/renames inside a protected folder.
- Related changes grouped by action, folder and time; expandable paths and technical details.
- Overview, recovery filtering, keyword/path search and local queries such as “deleted today”, “modified yesterday”, and “around 3 PM”. Search is deterministic, not an AI causal explanation service.
- Recovery previews, integrity checks, repeat-action protection, conflict detection, and atomic no-replacement publication of restored files.

| Action | Recovery behavior |
| --- | --- |
| Deleted file | Restores saved contents at the original path, only if unoccupied. |
| Modified/overwritten file | Restores the previous version beside the current file with a “recovered” suffix. Never overwrites current work. |
| Moved/renamed file | Moves back only if its identity and contents still match and its original path is free. |
| Moved/renamed folder | Moves back only if its recorded contents remain unchanged, including excluded entries. |
| Deleted folder | Restores the empty folder; recover its files individually. Missing parent folders are recreated during file recovery. |
| Created file | History only. ControlZ does not delete new files as an “undo”. |

A move between separate protected roots, or outside a protected root, is recorded as deletion/creation where visible. Recovering the deletion restores a copy; it does not remove the item at an unobserved destination. Original process attribution is explicitly unknown.

## Coverage and limits

Protection starts when a folder is selected. Files created and removed between reconciliations may not be captured; intermediate edits can coalesce into one event. On restart, the last recorded folder state is compared with disk. Pause preserves the baseline and reconciles on resume. Root access failures preserve the old state instead of inventing mass deletions.

Recovery is limited to regular files of **32 MB or less**, with **2 GB** of content-addressed local storage. At capacity, existing copies remain available, and new captures are history-only with a warning. There is no automatic pruning of retained history. The UI shows the newest 5,000 entries; older data remains stored. This is not a replacement for a complete backup.

Excluded: `.git`, `node_modules`, `.venv`, `__pycache__`, `.Trash`, `Caches`, `.DS_Store`, symbolic links, and special files. Do not select huge trees or a whole home directory. Reconciliation scans the selected tree's metadata after activity; smaller targeted roots keep this efficient.

Snapshots save contents and basic permissions, not ACLs, extended attributes, resource forks, original timestamps or ownership. App/package installs, developer-environment semantics, system configuration monitoring, causal attribution, full disk monitoring and cloud services are not implemented. Restores cannot reverse external application side effects.

macOS permissions are honored. Choose folders through the native picker; macOS may request Files and Folders access. Access failures are surfaced in the app. No elevated helper, Full Disk Access bypass, telemetry or server is used.

## Development

Requires macOS and Python 3.12. The included build was made with a relocatable standalone Python distribution; the portable packager assumes that layout. A system/framework Python may need a different packager for distribution.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m controlz.app
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/build_app.py
open dist/ControlZ.app
```

The icon is included. To regenerate it:

```sh
.venv/bin/python scripts/make_icon.py
iconutil -c icns build/ControlZ.iconset -o controlz/ControlZ.icns
```

Data lives at `~/Library/Application Support/ControlZ/`, with directory permissions `0700` and recovery blobs `0600`. The database uses WAL transactions. The app permits one instance per data directory. Development tests may override `CONTROLZ_DATA_DIR` with a disposable location. Quit the app before manually removing its data; doing so permanently removes recovery history.

## Architecture

- `controlz/core.py`: normalization/diffing, SQLite repository, snapshots, recovery planning and execution. `plan()` is non-mutating except checking snapshots; `recover()` revalidates the plan before applying it.
- `controlz/monitor.py`: native FSEvents source and debounced background worker.
- `controlz/app.py`: native macOS shell, background command bridge, menu bar and lifecycle.
- `controlz/ui/`: offline timeline, grouping, local search and recovery confirmation UI. No network access is allowed by its content security policy.
- `tests/test_recovery.py`: real temporary filesystem operations, storage failures, conflicts, restart recovery and live FSEvents integration.

The monitor feeds persisted normalized events. Future sources can add event kinds and dedicated recovery handlers without changing the UI/native bridge. No unsupported operation is represented as reversible.

## Verification

20 automated tests cover actual deletion restore, file/folder rename and move, editor atomic replacement, preservation of newer data, restart persistence, changed-content conflicts, excluded folder changes, symlink ancestors, corrupt copies, size/storage limits, denied/missing roots, and a live FSEvents deletion after startup reconciliation completes.

The packaged app also passes a native WKWebView smoke test: HTML/JavaScript load, the real backend responds, and the initial interface renders its ready state. Visual screenshot review was blocked because the Mac was locked during development.

## API references

[PyObjC native macOS bindings](https://pyobjc.readthedocs.io/en/latest/) and [watchdog native observer documentation](https://python-watchdog.readthedocs.io/en/latest/api/observers.html).
