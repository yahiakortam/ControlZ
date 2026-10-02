# ControlZ

**Let it work. Keep a way back.** ControlZ 0.3 adds protected project runs to
its native macOS app, with verified baselines, before/after comparisons and
conservative, resumable recovery. Existing folder history remains available.

## Use the app

Open `dist/ControlZ.app`. Choose **Start protected run**, select a project, and
review its baseline and exclusions. Launch **Claude Code** if installed, or
**Protected Terminal** to run your preferred CLI agent or commands. Exit the agent
(or type `exit` in the protected shell), then open **Review changes** in ControlZ.
Select eligible changes, preview every destination, and confirm recovery.

The runner operates independently of the app window. ControlZ does not install,
authenticate, prompt, or bypass permissions for an agent. Keep background commands
stopped before recovery. See [Protected runs](docs/PROTECTED_RUNS.md) for precise
coverage, storage, interruption and attribution limits.

For continuous folder history, open **Protection → Protect this Mac** to review automatically
discovered Desktop, Documents, Downloads and project folders. Protection captures
an initial baseline before marking eligible files protected. You can also add a
specific folder. **Protection** shows indexing, inaccessible locations and recovery
gaps; no permission or capture failure is silently labeled full protection.

The app has a native AppKit window, a menu bar presence, a local WebKit interface,
and dark/light/system appearance. Closing its window leaves monitoring active.
Quit from the menu bar to stop it. Automatic login launch is not configured.

This self-contained local Apple Silicon build targets macOS 12+. It includes its
runtime and can move to Applications. It is not Developer ID signed or notarized
for public distribution. No server, telemetry or cloud account is used.

## Capabilities

| Capability | Actual behavior |
| --- | --- |
| Protected runs | Verified project baseline before launch, net changes on exit, explicit exclusions, selected recovery and later-edit conflicts. No process attribution or sandbox guarantee. |
| Protect this Mac | Bounded discovery of everyday folders and top-level projects; user reviews the coverage list before capture. It does not promise every file on every disk. |
| Live history | FSEvents notifications with 0.8–4 second coalescing. Reconciles affected directory subtrees when possible, falling back to the root for coarse events. |
| Meaningful actions | Durable groups of related operations, deleted project trees, bulk edits, app versions, package inventories, and developer-manifest evidence. Groups establish observation proximity, not a proven common cause. |
| Deleted files/projects | One preview lists all captured destinations. Restore a whole recorded deletion action, including nested and empty folders. |
| Moves/renames | Return unchanged files/folders to unoccupied original paths after checking identities, content, and folder changes. |
| Modified files | Default: restore the previous version beside the current file. Optional explicit replacement: preserve the current file at the displayed sibling path before publishing the old contents. |
| Interrupted recovery | Durable journal records staging identity, publication and completion. Resume after restart without blindly redoing completed work. Uncertain states stop for review. |
| Version storage | SHA-256 manifests, compressed shared 1 MiB chunks, configurable file size/storage/retention, verification on recovery, and an integrity audit. Legacy raw snapshots remain readable. |
| App history | Read-only bundle version inventories in `/Applications` and `~/Applications`, including one level of organizational subfolders. App appearance/removal/version changes are history only. |
| Homebrew history | Read-only formula receipts under standard Apple Silicon/Intel Cellars. Installed version changes and on-request/dependency metadata are recorded. No brew commands, uninstalls or downgrades are executed. Casks/custom prefixes are not separately inventoried. |
| Developer configuration | Captures standard shell/Git configuration files, recognizes project manifests in protected folders, and provides before/after UTF-8 text diffs. |
| Investigate | Search paths/keywords and local time phrases; choose a time window and project path to inspect recorded evidence. This is not an AI diagnosis or a claim that a nearby change caused a failure. |
| Validation | Unit/integration tests, real process-interruption tests, native UI recovery, integrity audit and a repeatable disposable soak workload. |

### Recovery safety

Every action has a concrete preview. All untouched destinations are preflighted
before execution and each publication uses no-replacement filesystem operations.
Ancestor traversal uses file descriptors that reject symbolic links. Interrupted
publication is recognized using persisted identity and content evidence.

Multi-file recovery is **resumable, not globally atomic**: if a concurrent writer
creates a conflict halfway through, already restored files remain and the journal
reports where recovery stopped. Resume rechecks remaining work. Original-location
replacement is available only for regular captured files; newer contents are
preserved at the exact sibling location listed in the preview.

Creating a file is history only; ControlZ never deletes new files as an automatic
undo. App/package reversals are history only. Moved files that changed afterward
are blocked rather than moved based on stale assumptions.

## Coverage and honest limits

- Coverage starts with the initial baseline. Rapid create/delete cycles and
  intermediate writes between reconciliations may not be captured. Changes while
  closed/paused are compared on startup/resume, with no claim to intermediate history.
