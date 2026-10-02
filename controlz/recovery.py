"""Durable action recovery. Every file publication is atomic and no-clobber.

A persisted inode plus digest proves whether an interrupted publication was ours.
Uncertain states stop for review; they are never treated as successful by guesswork.
"""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import stat
import time
import uuid

from .core import digest


def parent_fd(path, create=False):
    """Anchor every ancestor without following symlinks, even during races."""
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('Recovery requires an absolute path')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parent.parts[1:]:
            if part in ('.', '..'):
                raise ValueError('Invalid recovery path')
            if create:
                try:
                    os.mkdir(part, mode=0o755, dir_fd=fd)
                except FileExistsError:
                    pass
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def fingerprint(path):
    fd = parent_fd(path)
    try:
        f = os.open(Path(path).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            st = os.fstat(f)
            if not stat.S_ISREG(st.st_mode):
                raise ValueError('Only regular files can be explicitly replaced')
            h = hashlib.sha256()
            while data := os.read(f, 1024 * 1024):
                h.update(data)
            after = os.fstat(f)
            if (st.st_size, st.st_mtime_ns, st.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError('The file is changing; wait before recovery')
            return {'inode': st.st_ino, 'device': st.st_dev, 'hash': h.hexdigest(), 'mode': stat.S_IMODE(st.st_mode)}
        finally:
            os.close(f)
    finally:
        os.close(fd)


def move_no_replace(source, target):
    src, dst = parent_fd(source), parent_fd(target, create=True)
    try:
        fn = ctypes.CDLL(None, use_errno=True).renameatx_np
        fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        if fn(src, os.fsencode(Path(source).name), dst, os.fsencode(Path(target).name), 4):
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), str(target))
        os.fsync(src); os.fsync(dst)
    finally:
        os.close(src); os.close(dst)


