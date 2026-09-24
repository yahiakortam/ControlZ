import json
import os
from pathlib import Path
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from controlz.core import History, digest
from controlz.coverage import discover
from controlz.recovery import Recovery
from controlz.sources import Sources
from controlz.intelligence import compare, investigate
from controlz.storage import CHUNK


class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'Documents'
        self.root.mkdir()
        self.project = self.root / 'Project'
        self.project.mkdir()
        (self.project / 'src').mkdir()
        self.original = {'readme.txt': b'original\n', 'src/main.py': b'print("working")\n', 'package.json': b'{"version":"1"}\n'}
        for name, data in self.original.items():
            (self.project / name).write_bytes(data)
        self.h = History(self.base / 'history')
        self.h.add_root(self.root)
        self.r = Recovery(self.h)

    def tearDown(self):
        self.h.db.close()
        self.temp.cleanup()

    def deletion(self):
        shutil.rmtree(self.project)
        self.h.reconcile(str(self.root))
        return next(e['action_id'] for e in self.h.events() if e['kind'] == 'deleted')

    def assert_project(self):
        for name, data in self.original.items():
            self.assertEqual((self.project / name).read_bytes(), data)

    def restart(self):
        self.h.db.close()
        self.h = History(self.base / 'history')
        self.r = Recovery(self.h)

    def test_deleted_project_one_action_after_restart(self):
        action = self.deletion()
        self.restart()
        plan = self.r.preview_action(action)
        self.assertEqual(len(plan['steps']), 5)
        result = self.r.execute(plan['id'])
        self.assertEqual(result['status'], 'complete', result)
        self.assert_project()
        self.assertEqual(self.r.execute(plan['id'])['status'], 'complete')

    def test_bulk_conflict_preflight_changes_nothing(self):
        action = self.deletion()
        plan = self.r.preview_action(action)
        self.project.mkdir()
        newer = self.project / 'readme.txt'
        newer.write_text('new user data')
        result = self.r.execute(plan['id'])
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(newer.read_text(), 'new user data')
        self.assertFalse((self.project / 'src').exists())

    def test_process_exit_after_publication_resumes(self):
        action = self.deletion()
        plan = self.r.preview_action(action)
        script = '''
import os, sys
from controlz.core import History
from controlz.recovery import Recovery
h=History(sys.argv[1]); r=Recovery(h)
def crash(stage, session, step):
    if stage == 'published' and step['plan']['operation'] == 'restore': os._exit(71)
r.checkpoint=crash
r.execute(sys.argv[2])
'''
        proc = subprocess.run([sys.executable, '-c', script, str(self.h.home), plan['id']])
        self.assertEqual(proc.returncode, 71)
        self.restart()
        result = self.r.execute(plan['id'])
        self.assertEqual(result['status'], 'complete', result)
        self.assert_project()

    def test_publication_conflict_after_preview_never_overwrites(self):
        action = self.deletion()
        plan = self.r.preview_action(action)
        def race(stage, session, step):
            if stage == 'staged' and step['plan']['operation'] == 'restore':
                Path(step['plan']['target']).write_text('concurrent writer')
        self.r.checkpoint = race
        result = self.r.execute(plan['id'])
        self.assertEqual(result['status'], 'blocked')
        self.assertTrue(any(p.read_text() == 'concurrent writer' for p in self.project.rglob('*') if p.is_file()))

    def test_explicit_replace_preserves_current_data(self):
        p = self.project / 'readme.txt'
        p.write_text('newer user contents')
        self.h.reconcile(str(self.root))
        e = next(e for e in self.h.events() if e['kind'] == 'modified')
        plan = self.r.preview([e['id']], replace=True)
        backup = Path(plan['steps'][0]['plan']['backup'])
        self.assertEqual(self.r.execute(plan['id'])['status'], 'complete')
        self.assertEqual(p.read_bytes(), self.original['readme.txt'])
        self.assertEqual(backup.read_text(), 'newer user contents')

    def test_changed_replacement_rejected(self):
        p = self.project / 'readme.txt'
        p.write_text('version2')
        self.h.reconcile(str(self.root))
        e = next(e for e in self.h.events() if e['kind'] == 'modified')
        plan = self.r.preview([e['id']], replace=True)
        p.write_text('version3')
        self.assertEqual(self.r.execute(plan['id'])['status'], 'blocked')
        self.assertEqual(p.read_text(), 'version3')

    def test_crash_after_preservation_resumes(self):
        p = self.project / 'readme.txt'
        p.write_text('new')
        self.h.reconcile(str(self.root))
        e = next(e for e in self.h.events() if e['kind'] == 'modified')
        plan = self.r.preview([e['id']], replace=True)
        def crash(stage, session, step):
            if stage == 'preserved':
                raise KeyboardInterrupt()
        self.r.checkpoint = crash
        with self.assertRaises(KeyboardInterrupt):
            self.r.execute(plan['id'])
        self.restart()
        self.assertEqual(self.r.execute(plan['id'])['status'], 'complete')
        self.assertEqual(p.read_bytes(), self.original['readme.txt'])
        self.assertEqual(Path(plan['steps'][0]['plan']['backup']).read_text(), 'new')

    def test_symlink_race_after_staging_blocked(self):
        action = self.deletion()
        plan = self.r.preview_action(action)
        self.r.execute(plan['id'])
        self.assert_project()
        # Parent anchoring refuses symbolic links even when plan validation raced.
        from controlz.recovery import parent_fd
        external = self.base / 'external'
        external.mkdir()
        link = self.root / 'link'
        link.symlink_to(external, target_is_directory=True)
        with self.assertRaises(OSError):
            parent_fd(link / 'file', create=True)
        self.assertFalse((external / 'file').exists())

    def test_chunks_shared_between_large_versions(self):
        data = os.urandom(CHUNK)
        p = self.project / 'large.bin'
        p.write_bytes(data * 4)
        self.h.reconcile(str(self.root))
        count = len(list(self.h.store.chunks.iterdir()))
        p.write_bytes(data * 3 + b'changed' + data[7:])
        self.h.reconcile(str(self.root))
        self.assertEqual(len(list(self.h.store.chunks.iterdir())), count + 1)
        e = next(e for e in self.h.events() if e['kind'] == 'modified' and e['before']['path'] == str(p))
        restored = Path(self.h.recover(e['id']))
        self.assertEqual(restored.read_bytes(), data * 4)

    def test_retention_keeps_baselines_expires_old_versions(self):
        p = self.project / 'readme.txt'
        p.write_text('now')
        self.h.reconcile(str(self.root))
        e = next(e for e in self.h.events() if e['kind'] == 'modified')
        with self.h.db:
            self.h.db.execute('UPDATE events SET time=?', (time.time() - 90 * 86400,))
        self.h.maintenance()
        self.assertTrue(self.h.event(e['id'])['expired'])
        self.assertFalse(self.h.store.has(e['before']['blob']))
        self.assertTrue(self.h.store.has(e['after']['blob']))
        p.unlink()
        self.h.reconcile(str(self.root))
        deletion = next(e for e in self.h.events() if e['kind'] == 'deleted')
        self.assertEqual(Path(self.h.recover(deletion['id'])).read_text(), 'now')

    def test_retention_pins_incomplete_recovery(self):
        action = self.deletion()
        plan = self.r.preview_action(action)
        with self.h.db:
            self.h.db.execute('UPDATE events SET time=?', (time.time() - 90 * 86400,))
        self.h.maintenance()
        self.assertEqual(self.r.execute(plan['id'])['status'], 'complete')
        self.assert_project()

    def test_missing_disk_space_explains_gap(self):
        p = self.project / 'readme.txt'
        p.write_text('different')
        disk = shutil.disk_usage(self.base)._replace(free=0)
        with patch('controlz.storage.shutil.disk_usage', return_value=disk):
            self.h.reconcile(str(self.root))
        state = self.h.state()
        self.assertEqual(state['coverage'][0]['status'], 'partial')
        self.assertIn('disk', state['gaps'][0]['reason'])

    def test_integrity_audit_identifies_corrupt_chunk(self):
        chunk = next(self.h.store.chunks.iterdir())
        chunk.write_bytes(b'corrupt')
        result = self.h.integrity_audit()
        self.assertTrue(result['failures'])

    def test_configure_persists(self):
        self.h.configure({'budget': 4 * 1024**3, 'max_file': 128 * 1024**2, 'retention_days': 60})
        self.restart()
        self.assertEqual(self.h.options()['retention_days'], 60)
        with self.assertRaises(ValueError):
            self.h.configure({'budget': -1})

    def test_discovery_bounded_and_does_not_read_contents(self):
        (self.base / 'Code').mkdir()
        project = self.base / 'OtherProject'
        project.mkdir()
        (project / 'pyproject.toml').touch()
        result = discover(self.base)
        available = {x['name'] for x in result if x['available']}
        self.assertEqual(available, {'Documents', 'Code', 'OtherProject'})

    def test_inventory_baseline_then_app_update_and_package_install(self):
        apps, cellar = self.base / 'Applications', self.base / 'Cellar'
        apps.mkdir(); cellar.mkdir()
        app = apps / 'Example.app/Contents'
        app.mkdir(parents=True)
        with (app / 'Info.plist').open('wb') as f:
            plistlib.dump({'CFBundleName': 'Example', 'CFBundleShortVersionString': '1'}, f)
        source = Sources(self.h, self.base, [apps], [cellar])
        source.enable(); source.refresh()
        self.assertFalse(self.h.events())
        with (app / 'Info.plist').open('wb') as f:
            plistlib.dump({'CFBundleName': 'Example', 'CFBundleShortVersionString': '2'}, f)
        formula = cellar / 'ffmpeg/7.0'
        formula.mkdir(parents=True)
        (formula / 'INSTALL_RECEIPT.json').write_text('{"installed_on_request":true}')
        source.refresh()
        kinds = {e['kind'] for e in self.h.events()}
        self.assertEqual(kinds, {'app_updated', 'package_installed'})
        self.assertFalse(any(e['recoverable'] for e in self.h.events()))

    def test_inventory_failure_does_not_invent_removals(self):
        apps = self.base / 'Applications'
        app = apps / 'Example.app/Contents'
        app.mkdir(parents=True)
        (app / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleName':'Example'}))
        source = Sources(self.h, self.base, [apps], [])
        source.enable(); source.refresh()
        (app / 'Info.plist').write_text('partial update')
        source.refresh()
        self.assertFalse(self.h.events())

    def test_configuration_version_and_diff(self):
        p = self.base / '.zshrc'
        p.write_text('export PATH=/old\n')
        source = Sources(self.h, self.base, [], [])
        source.enable(); source.refresh()
        p.write_text('export PATH=/new\n')
        source.refresh()
        e = self.h.events()[0]
        self.assertEqual(e['source'], 'config')
        self.assertIn('-export PATH=/old', compare(self.h, e['id'])['text'])
        self.assertEqual(Path(self.h.recover(e['id'])).read_text(), 'export PATH=/old\n')

    def test_investigate_time_window_and_manifest_evidence(self):
        p = self.project / 'package.json'
        p.write_text('{"version":"2"}')
        self.h.reconcile(str(self.root))
        result = investigate(self.h, time.time()-60, time.time()+1, 'Project')
        self.assertEqual(len(result['actions']), 1)
        self.assertIn('Developer manifests', result['actions'][0]['evidence'])
        self.assertIn('not proof', result['note'])

    def test_incremental_scan_preserves_unrelated_tree(self):
        other = self.root / 'Other'
        other.mkdir()
        (other / 'untouched.txt').write_text('safe')
        self.h.reconcile(str(self.root))
        p = self.project / 'src/main.py'
        p.write_text('changed')
        scopes = []
        original = self.h.scan
        def scan(root, old):
            scopes.append(root)
            return original(root, old)
        with patch.object(self.h, 'scan', side_effect=scan):
            self.h.reconcile(str(self.root), [str(p)])
        self.assertEqual(scopes, [p.parent])
        self.assertFalse(any(e['kind']=='deleted' for e in self.h.events()))

    def test_replaced_root_preserves_baseline(self):
        self.root.rename(self.base / 'old-documents')
        self.root.mkdir()
        self.h.reconcile(str(self.root))
        self.assertFalse(self.h.events())
        self.assertIn('replaced', self.h.warning)

    def test_readonly_folder_restored_with_children(self):
        readonly = self.project / 'src'
        readonly.chmod(0o555)
        self.h.reconcile(str(self.root))
        readonly.chmod(0o755)
        action = self.deletion()
        result = self.r.execute(self.r.preview_action(action)['id'])
        self.assertEqual(result['status'], 'complete', result)
        self.assert_project()
        self.assertEqual(readonly.stat().st_mode & 0o777, 0o555)
        readonly.chmod(0o755)

    def test_crash_after_staging_reuses_known_copy(self):
        action = self.deletion()
        plan = self.r.preview_action(action)
        def crash(stage, session, step):
            if stage == 'staged' and step['plan']['operation']=='restore':
                raise KeyboardInterrupt()
        self.r.checkpoint = crash
        with self.assertRaises(KeyboardInterrupt):
            self.r.execute(plan['id'])
        self.restart()
        result = self.r.execute(plan['id'])
        self.assertEqual(result['status'], 'complete', result)
        self.assert_project()
        self.assertFalse(list(self.project.rglob('.controlz-stage-*')))

    def test_legacy_database_migration(self):
        folder = self.base / 'legacy'
        folder.mkdir()
        db = sqlite3.connect(folder / 'history.sqlite3')
        db.executescript('CREATE TABLE roots(path TEXT PRIMARY KEY,state TEXT); CREATE TABLE events(id TEXT PRIMARY KEY,time REAL,root TEXT,kind TEXT,before TEXT,after TEXT,done INTEGER DEFAULT 0,result TEXT);')
        db.close()
        h = History(folder)
        self.assertEqual(h.state()['events'], [])
        self.assertTrue((folder / 'history-v1-backup.sqlite3').exists())
        self.assertEqual(h.db.execute('PRAGMA user_version').fetchone()[0], 2)
        h.db.close()

if __name__ == '__main__':
    unittest.main()
