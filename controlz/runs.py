"""Explicit local run boundaries, durable baselines and conservative recovery.

A run is a before/after comparison, NOT process attribution or a sandbox.
The independent terminal runner survives closing the desktop application.
"""
from contextlib import contextmanager
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

from .core import History, EXCLUDED, inside
from .recovery import Recovery, fingerprint
from .storage import sync_dir
from .intelligence import compare

ACTIVE = {'ready', 'capturing', 'running', 'finalizing', 'capture_failed'}
LIMITATIONS = ('Only net changes to eligible local files inside this project are compared. '
               'This is not a sandbox or proof of which process changed a file. '
               'Git internals, dependencies, secrets, recognized database files, symbolic links, cloud-only files and oversized files are outside recovery. '
               'Package installations, databases, network requests and cloud actions are not reversed. '
               'New files are left in place. File contents and basic permissions are restored, not extended metadata.')


DATABASE_SUFFIXES = ('.db', '.sqlite', '.sqlite3', '.lrcat', '.photoslibrary', '.photolibrary', '-wal', '-shm', '-journal')


class RunHistory(History):
    def excluded(self, path):
        return super().excluded(path) or path.name.lower().endswith(DATABASE_SUFFIXES)


def atomic_json(path, data):
    temp = path.with_name('.controlz-' + uuid.uuid4().hex)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(data, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
        sync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


class Runs:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.base = self.home / 'runs'
        self.base.mkdir(parents=True, exist_ok=True, mode=0o700)

    def folder(self, run_id):
        if not re.fullmatch(r'[a-f0-9]{32}', run_id):
            raise ValueError('Invalid run identifier')
        return self.base / run_id

    @contextmanager
    def lock(self, path):
        with open(path, 'a') as f:
            os.chmod(path, 0o600)
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('This run is busy. Wait for its terminal process to finish.') from None
            yield

    def load(self, run_id):
        return json.loads((self.folder(run_id) / 'run.json').read_text())

    def save(self, run):
        atomic_json(self.folder(run['id']) / 'run.json', run)

    def list(self):
        result = []
        for path in self.base.glob('*/run.json'):
            try:
                r = json.loads(path.read_text())
                # Polling reads metadata only; never rescans a project.
                r['busy'] = self.busy(r['id'])
                result.append(r)
            except (OSError, ValueError):
                continue
        return sorted(result, key=lambda r: r['created'], reverse=True)

    def busy(self, run_id):
        try:
            with self.lock(self.folder(run_id) / 'run.lock'):
                return False
        except ValueError:
            return True

    def history(self, run_id):
        self.load(run_id)  # Reject unknown IDs before creating any storage.
        return RunHistory(self.folder(run_id) / 'history')

    def claude(self):
        candidates = [shutil.which('claude'), str(Path.home() / '.local/bin/claude'),
                      '/opt/homebrew/bin/claude', '/usr/local/bin/claude']
        for candidate in candidates:
            if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return str(Path(candidate).resolve())
        raise ValueError('Claude Code was not found. Install it and sign in from Terminal before starting a run.')

    def usage(self):
        return sum(p.stat().st_size for store in self.base.glob('*/history/versions') for p in store.rglob('*') if p.is_file())

    def exclusions(self, root):
        found = []
        def walk(path):
            with os.scandir(path) as entries:
                for entry in entries:
                    p = Path(entry.path)
                    if entry.name in EXCLUDED or entry.name.startswith(('.env.', '.controlz-')) or entry.name.lower().endswith(DATABASE_SUFFIXES):
                        found.append({'path': str(p), 'reason': 'Excluded by file protection policy'})
                    elif entry.is_symlink():
                        found.append({'path': str(p), 'reason': 'Symbolic link — not followed'})
                    elif entry.is_dir(follow_symlinks=False):
                        walk(p)
                    elif not entry.is_file(follow_symlinks=False):
                        found.append({'path': str(p), 'reason': 'Not a regular file'})
                    elif entry.stat(follow_symlinks=False).st_nlink > 1:
                        # Restoring one name cannot safely restore a hard-linked object.
                        raise ValueError(f'Hard-linked file is unsupported in a protected run: {p}')
        walk(root)
        return found

    def prepare(self, path, options=None, agent='Project run'):
        root = Path(path).expanduser().resolve(strict=True)
        if not root.is_dir() or root == Path('/') or root == Path.home():
            raise ValueError('Choose a project folder, not your entire home or disk')
        if inside(self.home, root) or inside(root, self.home):
            raise ValueError('Choose a project outside ControlZ storage')
        with self.lock(self.base / 'registry.lock'):
            for run in self.list():
                other = Path(run['root'])
                if run['status'] in ACTIVE and (inside(root, other) or inside(other, root)):
                    raise ValueError('This project overlaps an unfinished run. Finish or discard that run first.')
            run_id = uuid.uuid4().hex
            folder = self.folder(run_id)
            folder.mkdir(mode=0o700)
            run = {'id': run_id, 'created': time.time(), 'root': str(root), 'agent': agent,
                   'status': 'capturing', 'error': '', 'count': 0, 'limitations': LIMITATIONS}
            self.save(run)
            h = self.history(run_id)
            try:
                policy = options or h.options()
                reserved = sum(max(0, r.get('budget', 0) - r.get('storage', 0)) for r in self.list() if r['status'] in ACTIVE and r['id'] != run_id)
                remaining = policy['budget'] - self.usage() - reserved
                if remaining < 64 * 1024**2:
                    raise ValueError('Run storage budget is full. Discard an old run before continuing.')
                h.configure({'budget': min(remaining, 512 * 1024**2), 'max_file': policy['max_file']})
                exclusions = self.exclusions(root)
                h.add_root(root)
                baseline = json.loads(h.db.execute('SELECT state FROM roots').fetchone()[0])
                gaps = [dict(path=p, reason=v['reason']) for p, v in baseline.items() if not v['dir'] and not v.get('blob')]
                if gaps:
                    raise ValueError(f'Baseline incomplete: {gaps[0]["path"]}: {gaps[0]["reason"]}. Agent was not started.')
                for v in baseline.values():
                    if v.get('blob'):
                        h.store.verify(v['blob'])
                run.update(status='ready', files=sum(not v['dir'] for v in baseline.values()),
                           exclusions=exclusions[:200], excluded_count=len(exclusions), storage=h.used,
                           budget=h.options()['budget'], max_file=h.options()['max_file'])
                self.save(run)
                return run
            except Exception as e:
                run.update(status='failed', error=str(e), storage=h.used)
                self.save(run)
                raise
            finally:
                h.db.close()

    def execute(self, run_id, command=None, agent=None):
        with self.lock(self.folder(run_id) / 'run.lock'):
            run = self.load(run_id)
            if run['status'] != 'ready':
                raise ValueError('Only a ready run can be launched')
            command = command or [self.claude()]
            h = self.history(run_id)
            try:
                root = Path(run['root'])
                # Recapture immediately before launching; never use a stale setup baseline.
                h.validate_path(root / '.controlz-root-check', root)
                exclusions = self.exclusions(root)
                baseline = h.scan(root, {})
                if any(not v['dir'] and not v.get('blob') for v in baseline.values()):
                    raise ValueError('Baseline could not be completed. Agent was not started.')
                for value in baseline.values():
                    if value.get('blob'):
                        h.store.verify(value['blob'])
                with h.db:
                    h.db.execute('UPDATE roots SET state=? WHERE path=?', (json.dumps(baseline), str(root)))
                run.update(status='running', agent=agent or run['agent'], started=time.time(), error='', files=sum(not v['dir'] for v in baseline.values()),
                           exclusions=exclusions[:200], excluded_count=len(exclusions), storage=h.used)
                self.save(run)
                print('\nControlZ: baseline ready. Changes during this run will be compared when the agent exits.\n' + LIMITATIONS + '\n', flush=True)
                env = os.environ.copy()
                # Bundled Python variables must not contaminate the agent's subprocesses.
                for key in ('PYTHONHOME', 'PYTHONPATH', 'PYTHONNOUSERSITE'):
                    env.pop(key, None)
                env['CONTROLZ_RUN_ID'] = run_id
                proc = subprocess.Popen(command, cwd=root, env=env)
                run['runner_pid'], run['child_pid'] = os.getpid(), proc.pid
                self.save(run)
                try:
                    code = proc.wait()
                except KeyboardInterrupt:
                    # Ctrl-C also reaches the foreground agent. Do not finalize until it exits.
                    print('\nWaiting for the agent to exit before closing the run…', flush=True)
                    code = proc.wait()
                run['exit_code'] = code
                self.save(run)
                return self._finish(run, h)
            except BaseException as e:
                run.update(status='capture_failed' if run['status'] != 'ready' else 'failed', error=str(e) or type(e).__name__)
                self.save(run)
                raise
            finally:
                h.db.close()

    def _finish(self, run, h):
        root = Path(run['root'])
        h.validate_path(root / '.controlz-root-check', root)
        run.update(status='finalizing')
        self.save(run)
        before = json.loads(h.db.execute('SELECT state FROM roots WHERE path=?', (str(root),)).fetchone()[0])
        after = h.scan(root, {})
        # Directory rename inference can absorb excluded children. Compare paths instead;
        # a renamed file is safely represented as recovered old path + retained new path.
        changes = []
        for path in sorted(set(before) | set(after)):
            a, b = before.get(path), after.get(path)
            if a is None:
                changes.append(('created', None, b))
            elif b is None:
                changes.append(('deleted', a, None))
            elif a['dir'] != b['dir']:
                changes.extend([('deleted', a, None), ('created', None, b)])
            elif not a['dir'] and (a.get('blob') != b.get('blob') or a['mode'] != b['mode']):
                changes.append(('modified', a, b))
        with h.db:
            h.db.execute('DELETE FROM events')
            h.record_changes(changes, root, source='run')
        run.update(status='review', ended=time.time(), count=len(changes), storage=h.used,
                   error='', gaps=[{'path': p, 'reason': v['reason']} for p, v in after.items() if not v['dir'] and not v.get('blob')])
        self.save(run)
        return run

    def finish(self, run_id):
        """Explicit user recovery after runner interruption; no claim detached work stopped."""
        with self.lock(self.folder(run_id) / 'run.lock'):
            run = self.load(run_id)
            if run['status'] not in {'running', 'capturing', 'finalizing', 'capture_failed'}:
                raise ValueError('This run does not need finalization')
            h = self.history(run_id)
            try:
                return self._finish(run, h)
            finally:
                h.db.close()

    def eligibility(self, h, event):
        if event['done']:
            return 'recovered', 'Recovery completed'
        a, b = event['before'], event['after']
        if event['kind'] == 'created':
            return 'retained', 'New paths are kept. Renames appear as an old path to recover and a new path to keep.'
        try:
            h.validate_path(a['path'], event['root'])
            if b:
                if b['dir'] or not b.get('blob'):
                    raise ValueError('No verified end-of-run contents; review manually')
                if Path(b['path']).stat().st_nlink > 1:
                    raise ValueError('File now has hard links; review manually')
                current = fingerprint(b['path'])
                if current['hash'] != b['blob'] or current['mode'] != b['mode']:
                    raise ValueError('Changed after the run. Current work will not be overwritten.')
            elif os.path.lexists(a['path']):
                raise ValueError('The deleted path is occupied again. Current work will not be overwritten.')
            if not a['dir']:
                h.store.verify(a.get('blob'))
            return 'ready', 'Restore starting contents; any current version is preserved beside the file.'
        except (OSError, ValueError) as e:
            return 'conflict', str(e)

    def detail(self, run_id):
        run = self.load(run_id)
        run['busy'] = self.busy(run_id)
        if run['status'] != 'review':
            return {**run, 'events': [], 'sessions': []}
        with self.lock(self.folder(run_id) / 'run.lock'):
            h = self.history(run_id)
            try:
                events = h.events(limit=20001)
                for e in events:
                    e['recovery_status'], e['recovery_note'] = self.eligibility(h, e)
                sessions = [json.loads(r[0]) for r in h.db.execute("SELECT data FROM sessions WHERE status IN ('blocked','running')")]
                return {**run, 'events': events[:20000], 'truncated': len(events) > 20000, 'sessions': sessions}
            finally:
                h.db.close()

    def require_idle_project(self, run_id):
        root = Path(self.load(run_id)['root'])
        for other in self.list():
            if other['id'] != run_id and other['status'] in ACTIVE:
                path = Path(other['root'])
                if inside(root, path) or inside(path, root):
                    raise ValueError('Finish the other run on this project before recovery')

    def preview(self, run_id, ids):
        with self.lock(self.base / 'registry.lock'), self.lock(self.folder(run_id) / 'run.lock'):
            self.require_idle_project(run_id)
            if self.load(run_id)['status'] != 'review':
                raise ValueError('Finish the run before recovery')
            h = self.history(run_id)
            try:
                for event_id in ids:
                    status, note = self.eligibility(h, h.event(event_id))
                    if status != 'ready':
                        raise ValueError(note)
                return Recovery(h).preview(ids, replace=True)
            finally:
                h.db.close()

    def recover(self, run_id, session_id):
        with self.lock(self.base / 'registry.lock'), self.lock(self.folder(run_id) / 'run.lock'):
            self.require_idle_project(run_id)
            h = self.history(run_id)
            try:
                r = Recovery(h, reconcile=False)
                session = r.load(session_id)
                if session['status'] == 'preview':
                    for step in session['steps']:
                        status, note = self.eligibility(h, h.event(step['event_id']))
                        if status != 'ready':
                            raise ValueError(note)
                return r.execute(session_id)
            finally:
                h.db.close()

    def cancel(self, run_id, session_id):
        with self.lock(self.folder(run_id) / 'run.lock'):
            h = self.history(run_id)
            try:
                return Recovery(h).cancel(session_id)
            finally:
                h.db.close()

    def comparison(self, run_id, event_id):
        with self.lock(self.folder(run_id) / 'run.lock'):
            h = self.history(run_id)
            try:
                return compare(h, event_id)
            finally:
                h.db.close()

    def discard(self, run_id):
        with self.lock(self.base / 'registry.lock'):
            with self.lock(self.folder(run_id) / 'run.lock'):
                if self.load(run_id)['status'] in {'running', 'finalizing', 'capture_failed'}:
                    raise ValueError('Finalize this interrupted run before discarding its recovery data')
                shutil.rmtree(self.folder(run_id))


def main():
    parser = argparse.ArgumentParser(description='ControlZ protected local runs')
    parser.add_argument('--home', type=Path, default=Path.home() / 'Library/Application Support/ControlZ')
    sub = parser.add_subparsers(dest='action', required=True)
    execute = sub.add_parser('execute')
    execute.add_argument('run_id')
    execute.add_argument('--agent', choices=['claude', 'terminal'], default='claude')
    args = parser.parse_args()
    try:
        runs = Runs(args.home)
        command = ['/bin/zsh', '-l'] if args.agent == 'terminal' else None
        result = runs.execute(args.run_id, command, agent='Protected Terminal' if command else 'Claude Code')
        print(f'\nControlZ: {result["count"]} changes ready to review in the app.')
    except Exception as e:
        print(f'ControlZ: {e}', file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
