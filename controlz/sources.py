"""Read-only inventory sources. Never runs brew, installers or user shell code."""
import json
import os
from pathlib import Path
import plistlib
import stat
import time

CONFIG_FILES = ('.zshrc', '.zprofile', '.bashrc', '.bash_profile', '.gitconfig', '.config/git/config', '.config/fish/config.fish')


def apps_inventory(root):
    root = Path(root)
    result = {}
    def visit(folder, depth):
        for p in sorted(folder.iterdir()):
            if p.is_symlink():
                continue
            if p.suffix == '.app' and p.is_dir():
                info = p / 'Contents/Info.plist'
                with info.open('rb') as f:
                    data = plistlib.load(f)
                result[str(p)] = {'path': str(p), 'name': data.get('CFBundleDisplayName', data.get('CFBundleName', p.stem)),
                                  'version': str(data.get('CFBundleShortVersionString', 'unknown')),
                                  'build': str(data.get('CFBundleVersion', 'unknown')),
                                  'bundle_id': data.get('CFBundleIdentifier', 'unknown'), 'dir': True, 'size': 0}
            elif depth and p.is_dir() and not p.name.startswith('.'):
                visit(p, depth - 1)
    visit(root, 1)
    return result


def brew_inventory(cellar):
    result = {}
    for formula in sorted(Path(cellar).iterdir()):
        if not formula.is_dir() or formula.is_symlink() or formula.name.startswith('.'):
            continue
        versions, receipts = [], []
        for version in sorted(formula.iterdir()):
            receipt = version / 'INSTALL_RECEIPT.json'
            if not receipt.is_file() or receipt.is_symlink():
                continue
            with receipt.open() as f:
                data = json.load(f)
            versions.append(version.name)
            receipts.append(bool(data.get('installed_on_request', False)))
        if versions:
            result[formula.name] = {'path': str(formula), 'name': formula.name,
                                    'version': ', '.join(versions), 'dir': True, 'size': 0,
                                    'requested': any(receipts)}
    return result


class Sources:
    def __init__(self, history, home=None, app_roots=None, cellars=None):
        self.h = history
        self.home = Path(home or Path.home()).resolve()
        self.app_roots = [Path(p) for p in (app_roots if app_roots is not None else ['/Applications', self.home / 'Applications'])]
        self.cellars = [Path(p) for p in (cellars if cellars is not None else ['/opt/homebrew/Cellar', '/usr/local/Cellar'])]

    def locations(self):
        return [p for p in self.app_roots + self.cellars + [self.home] if p.is_dir()]

    def relevant(self, path):
        p = Path(path)
        if any(str(p) == str(r) or str(p).startswith(str(r) + '/') for r in self.app_roots + self.cellars):
            return True
        return any(p == self.home / name or str(self.home / name).startswith(str(p) + '/') for name in CONFIG_FILES)

    def enable(self):
        with self.h.lock, self.h.db:
            self.h.settings['inventories'] = True
            self.h.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('inventories', 'true'))

    def _save(self, source, root, new, prefix, config=False):
        row = self.h.db.execute('SELECT data FROM inventories WHERE source=?', (source,)).fetchone()
        old = json.loads(row[0]) if row else None
        changes = []
        if old is not None:
            if config:
                changes = self.h.diff(old, new)
            else:
                for k in set(old) - set(new):
                    changes.append((prefix + '_removed', old[k], None))
                for k in set(new) - set(old):
                    changes.append((prefix + '_installed', None, new[k]))
                for k in set(new) & set(old):
                    if (new[k].get('version'), new[k].get('build')) != (old[k].get('version'), old[k].get('build')):
                        changes.append((prefix + '_updated', old[k], new[k]))
        with self.h.db:
            self.h.record_changes(changes, str(root), 'config' if config else prefix)
            self.h.db.execute('INSERT OR REPLACE INTO inventories VALUES (?,?,?)', (source, json.dumps(new), time.time()))
        count = len(new)
        self.h.set_coverage(source, ('partial' if any(not x.get('blob') for x in new.values()) else 'protected') if config else 'watching',
                            f'{count} configuration {"file" if count == 1 else "files"} captured' if config else f'{count} {"item" if count == 1 else "items"} inventoried · history only')

    def refresh(self):
        if not self.h.options()['inventories'] or self.h.paused:
            return
        with self.h.lock:
            for prefix, roots, scan in [('app', self.app_roots, apps_inventory), ('package', self.cellars, brew_inventory)]:
                for root in roots:
                    source = f'{prefix}:{root}'
                    try:
                        if not root.exists():
                            self.h.set_coverage(source, 'unavailable', 'Location is not present; prior inventory retained')
                            continue
                        self._save(source, root, scan(root), prefix)
                    except (OSError, ValueError, plistlib.InvalidFileException) as e:
                        self.h.set_coverage(source, 'inaccessible', f'Inventory not committed: {e}')
            source = f'config:{self.home}'
            row = self.h.db.execute('SELECT data FROM inventories WHERE source=?', (source,)).fetchone()
            old = json.loads(row[0]) if row else {}
            new = {}
            try:
                for name in CONFIG_FILES:
                    p = self.home / name
                    # A protected folder already owns these events, so avoid duplicate sources.
                    if any(p == Path(r) or Path(r) in p.parents for r in self.h.roots()):
                        continue
                    if p.is_symlink() or any(a.is_symlink() for a in p.parents):
                        continue
                    try:
                        st = p.stat()
                    except FileNotFoundError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    info = {'path': str(p), 'inode': st.st_ino, 'device': st.st_dev, 'size': st.st_size,
                            'mtime': st.st_mtime_ns, 'ctime': st.st_ctime_ns, 'mode': stat.S_IMODE(st.st_mode), 'dir': False}
                    new[str(p)] = self.h.capture(p, info, old.get(str(p)))
                self._save(source, self.home, new, 'config', config=True)
            except (OSError, ValueError) as e:
                self.h.set_coverage(source, 'inaccessible', f'Configuration baseline retained: {e}')
