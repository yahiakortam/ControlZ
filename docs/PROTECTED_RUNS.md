# Protected runs — version 0.3

## Workflow

1. Start a protected run and select a project folder.
2. ControlZ captures and verifies eligible files before showing the launch screen.
   An incomplete baseline prevents launch; fix the limit/access problem and create
   another run. Excluded paths are listed separately from failed captures.
3. Choose Claude Code (installed separately) or Protected Terminal. Terminal opens
   in the project; the baseline is refreshed and verified before the child starts.
4. Work normally and exit the agent or shell when finished. Stop any background
   commands it started. The runner captures the end state and saves net changes.
5. Review changes, compare captured text, select recoverable items and preview.
   Confirm to recover. Current contents are preserved at the displayed sibling
   paths before a modified file is replaced.

Claude Code uses its usual account and permission model. Protected Terminal allows
other CLI agents or ordinary shell commands without installing an integration.
Neither mode intercepts external actions or restricts the child process.

## What the run proves

The record proves the two captured states and an explicit execution interval. It
does **not** prove which actor caused an individual change. Concurrent human edits
inside the interval are included. Files created and deleted entirely inside the
interval and intermediate versions are not captured. Avoid editing the same
project during capture or during a run whose changes you intend to reverse.

There is no per-tool hook, process attribution, reverse-patch merge, whole-computer
protection, sandbox, anti-tamper vault or external-action rollback in this release.
Copies are local and protected by filesystem permissions, not app-level encryption.
Normal macOS access permissions apply. A same-user agent can access the vault if
its own permissions permit; this product is not a security boundary.

## Recovery contract

- Deleted eligible files return only to vacant paths.
- Modified files are recoverable only when their current hash and basic mode match
  the captured end state. Later edits are blocked, not merged or overwritten.
- Paths are checked again at preview/execution. The existing recovery journal
  stages verified contents and publishes without overwriting a newly occupied path.
- Renames are represented conservatively as deletion + creation. Recovering the old
  path leaves the new path in place. New files/directories are never auto-deleted.
- Root replacement, symlinks, hard links and occupied destinations stop recovery.
- Multi-file recovery is resumable, not one atomic transaction. Resume interrupted
  jobs from Review changes. Current versions preserved before replacement remain
  on disk even if recovery is interrupted.
- Extended attributes, ACLs, ownership and app-specific semantics are not restored.

## Coverage and storage

The folder-history exclusions also apply to runs: `.git`, `node_modules`, `.venv`,
build output, caches, credential folders, `.env` variants and symbolic/special
files. Recognized database/library suffixes (`.db`, `.sqlite`, `.sqlite3`, `.lrcat`,
`.photoslibrary`, `.photolibrary`, `-wal`, `-shm`, `-journal`) are excluded. This is
not complete database detection; do not run against live application data stores.
Hard-linked baseline files are rejected. Uncapturable eligible files, including
oversized files and dataless placeholders, block initial launch.

Each run has a separate private history database and version store under
`~/Library/Application Support/ControlZ/runs/<id>/`. Folder-history maintenance
cannot prune these copies. Run versions use a separate aggregate budget equal to
the configured storage budget, with a maximum 512 MB reserved per active run.
Completed runs retain actual stored versions. SQLite/metadata overhead is additional.
Baseline + end-state data must fit that run's allocation; end-state capture gaps
are blocked from recovery. Copies are retained until the user explicitly discards
a run. Discard confirmation removes recovery history, never project files.

## Interruptions

Closing or quitting the desktop app does not stop a terminal runner. While its
lock is held, finalizing/discarding/recovery cannot race the runner. If the runner
crashes, reopen the run and finalize it only after stopping the agent and all its
background commands. This captures the state at finalization time, which may
include changes since the interruption. Detached processes cannot be proven stopped.

## Validation

`python -m unittest discover -s tests -q` includes disposable subprocess scenarios:
shell deletion of untracked files, overwrite recovery, later human edits, stale
previews, refreshed baselines, launch refusal on incomplete capture, exclusions,
renames, symlink/hard-link/root conflicts, overlapping runs, storage reservations,
failed commands and explicit discard. A child process calls `os._exit(77)` after
publication; a fresh process resumes the journal and verifies original and
preserved contents. These tests establish bounded file recovery, not competitive
superiority or agent attribution. Claude Code itself requires a separate installed
and authenticated CLI to test live agent behavior.
