from __future__ import annotations
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import time
import uuid
from .storage import VersionStore, sync_dir

EXCLUDED = {'.git', 'node_modules', '.venv', '__pycache__', '.DS_Store', '.Trash', 'Caches', '.env', '.ssh', '.aws', '.npmrc', '.pypirc', '.controlz-validation', 'build', 'dist'}
MAX_FILE = 32 * 1024 * 1024
MAX_STORE = 2 * 1024 * 1024 * 1024


def inside(path, root):
    return path == root or root in path.parents


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def tree_signature(root):
    """Include even excluded entries when checking whether a folder move is safe."""
    h = hashlib.sha256()
    def walk(folder):
        for p in sorted(folder.iterdir()):
            st = p.lstat()
            h.update(str(p.relative_to(root)).encode())
            h.update(str((st.st_mode, st.st_ino, st.st_size if not p.is_dir() else 0)).encode())
            if p.is_symlink():
                h.update(os.readlink(p).encode())
            elif p.is_dir():
                walk(p)
            elif p.is_file():
                h.update(str(st.st_mtime_ns).encode())
            else:
                h.update(str(st.st_ctime_ns).encode())
    walk(root)
    return h.hexdigest()


def rename_exclusive(source, target):
    """Atomic no-clobber rename, including directories, on macOS."""
    libc = ctypes.CDLL(None, use_errno=True)
    fn = libc.renamex_np
    fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    fn.restype = ctypes.c_int
    if fn(os.fsencode(source), os.fsencode(target), 4):  # RENAME_EXCL
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(target))