class Recovery:
    def __init__(self, history, reconcile=True):
        self.h = history
        self.reconcile_after = reconcile

    def save(self, session):
        with self.h.db:
            self.h.db.execute('INSERT OR REPLACE INTO sessions VALUES (?,?,?,?)',
                             (session['id'], session['created'], session['status'], json.dumps(session)))

    def load(self, session_id):
        row = self.h.db.execute('SELECT data FROM sessions WHERE id=?', (session_id,)).fetchone()
        if not row:
            raise ValueError('Recovery plan not found')
        return json.loads(row[0])

    def checkpoint(self, stage, session, step):
        """Failure-injection seam for real interruption tests."""

    def make_plan(self, event_id, replace, session_id):
        e = self.h.event(event_id)
        if replace and e['kind'] in ('deleted', 'modified') and not e['before']['dir']:
            if e['done'] or e['expired']:
                raise ValueError('This action has already been recovered or its version expired')
            a = e['before']
            self.h.validate_path(a['path'], e['root'])
            self.h.store.verify(a.get('blob'))
            plan = {'id': event_id, 'operation': 'restore', 'source': a['blob'], 'target': a['path'],
                    'mode': a['mode'] & 0o777, 'explanation': 'Restore the saved version at its original path.',
                    'note': 'Any current file is moved to the listed preserved copy first.'}
            target = Path(plan['target'])
            if os.path.lexists(target):
                plan['displaced'] = fingerprint(target)
                plan['backup'] = str(target.with_name(target.name + ' (preserved ' + session_id[:8] + ')'))
                if os.path.lexists(plan['backup']):
                    raise ValueError('Preservation destination is already occupied')
            return plan
        return self.h.plan(event_id)

    def preview(self, event_ids, replace=False):
        with self.h.lock:
            if not event_ids or len(event_ids) > 20000:
                raise ValueError('Select between 1 and 20,000 history items')
            session = {'id': uuid.uuid4().hex, 'created': time.time(), 'status': 'preview', 'replace': bool(replace), 'steps': [], 'error': ''}
            seen = set()
            for event_id in dict.fromkeys(event_ids):
                plan = self.make_plan(event_id, replace, session['id'])
                if plan['target'] in seen:
                    raise ValueError('The selection includes multiple versions of one destination. Restore a single action at a time.')
                seen.add(plan['target'])
                session['steps'].append({'event_id': event_id, 'plan': plan, 'status': 'pending'})
            session['steps'].sort(key=lambda x: (x['plan']['operation'] != 'mkdir', len(Path(x['plan']['target']).parts)))
            session['bytes'] = sum((self.h.event(s['event_id'])['before'] or {}).get('size', 0) for s in session['steps'] if s['plan']['operation'] == 'restore')
            self.save(session)
            return session

    def preview_action(self, action_id, replace=False):
        with self.h.lock:
            ids = [r[0] for r in self.h.db.execute('SELECT id FROM events WHERE (action_id=? OR (action_id IS NULL AND id=?)) AND done=0 ORDER BY rowid', (action_id, action_id))]
            return self.preview(ids, replace)

    def _published(self, step):
        proof = step.get('proof')
        if not proof:
            return False
        target = Path(step['plan']['target'])
        if target.is_symlink() or not target.exists():
            return False
        if any(p.is_symlink() for p in target.parents):
            return False
        st = target.stat()
        if (st.st_ino, st.st_dev) != (proof['inode'], proof['device']):
            return False
        if step['plan']['operation'] == 'restore':
            return fingerprint(target)['hash'] == step['plan']['source']
        if step['plan']['operation'] == 'move':
            if Path(step['plan']['source']).exists():
                return False
            if not stat.S_ISDIR(st.st_mode):
                return fingerprint(target)['hash'] == proof['hash']
            from .core import tree_signature
            return tree_signature(target) == proof['signature']
        return stat.S_ISDIR(st.st_mode)

    def _commit_step(self, session, step):
        step['status'] = 'complete'
        with self.h.db:
            self.h.db.execute('UPDATE events SET done=1,result=? WHERE id=?', (step['plan']['target'], step['event_id']))
            self.h.db.execute('UPDATE sessions SET data=? WHERE id=?', (json.dumps(session), session['id']))

    def _apply(self, session, step):
        p, h = step['plan'], self.h
        e = h.event(step['event_id'])
        h.validate_path(p['target'], e['root'])
        if p.get('backup'):
            if not step.get('preserved'):
                if os.path.lexists(p['backup']):
                    # Recover a crash after the preservation rename but before its journal update.
                    if not os.path.lexists(p['target']) and fingerprint(p['backup']) == p['displaced']:
                        step['preserved'] = True
                        self.save(session)
                    else:
                        raise ValueError('Preservation conflict; the current file was not touched')
                else:
                    if fingerprint(p['target']) != p['displaced']:
                        raise ValueError('Current file changed since the preview. Review a new plan.')
                    move_no_replace(p['target'], p['backup'])
                    step['preserved'] = True
                    self.save(session)
                    self.checkpoint('preserved', session, step)
            elif not Path(p['backup']).is_file() or fingerprint(p['backup']) != p['displaced']:
                raise ValueError('The preserved copy has changed; recovery needs review')
        # Reuse a fully staged item after a crash, but only with persisted proof.
        staging = step.get('staging')
        if staging and os.path.lexists(staging) and p['operation'] in ('restore', 'mkdir'):
            st = Path(staging).lstat()
            proof = step.get('proof', {})
            if (st.st_ino, st.st_dev) != (proof.get('inode'), proof.get('device')) or stat.S_ISLNK(st.st_mode):
                raise ValueError('Staged recovery data was replaced; review is required')
            if p['operation'] == 'restore':
                if fingerprint(staging)['hash'] != p['source']:
                    raise ValueError('Staged recovery contents failed verification')
            elif not stat.S_ISDIR(st.st_mode) or any(Path(staging).iterdir()):
                raise ValueError('Staged recovery folder changed')
            move_no_replace(staging, p['target'])
            self.checkpoint('published', session, step)
            self._commit_step(session, step)
            return
        if p['operation'] == 'move':
            fresh = h.plan(step['event_id'])
            if fresh['source'] != p['source'] or fresh['target'] != p['target']:
                raise ValueError('Move plan changed')
            st = Path(p['source']).stat()
            step['proof'] = {'inode': st.st_ino, 'device': st.st_dev}
            if stat.S_ISDIR(st.st_mode):
                from .core import tree_signature
                step['proof']['signature'] = tree_signature(Path(p['source']))
            else:
                step['proof']['hash'] = fingerprint(p['source'])['hash']
            self.save(session)
            move_no_replace(p['source'], p['target'])
        else:
            fd = parent_fd(p['target'], create=True)
            temp = '.controlz-stage-' + uuid.uuid4().hex
            try:
                if p['operation'] == 'mkdir':
                    os.mkdir(temp, mode=0o700, dir_fd=fd)
                    st = os.stat(temp, dir_fd=fd, follow_symlinks=False)
                    step['proof'] = {'inode': st.st_ino, 'device': st.st_dev}
                    step['staging'] = str(Path(p['target']).parent / temp)
                    self.save(session)
                    self.checkpoint('staged', session, step)
                    move_no_replace(step['staging'], p['target'])
                else:
                    h.store.verify(p['source'])
                    f = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    with os.fdopen(f, 'wb') as out:
                        for data in h.store.read(p['source']):
                            out.write(data)
                        out.flush()
                        os.fchmod(out.fileno(), p['mode'])
                        os.fsync(out.fileno())
                        st = os.fstat(out.fileno())
                    step['proof'] = {'inode': st.st_ino, 'device': st.st_dev}
                    step['staging'] = str(Path(p['target']).parent / temp)
                    self.save(session)
                    self.checkpoint('staged', session, step)
                    os.link(temp, Path(p['target']).name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                    os.fsync(fd)
                    os.unlink(temp, dir_fd=fd)
            finally:
                os.close(fd)
        self.checkpoint('published', session, step)
        self._commit_step(session, step)
        self.checkpoint('committed', session, step)

    def execute(self, session_id):
        with self.h.lock:
            s = self.load(session_id)
            if s['status'] == 'complete':
                return s
            if s['status'] == 'cancelled':
                raise ValueError('This recovery plan was cancelled')
            try:
                # Validate the entire untouched plan before the first filesystem change.
                if s['status'] == 'preview':
                    for step in s['steps']:
                        fresh = self.make_plan(step['event_id'], s['replace'], s['id'])
                        if fresh != step['plan']:
                            raise ValueError('A destination changed since preview. Nothing was restored; review a new plan.')
                s['status'], s['error'] = 'running', ''
                self.save(s)
                for step in s['steps']:
                    if step['status'] == 'complete':
                        continue
                    if self._published(step):
                        self._commit_step(s, step)
                        continue
                    if self.h.event(step['event_id'])['done']:
                        raise ValueError('This item was recovered by a different operation')
                    self._apply(s, step)
                for step in reversed(s['steps']):
                    if step['plan']['operation'] == 'mkdir':
                        target = Path(step['plan']['target'])
                        if not self._published(step):
                            raise ValueError('A restored folder changed identity before permissions were finalized')
                        fd = parent_fd(target)
                        try:
                            directory = os.open(target.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                            try:
                                os.fchmod(directory, step['plan']['mode'])
                                os.fsync(directory)
                            finally:
                                os.close(directory)
                        finally:
                            os.close(fd)
                s['status'] = 'complete'
                self.save(s)
            except Exception as e:
                s['status'], s['error'] = 'blocked', str(e)
                self.save(s)
            if self.reconcile_after:
                for root in {self.h.event(x['event_id'])['root'] for x in s['steps']}:
                    self.h.reconcile(root)
            return s

    def cancel(self, session_id):
        with self.h.lock:
            s = self.load(session_id)
            if s['status'] == 'complete':
                raise ValueError('Completed recovery cannot be cancelled')
            s['status'] = 'cancelled'
            self.save(s)
            return s