- A missing, unreadable or replaced root preserves its last known baseline instead
  of generating mass deletions. For a changed root identity, stop watching and
  re-enroll after reviewing the location.
- Cloud-only placeholders are skipped when macOS exposes the dataless flag.
  ControlZ does not promise recovery of content that has never existed locally.
- Default storage is **2 GB**, default maximum file size **32 MB**, and historical
  recovery retention **30 days**. All are adjustable in Settings. Existing current
  baselines and unfinished recovery jobs are pinned. If pinned data fills the
  budget, new captures become explicit recovery gaps. Changing retention affects
  historical payloads during daily maintenance; timeline metadata remains.
- The timeline shows the latest 5,000 entries. Investigate queries up to 20,000
  entries in a selected window of up to one year and reports truncation.
- Excluded: `.git`, `node_modules`, `.venv`, `__pycache__`, `build`, `dist`, `.Trash`,
  `Caches`, `.DS_Store`, `.env`/`.env.*`, `.ssh`, `.aws`, `.npmrc`, `.pypirc`, symbolic
  links and special files. Known exclusion names apply at any depth.
- Contents and basic permissions are saved. Ownership, ACLs, resource forks,
  extended attributes and original timestamps are not restored. This complements
  a full backup; it is not a full system image or universal rollback.
- Moves across separately protected roots or outside coverage are observed as
  deletion/creation where visible. Restoring a deletion makes a copy; it does not
  remove the item from an unobserved destination.
- Process attribution is **unknown** unless a future source supplies evidence.
  App and package histories identify inventory state, not the process that changed it.

Protect this Mac also enables versioning of `.zshrc`, `.zprofile`, `.bashrc`,
`.bash_profile`, `.gitconfig`, `.config/git/config`, and `.config/fish/config.fish`.
These can contain sensitive values; the enrollment screen explains that their
copies remain local. Full Disk Access must be granted by the user when needed;
ControlZ opens the relevant settings pane but never grants permission itself or
bypasses macOS protections.

## Development

Use macOS and Python 3.12:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m controlz.app
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/validate_workload.py --seconds 60
.venv/bin/python scripts/build_app.py
open dist/ControlZ.app
```

The portable packager expects a relocatable standalone Python distribution like
the one used for this build. A framework/system Python requires a different
packaging layout for distribution. The app icon is included; regenerate with
`scripts/make_icon.py`, then `iconutil -c icns build/ControlZ.iconset -o controlz/ControlZ.icns`.

Data lives under `~/Library/Application Support/ControlZ/`, protected by directory
mode `0700` and version/chunk mode `0600`. SQLite uses WAL transactions. Upgrading a v1 database first saves a private `history-v1-backup.sqlite3` copy; existing raw recovery files remain readable. One app
instance is permitted per data directory. `CONTROLZ_DATA_DIR` selects a disposable
location for development; such windows are labeled **Validation**. Quit before
manually removing data; removal permanently discards recovery history.

### Architecture

- `core.py`: persistent history, schema migration, normalization, coverage and lifecycle.
- `monitor.py`: FSEvents source, debounce, targeted reconciliation and maintenance.
- `storage.py`: compressed shared chunks, integrity checking and reference-based pruning.
- `recovery.py`: previews, safe filesystem execution and persistent recovery journals.
- `coverage.py`: bounded automatic folder/project discovery.
- `sources.py`: app/Homebrew inventories and configuration capture; no shell execution.
- `intelligence.py`: evidence-based summaries, text comparisons and investigations.
- `app.py` / `ui/`: native shell, background bridge and offline interface.

### Validation evidence

The suite covers project recovery after restart, real process death after file
publication, staging/preservation interruption, concurrent destination conflicts,
newer-data preservation, read-only directories, symlink ancestors, replaced roots,
incremental scans, corrupt storage, full-disk handling, retention pinning, legacy
migration, config comparison, app/package inventories and actual FSEvents delivery.

A native UI test previewed and restored a deleted project containing **13 files
and two folders**, then verified every restored file on disk. Coverage and
investigation controls were exercised in the same isolated app. The timeline was
visually reviewed; it contains real generated test history only in its disposable
validation database, never seeded into the user's history.

See `docs/validation-report.json` for the measured bounded soak. This test is
repeatable and reports process CPU/RSS and detection latency. It does not establish
long-term battery impact, resilience to all third-party apps, or production readiness.
Sustained real-world trials remain a release gate, documented in `docs/IMPLEMENTATION.md`.

### Source references

[PyObjC](https://pyobjc.readthedocs.io/en/latest/),
[watchdog observers](https://python-watchdog.readthedocs.io/en/latest/api/observers.html),
[Apple bundle versions](https://developer.apple.com/documentation/bundleresources/information-property-list/cfbundleshortversionstring),
[Homebrew filesystem terminology](https://docs.brew.sh/Manpage), and
[macOS file access](https://developer.apple.com/documentation/security/accessing-files-from-the-macos-app-sandbox?language=objc).