class History:
    def __init__(self, home):
        self.home = Path(home).resolve()
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.home, 0o700)
        self.blobs = self.home / 'versions'
        self.blobs.mkdir(exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.home / 'history.sqlite3', check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        existing = {r[1] for r in self.db.execute('PRAGMA table_info(events)')}
        backup_path = self.home / 'history-v1-backup.sqlite3'
        if existing and 'action_id' not in existing and not backup_path.exists():
            backup = sqlite3.connect(backup_path)
            try:
                self.db.backup(backup)
            finally:
                backup.close()
            os.chmod(backup_path, 0o600)
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS roots(path TEXT PRIMARY KEY, state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, time REAL, root TEXT, kind TEXT,
          before TEXT, after TEXT, done INTEGER DEFAULT 0, result TEXT);
        ''')
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS coverage(path TEXT PRIMARY KEY, status TEXT, detail TEXT, updated REAL);
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, created REAL, status TEXT, data TEXT);
        CREATE TABLE IF NOT EXISTS inventories(source TEXT PRIMARY KEY, data TEXT, updated REAL);
        CREATE INDEX IF NOT EXISTS events_time ON events(time);
        """)
        columns = {r[1] for r in self.db.execute('PRAGMA table_info(events)')}
        for name, kind in [('action_id', 'TEXT'), ('source', "TEXT DEFAULT 'files'"), ('expired', 'INTEGER DEFAULT 0')]:
            if name not in columns:
                self.db.execute(f'ALTER TABLE events ADD COLUMN {name} {kind}')
        legacy_groups = {}
        for event_id, occurred, root, kind in self.db.execute('SELECT id,time,root,kind FROM events WHERE action_id IS NULL').fetchall():
            group = legacy_groups.setdefault((occurred, root, kind), uuid.uuid4().hex)
            self.db.execute('UPDATE events SET action_id=? WHERE id=?', (group, event_id))
        self.db.execute('PRAGMA user_version=2')
        self.db.commit()
        self.settings = {r[0]: json.loads(r[1]) for r in self.db.execute('SELECT key,value FROM settings')}
        self.store = VersionStore(self.blobs)
        self.metrics = {'scans': 0, 'scan_seconds': 0, 'last_scan_seconds': 0, 'events_recorded': 0, 'capture_failures': 0, 'started': time.time()}
        self.progress = {}
        self.warning = ''
        self.paused = False

    def roots(self):
        with self.lock:
            return [r[0] for r in self.db.execute('SELECT path FROM roots ORDER BY path')]

    @property
    def used(self):
        return self.store.used

    def options(self):
        return {'budget': self.settings.get('budget', MAX_STORE),
                'max_file': self.settings.get('max_file', MAX_FILE),
                'retention_days': self.settings.get('retention_days', 30),
                'inventories': self.settings.get('inventories', False)}

    def configure(self, values):
        allowed = {'budget': (64 * 1024**2, 1024**4), 'max_file': (1024**2, 16 * 1024**3), 'retention_days': (1, 3650)}
        clean = {}
        for key, value in values.items():
            if key not in allowed:
                raise ValueError('Unknown storage setting')
            number = int(value)
            if not allowed[key][0] <= number <= allowed[key][1]:
                raise ValueError('Storage setting is outside the supported range')
            clean[key] = number
        with self.lock, self.db:
            for key, value in clean.items():
                self.settings[key] = value
                self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, json.dumps(value)))
        return self.options()

    def set_coverage(self, path, status, detail=''):
        with self.lock, self.db:
            self.db.execute('INSERT OR REPLACE INTO coverage VALUES (?,?,?,?)', (str(path), status, detail, time.time()))

    def capture(self, path, info, previous):
        if previous and previous.get('blob') and self.store.has(previous['blob']) and all(previous.get(k) == info.get(k) for k in ('inode', 'size', 'mtime', 'ctime')):
            return {**info, 'blob': previous['blob'], 'reason': ''}
        try:
            options = self.options()
            if info['size'] > options['max_file']:
                raise OSError('Above the configured file-size recovery limit')
            key = self.store.capture(path, info, options['max_file'], options['budget'])
            return {**info, 'blob': key, 'reason': ''}
        except (OSError, ValueError) as e:
            self.metrics['capture_failures'] += 1
            self.warning = str(e)
            return {**info, 'blob': None, 'reason': str(e)}

    def excluded(self, path):
        return path.name in EXCLUDED or path.name.startswith(('.controlz-', '.env.'))

    def scan(self, root, old):
        result = {}
        if any(p.is_symlink() for p in [root, *root.parents]):
            raise OSError('A monitored path has become a symbolic link')
        def walk(folder):
            with os.scandir(folder) as entries:
                for e in entries:
                    path = Path(e.path)
                    if self.excluded(path) or inside(path, self.home) or e.is_symlink():
                        continue
                    s = e.stat(follow_symlinks=False)
                    info = {'path': str(path), 'inode': s.st_ino, 'device': s.st_dev,
                            'size': s.st_size, 'mtime': s.st_mtime_ns, 'ctime': s.st_ctime_ns,
                            'mode': stat.S_IMODE(s.st_mode), 'dir': stat.S_ISDIR(s.st_mode)}
                    if info['dir']:
                        result[str(path)] = info
                        walk(path)
                    elif stat.S_ISREG(s.st_mode):
                        result[str(path)] = self.capture(path, info, old.get(str(path)))
        walk(root)
        return result

    def add_root(self, path):
        root = Path(path).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError('Choose a folder')
        if inside(self.home, root) or inside(root, self.home):
            raise ValueError('Choose a folder outside ControlZ’s private storage')
        with self.lock:
            if any(inside(root, Path(r)) or inside(Path(r), root) for r in self.roots()):
                raise ValueError('This folder overlaps an existing watched folder')
            self.progress[str(root)] = {'status': 'indexing', 'detail': 'Capturing the first recovery versions'}
            try:
                state = self.scan(root, {})
            except (OSError, ValueError) as e:
                self.set_coverage(root, 'inaccessible', str(e))
                raise
            finally:
                self.progress.pop(str(root), None)
            self.db.execute('INSERT INTO roots VALUES (?,?)', (str(root), json.dumps(state)))
            identity = [root.stat().st_dev, root.stat().st_ino]
            self.settings['root:' + str(root)] = identity
            self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('root:' + str(root), json.dumps(identity)))
            self.db.commit()
            self.update_coverage(str(root), state)
        return str(root)

    def remove_root(self, root):
        with self.lock:
            self.db.execute('DELETE FROM roots WHERE path=?', (root,))
            self.db.execute('DELETE FROM coverage WHERE path=?', (root,))
            self.db.commit()

    def update_coverage(self, root, state):
        files = [v for v in state.values() if not v['dir']]
        gaps = [v for v in files if not v.get('blob')]
        self.set_coverage(root, 'partial' if gaps else 'protected', f'{len(files) - len(gaps)} of {len(files)} eligible files captured' + (f'; {len(gaps)} recovery gaps' if gaps else ''))

    def scan_changes(self, root, old, paths):
        """Reconcile affected directory subtrees; fall back to the root for coarse events."""
        root_path = Path(root)
        if not root_path.is_dir() or any(p.is_symlink() for p in [root_path, *root_path.parents]):
            raise OSError('The watched root is unavailable or has become a symbolic link')
        scopes = set()
        for raw in paths:
            path = Path(raw)
            if not inside(path, root_path):
                continue
            # The parent owns the directory entry, so deletion and rename stay visible.
            scope = path.parent if path != root_path else root_path
            while scope != root_path and not scope.is_dir():
                scope = scope.parent
            scopes.add(scope)
        scopes = {p for p in scopes if not any(q != p and inside(p, q) for q in scopes)}
        if root_path in scopes or not scopes or len(scopes) > 64:
            return self.scan(root_path, old)
        new = dict(old)
        for scope in scopes:
            snapshot = self.scan(scope, old)
            for key in list(new):
                if Path(key) != scope and inside(Path(key), scope):
                    del new[key]
            new.update(snapshot)
        return new

    def reconcile(self, root, paths=None):
        with self.lock:
            if self.paused:
                return
            row = self.db.execute('SELECT state FROM roots WHERE path=?', (root,)).fetchone()
            if not row:
                return
            old = {p: v for p, v in json.loads(row[0]).items()
                   if not any(part in EXCLUDED or part.startswith(('.controlz-', '.env.'))
                              for part in Path(p).relative_to(root).parts)}
            started = time.monotonic()
            try:
                root_stat = Path(root).stat()
                identity = self.settings.get('root:' + root)
                if identity and identity != [root_stat.st_dev, root_stat.st_ino]:
                    raise OSError('The watched folder was replaced or a different volume is mounted. Re-enroll it after review.')
                new = self.scan_changes(root, old, paths) if paths else self.scan(Path(root), old)
            except OSError as e:
                self.warning = f'Cannot read {root}: {e}. Previous history is preserved.'
                self.set_coverage(root, 'inaccessible', str(e))
                return
            changes = self.diff(old, new)
            with self.db:
                if not identity:
                    identity = [root_stat.st_dev, root_stat.st_ino]
                    self.settings['root:' + root] = identity
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('root:' + root, json.dumps(identity)))
                self.record_changes(changes, root)
                self.db.execute('UPDATE roots SET state=? WHERE path=?', (json.dumps(new), root))
            self.update_coverage(root, new)
            elapsed = time.monotonic() - started
            self.metrics['scans'] += 1
            self.metrics['last_scan_seconds'] = round(elapsed, 4)
            self.metrics['scan_seconds'] += elapsed

    def record_changes(self, changes, root, source='files'):
        groups = {}
        now = time.time()
        for kind, before, after in changes:
            action_id = groups.setdefault(kind, uuid.uuid4().hex)
            self.db.execute('INSERT INTO events(id,time,root,kind,before,after,done,result,action_id,source,expired) VALUES (?,?,?,?,?,?,0,NULL,?,?,0)',
                            (uuid.uuid4().hex, now, str(root), kind, json.dumps(before), json.dumps(after), action_id, source))
        self.metrics['events_recorded'] += len(changes)

    def diff(self, old, new):
        changes = []
        gone, added = set(old) - set(new), set(new) - set(old)
        by_inode = {}
        for p in added:
            i = new[p]
            by_inode.setdefault((i['device'], i['inode'], i['dir']), []).append(p)
        moved = []
        for p in sorted(gone, key=lambda x: (len(Path(x).parts), x)):
            if any(inside(Path(p), Path(a)) for a, b in moved):
                continue
            a = old[p]
            options = by_inode.get((a['device'], a['inode'], a['dir']), [])
            if len(options) != 1:
                continue
            q = options[0]
            if q not in added:
                continue
            b = new[q]
            # Inode reuse is possible: require identical captured contents for file moves.
            if not a['dir'] and (not a.get('blob') or a.get('blob') != b.get('blob')):
                continue
            if a['dir']:
                a = {**a, 'tree': {str(Path(k).relative_to(p)): v for k, v in old.items() if k != p and inside(Path(k), Path(p))}}
                b = {**b, 'tree': {str(Path(k).relative_to(q)): v for k, v in new.items() if k != q and inside(Path(k), Path(q))}}
                def comparable(tree):
                    return {k: (v['dir'], v.get('blob')) for k, v in tree.items()}
                if comparable(a['tree']) != comparable(b['tree']):
                    continue
                try:
                    b['signature'] = tree_signature(Path(q))
                except OSError:
                    continue
            changes.append(('renamed' if Path(p).parent == Path(q).parent else 'moved', a, b))
            moved.append((p, q))
        for p, q in moved:
            gone = {k for k in gone if not inside(Path(k), Path(p))}
            added = {k for k in added if not inside(Path(k), Path(q))}
        for p in sorted(gone):
            changes.append(('deleted', old[p], None))
        for p in sorted(added):
            changes.append(('created', None, new[p]))
        for p in sorted(set(old) & set(new)):
            a, b = old[p], new[p]
            if a['dir'] != b['dir']:
                changes.extend([('deleted', a, None), ('created', None, b)])
            elif not a['dir'] and (a.get('blob') != b.get('blob') or (not b.get('blob') and (a['mtime'], a['size']) != (b['mtime'], b['size']))):
                changes.append(('modified', a, b))
        return changes

    def decode_event(self, r, detailed=True):
        e = dict(id=r[0], time=r[1], root=r[2], kind=r[3], before=json.loads(r[4]),
                 after=json.loads(r[5]), done=bool(r[6]), result=r[7], action_id=r[8] or r[0], source=r[9] or 'files', expired=bool(r[10]))
        if not detailed:
            for side in ('before', 'after'):
                if e[side]:
                    e[side].pop('tree', None)
        a = e['before'] or {}
        e['recoverable'] = not e['done'] and not e['expired'] and e['kind'] in ('deleted', 'modified', 'moved', 'renamed') and (a.get('dir') or self.store.has(a.get('blob')))
        return e

    def events(self, limit=5000):
        with self.lock:
            return [self.decode_event(r, detailed=False) for r in self.db.execute('SELECT * FROM events ORDER BY time DESC, rowid DESC LIMIT ?', (limit,))]

    def event(self, event_id):
        with self.lock:
            row = self.db.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()
            if not row:
                raise ValueError('History item not found')
            return self.decode_event(row)

    def validate_path(self, path, root):
        p, r = Path(path), Path(root)
        if not inside(p, r) or p == r:
            raise ValueError('Recovery path is outside its watched folder')
        # Refuse symlinks in every ancestor, including the selected root.
        for ancestor in [p, *p.parents]:
            if ancestor.is_symlink():
                raise ValueError('Recovery blocked: a path is now a symbolic link')
        if not r.is_dir():
            raise ValueError('The watched folder is unavailable')
        identity = self.settings.get('root:' + str(r))
        if identity and identity != [r.stat().st_dev, r.stat().st_ino]:
            raise ValueError('The watched root has been replaced; recovery is blocked')

    def plan(self, event_id):
        with self.lock:
            e = self.event(event_id)
            if e['done']:
                raise ValueError('This action has already been recovered')
            if e['expired']:
                raise ValueError('This recovery version has expired under your retention policy')
            a, b, kind = e['before'], e['after'], e['kind']
            if kind not in ('created', 'deleted', 'modified', 'moved', 'renamed'):
                raise ValueError('This system activity is history only; automatic reversal is unsupported')
            if kind == 'created':
                raise ValueError('New files are recorded only; ControlZ never deletes them automatically')
            target = Path(a['path'])
            self.validate_path(target, e['root'])
            if kind in ('moved', 'renamed'):
                source = Path(b['path'])
                self.validate_path(source, e['root'])
                if not source.exists():
                    raise ValueError('The moved item is no longer at its recorded location')
                if os.path.lexists(target):
                    raise ValueError('Conflict: the original location is occupied. Nothing will be overwritten.')
                current = source.stat()
                if (current.st_ino, current.st_dev) != (b['inode'], b['device']):
                    raise ValueError('The item at this location has been replaced')
                if a['dir']:
                    if tree_signature(source) != b.get('signature'):
                        raise ValueError('Folder contents have changed since this move; automatic reversal is blocked')
                    for rel, expected in b['tree'].items():
                        current_path = source / rel
                        if expected['dir']:
                            if not current_path.is_dir():
                                raise ValueError('Folder contents changed')
                        elif not expected.get('blob') or digest(current_path) != expected['blob']:
                            raise ValueError('Folder contents changed')
                elif not b.get('blob') or digest(source) != b['blob']:
                    raise ValueError('File contents have changed since this move')
                operation = 'move'
                explanation = 'Move this item back to its original location. Existing files are never replaced.'
            else:
                source = None
                if kind == 'modified':
                    target = target.with_name(target.stem + ' (recovered ' + e['id'][:6] + ')' + target.suffix)
                if os.path.lexists(target):
                    raise ValueError('Conflict: the restore location is occupied. Nothing will be overwritten.')
                if not a['dir']:
                    blob = a.get('blob')
                    if not self.store.has(blob):
                        raise ValueError(a.get('reason') or 'No previous recovery copy exists')
                    self.store.verify(blob)
                    source = blob
                operation = 'mkdir' if a['dir'] else 'restore'
                explanation = ('Restore the previous contents as a separate file beside the current version.' if kind == 'modified' else
                               'Restore this empty folder. Recover deleted files separately from their timeline entries.' if a['dir'] else
                               'Restore the saved file contents to the original location.')
            return {'id': event_id, 'operation': operation, 'source': str(source) if source else None,
                    'target': str(target), 'explanation': explanation,
                    'note': 'File contents and basic permissions are restored. Extended attributes, ACLs and resource forks are not backed up.' if operation == 'restore' else '',
                    'mode': a['mode'] & 0o777}

    def recover(self, event_id):
        from .recovery import Recovery
        recovery = Recovery(self)
        session = recovery.preview([event_id])
        result = recovery.execute(session['id'])
        if result['status'] != 'complete':
            raise ValueError(result.get('error', 'Recovery needs attention'))
        return result['steps'][0]['plan']['target']

    def maintenance(self):
        """Expire historical recovery payloads; pin baselines and unfinished jobs."""
        with self.lock:
            cutoff = time.time() - self.options()['retention_days'] * 86400
            for sid, data in self.db.execute("SELECT id,data FROM sessions WHERE status='preview' AND created < ?", (time.time()-86400,)).fetchall():
                session = json.loads(data)
                session['status'] = 'cancelled'
                with self.db:
                    self.db.execute("UPDATE sessions SET status='cancelled',data=? WHERE id=?", (json.dumps(session), sid))
            protected_ids = set()
            for (data,) in self.db.execute("SELECT data FROM sessions WHERE status != 'complete' AND status != 'cancelled'"):
                protected_ids.update(step['event_id'] for step in json.loads(data)['steps'])
            with self.db:
                for event_id, in self.db.execute('SELECT id FROM events WHERE time < ? AND expired=0', (cutoff,)).fetchall():
                    if event_id not in protected_ids:
                        self.db.execute('UPDATE events SET expired=1 WHERE id=?', (event_id,))
            live = set()
            def collect(value):
                if isinstance(value, dict):
                    if value.get('blob'):
                        live.add(value['blob'])
                    for v in value.values():
                        collect(v)
                elif isinstance(value, list):
                    for v in value:
                        collect(v)
            for state, in self.db.execute('SELECT state FROM roots'):
                collect(json.loads(state))
            for data, in self.db.execute('SELECT data FROM inventories'):
                collect(json.loads(data))
            for before, after in self.db.execute('SELECT before,after FROM events WHERE expired=0'):
                collect(json.loads(before)); collect(json.loads(after))
            freed = self.store.prune(live)
            return {'freed': freed, 'storage': self.used}

    def integrity_audit(self):
        with self.lock:
            checked, failures = 0, []
            for p in self.blobs.iterdir():
                if p.is_file() and len(p.name) == 64:
                    try:
                        self.store.verify(p.name)
                        checked += 1
                    except (OSError, ValueError) as e:
                        failures.append({'version': p.name, 'error': str(e)})
            result = {'checked': checked, 'failures': failures, 'time': time.time()}
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('last_audit', json.dumps(result)))
            self.settings['last_audit'] = result
            return result

    def state(self):
        from .intelligence import summarize
        with self.lock:
            events = self.events()
            coverage = [dict(path=r[0], status=r[1], detail=r[2], updated=r[3]) for r in self.db.execute('SELECT * FROM coverage ORDER BY path')]
            gaps = []
            for root, raw in self.db.execute('SELECT path,state FROM roots'):
                for item in json.loads(raw).values():
                    if not item['dir'] and not item.get('blob'):
                        gaps.append({'path': item['path'], 'reason': item.get('reason', 'No recovery copy')})
                        if len(gaps) >= 100:
                            break
            return {'roots': self.roots(), 'events': events, 'paused': self.paused,
                    'warning': self.warning, 'storage': self.used, 'limit': self.options()['budget'],
                    'settings': self.options(), 'coverage': coverage, 'progress': self.progress.copy(),
                    'gaps': gaps[:100], 'metrics': dict(self.metrics), 'last_audit': self.settings.get('last_audit'),
                    'sessions': [json.loads(r[0]) for r in self.db.execute("SELECT data FROM sessions WHERE status IN ('running','interrupted','blocked') ORDER BY created DESC")],
                    'actions': summarize(events),
                    'total_events': self.db.execute('SELECT count(*) FROM events').fetchone()[0]}
