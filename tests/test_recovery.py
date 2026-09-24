import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from controlz.core import History
from controlz.monitor import Monitor


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / 'work'
        self.root.mkdir()
        self.file = self.root / 'notes.txt'
        self.file.write_text('original contents')
        self.h = History(self.base / 'history')
        self.h.add_root(self.root)

    def tearDown(self):
        self.h.db.close()
        self.temp.cleanup()

    def event(self, kind):
        self.h.reconcile(str(self.root))
        return next(e for e in self.h.events() if e['kind'] == kind)

    def test_deleted_file_survives_restart(self):
        self.file.unlink()
        e = self.event('deleted')
        self.h.db.close()
        self.h = History(self.base / 'history')
        self.h.recover(e['id'])
        self.assertEqual(self.file.read_text(), 'original contents')
        with self.assertRaisesRegex(ValueError, 'already'):
            self.h.recover(e['id'])

    def test_overwrite_restores_beside_current_file(self):
        self.file.write_text('new contents')
        e = self.event('modified')
        path = Path(self.h.recover(e['id']))
        self.assertEqual(path.read_text(), 'original contents')
        self.assertEqual(self.file.read_text(), 'new contents')

    def test_atomic_editor_save(self):
        temp = self.root / '.editor-save'
        temp.write_text('saved by editor')
        os.replace(temp, self.file)
        e = self.event('modified')
        self.assertEqual(Path(self.h.recover(e['id'])).read_text(), 'original contents')

    def test_rename(self):
        target = self.root / 'renamed.txt'
        self.file.rename(target)
        e = self.event('renamed')
        self.h.recover(e['id'])
        self.assertTrue(self.file.exists())
        self.assertFalse(target.exists())

    def test_move_file(self):
        folder = self.root / 'archive'
        folder.mkdir()
        self.h.reconcile(str(self.root))
        self.file.rename(folder / self.file.name)
        self.h.recover(self.event('moved')['id'])
        self.assertTrue(self.file.exists())

    def test_delete_conflict_preserves_new_file(self):
        self.file.unlink()
        e = self.event('deleted')
        self.file.write_text('precious newer work')
        with self.assertRaisesRegex(ValueError, 'Conflict'):
            self.h.recover(e['id'])
        self.assertEqual(self.file.read_text(), 'precious newer work')

    def test_move_conflict(self):
        self.file.rename(self.root / 'renamed.txt')
        e = self.event('renamed')
        self.file.write_text('new')
        with self.assertRaisesRegex(ValueError, 'Conflict'):
            self.h.recover(e['id'])

    def test_changed_move_blocked(self):
        target = self.root / 'renamed.txt'
        self.file.rename(target)
        e = self.event('renamed')
        target.write_text('later edit')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.h.recover(e['id'])

    def folder_move(self):
        folder = self.root / 'project'
        folder.mkdir()
        (folder / 'a.txt').write_text('A')
        (folder / 'node_modules').mkdir()
        (folder / 'node_modules/cache').write_text('excluded')
        self.h.reconcile(str(self.root))
        folder.rename(self.root / 'new-project')
        return self.event('renamed')

    def test_folder_rename(self):
        e = self.folder_move()
        self.assertTrue(e['before']['dir'])
        self.h.recover(e['id'])
        self.assertEqual((self.root / 'project/a.txt').read_text(), 'A')

    def test_folder_rename_with_new_contents_blocked(self):
        e = self.folder_move()
        (self.root / 'new-project/new.txt').write_text('new')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.h.recover(e['id'])

    def test_folder_rename_with_excluded_changes_blocked(self):
        e = self.folder_move()
        (self.root / 'new-project/node_modules/cache').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.h.recover(e['id'])

    def test_symbolic_link_parent_blocked(self):
        folder = self.root / 'folder'
        folder.mkdir()
        item = folder / 'item.txt'
        item.write_text('x')
        self.h.reconcile(str(self.root))
        item.unlink()
        e = self.event('deleted')
        folder.rmdir()
        elsewhere = self.base / 'elsewhere'
        elsewhere.mkdir()
        folder.symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symbolic link'):
            self.h.recover(e['id'])
        self.assertFalse((elsewhere / 'item.txt').exists())

    def test_corrupt_snapshot_blocked(self):
        self.file.unlink()
        e = self.event('deleted')
        (self.h.blobs / e['before']['blob']).write_text('corrupt')
        with self.assertRaisesRegex(ValueError, 'integrity'):
            self.h.recover(e['id'])

    def test_permission_failure_not_deletion(self):
        with patch.object(self.h, 'scan', side_effect=PermissionError('denied')):
            self.h.reconcile(str(self.root))
        self.assertFalse(self.h.events())
        self.assertIn('preserved', self.h.warning)

    def test_missing_root_not_mass_deletion(self):
        self.root.rename(self.base / 'offline')
        self.h.reconcile(str(self.root))
        self.assertFalse(self.h.events())

    def test_new_file_not_destructively_undoable(self):
        (self.root / 'new.txt').write_text('new')
        with self.assertRaisesRegex(ValueError, 'never deletes'):
            self.h.plan(self.event('created')['id'])

    def test_size_limit(self):
        with patch('controlz.core.MAX_FILE', 2):
            self.file.write_text('too big')
            self.h.reconcile(str(self.root))
            self.file.unlink()
            e = self.event('deleted')
            with self.assertRaisesRegex(ValueError, 'limit'):
                self.h.plan(e['id'])

    def test_budget_retains_existing_copies(self):
        with patch('controlz.core.MAX_STORE', 1):
            self.file.write_text('different')
            e = self.event('modified')
            self.assertEqual(Path(self.h.recover(e['id'])).read_text(), 'original contents')

    def test_overlap_rejected(self):
        folder = self.root / 'sub'
        folder.mkdir()
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            self.h.add_root(folder)

    def test_fsevents_end_to_end(self):
        monitor = Monitor(self.h)
        monitor.start()
        try:
            time.sleep(1.2)  # Let startup reconciliation finish before the native event.
            self.assertFalse(self.h.events())
            self.file.unlink()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not self.h.events():
                time.sleep(.1)
            e = next(e for e in self.h.events() if e['kind'] == 'deleted')
            self.h.recover(e['id'])
            self.assertEqual(self.file.read_text(), 'original contents')
        finally:
            monitor.stop()

if __name__ == '__main__':
    unittest.main()
