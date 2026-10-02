import json
import io
from contextlib import redirect_stdout
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from controlz.runs import Runs
from controlz.recovery import Recovery


class ProtectedRunTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.project = self.base / 'project with spaces'
        self.project.mkdir()
        (self.project / 'code.py').write_text('original\n')
        (self.project / 'untracked.txt').write_text('untracked original\n')
        self.runs = Runs(self.base / 'history')

    def tearDown(self):
        self.temp.cleanup()

    def run_task(self, code):
        r = self.runs.prepare(self.project, agent='Test fixture')
        with redirect_stdout(io.StringIO()):
            return self.runs.execute(r['id'], [sys.executable, '-c', code])

    def events(self, run):
        return {Path((e['before'] or e['after'])['path']).name: e for e in self.runs.detail(run['id'])['events']}

    def test_shell_deletion_overwrite_and_later_human_edit(self):
        run = self.run_task("from pathlib import Path; Path('untracked.txt').unlink(); Path('code.py').write_text('agent\\n')")
        (self.project / 'code.py').write_text('later human work\n')
        events = self.events(run)
        self.assertEqual(events['code.py']['recovery_status'], 'conflict')
        self.assertEqual(events['untracked.txt']['recovery_status'], 'ready')
        with self.assertRaises(ValueError):
            self.runs.preview(run['id'], [events['code.py']['id']])
        p = self.runs.preview(run['id'], [events['untracked.txt']['id']])
        result = self.runs.recover(run['id'], p['id'])
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual((self.project / 'untracked.txt').read_text(), 'untracked original\n')
        self.assertEqual((self.project / 'code.py').read_text(), 'later human work\n')

    def test_modified_restore_preserves_end_version(self):
        run = self.run_task("from pathlib import Path; Path('code.py').write_text('agent\\n')")
        event = self.events(run)['code.py']
        p = self.runs.preview(run['id'], [event['id']])
        result = self.runs.recover(run['id'], p['id'])
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual((self.project / 'code.py').read_text(), 'original\n')
        self.assertEqual(Path(p['steps'][0]['plan']['backup']).read_text(), 'agent\n')
        self.assertEqual(self.runs.recover(run['id'], p['id'])['status'], 'complete')

    def test_preview_becomes_stale_nothing_overwritten(self):
        run = self.run_task("from pathlib import Path; Path('code.py').write_text('agent')")
        p = self.runs.preview(run['id'], [self.events(run)['code.py']['id']])
        (self.project / 'code.py').write_text('human')
        with self.assertRaises(ValueError):
            self.runs.recover(run['id'], p['id'])
        self.assertEqual((self.project / 'code.py').read_text(), 'human')

    def test_crash_after_publication_resumes_without_clobber(self):
        run = self.run_task("from pathlib import Path; Path('code.py').write_text('agent')")
        p = self.runs.preview(run['id'], [self.events(run)['code.py']['id']])
        code = '''import os, sys
from controlz.runs import Runs
from controlz.recovery import Recovery
Recovery.checkpoint = lambda self, stage, session, step: os._exit(77) if stage == 'published' else None
Runs(sys.argv[1]).recover(sys.argv[2], sys.argv[3])
'''
        child = subprocess.run([sys.executable, '-c', code, str(self.runs.home), run['id'], p['id']])
        self.assertEqual(child.returncode, 77)
        restarted = Runs(self.runs.home)
        result = restarted.recover(run['id'], p['id'])
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual((self.project / 'code.py').read_text(), 'original\n')
        self.assertEqual(Path(p['steps'][0]['plan']['backup']).read_text(), 'agent')

    def test_baseline_refreshed_immediately_before_launch(self):
        r = self.runs.prepare(self.project)
        (self.project / 'code.py').write_text('new baseline')
        run = self.runs.execute(r['id'], [sys.executable, '-c', "from pathlib import Path; Path('code.py').unlink()"])
        p = self.runs.preview(run['id'], [self.events(run)['code.py']['id']])
        self.assertEqual(self.runs.recover(run['id'], p['id'])['status'], 'complete')
        self.assertEqual((self.project / 'code.py').read_text(), 'new baseline')

    def test_capture_failure_prevents_launch(self):
        (self.project / 'large.bin').write_bytes(b'x' * (1024**2 + 1))
        with self.assertRaisesRegex(ValueError, 'Baseline incomplete'):
            self.runs.prepare(self.project, {'budget': 64*1024**2, 'max_file': 1024**2})
        self.assertEqual(self.runs.list()[0]['status'], 'failed')

    def test_exclusions_exposed_and_new_files_retained(self):
        (self.project / '.env').write_text('SECRET=value')
        run = self.run_task("from pathlib import Path; Path('new.txt').write_text('new')")
        self.assertEqual(run['excluded_count'], 1)
        self.assertEqual(self.events(run)['new.txt']['recovery_status'], 'retained')
        self.assertNotIn('.env', self.events(run))

    def test_rename_keeps_new_path_and_recovers_old(self):
        run = self.run_task("from pathlib import Path; Path('untracked.txt').rename('renamed.txt')")
        events = self.events(run)
        self.assertEqual(events['renamed.txt']['recovery_status'], 'retained')
        p = self.runs.preview(run['id'], [events['untracked.txt']['id']])
        self.assertEqual(self.runs.recover(run['id'], p['id'])['status'], 'complete')
        self.assertEqual((self.project / 'renamed.txt').read_bytes(), (self.project / 'untracked.txt').read_bytes())

    def test_symlink_swap_blocks_restore(self):
        run = self.run_task("from pathlib import Path; Path('code.py').write_text('agent')")
        other = self.base / 'other'; other.write_text('outside')
        (self.project / 'code.py').unlink()
        (self.project / 'code.py').symlink_to(other)
        self.assertEqual(self.events(run)['code.py']['recovery_status'], 'conflict')
        self.assertEqual(other.read_text(), 'outside')

    def test_hardlink_baseline_rejected(self):
        os.link(self.project / 'code.py', self.project / 'hardlink')
        with self.assertRaisesRegex(ValueError, 'Hard-linked'):
            self.runs.prepare(self.project)

    def test_overlapping_runs_refused(self):
        self.runs.prepare(self.project)
        child = self.project / 'nested'; child.mkdir()
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            self.runs.prepare(child)

    def test_interrupted_runner_can_be_finalized_after_restart(self):
        run = self.runs.prepare(self.project)
        run.update(status='running'); self.runs.save(run)
        (self.project / 'untracked.txt').unlink()
        restarted = Runs(self.runs.home)
        result = restarted.finish(run['id'])
        self.assertEqual(result['status'], 'review')
        self.assertEqual(len(restarted.detail(run['id'])['events']), 1)

    def test_running_lock_blocks_finish_and_discard(self):
        run = self.runs.prepare(self.project)
        with self.runs.lock(self.runs.folder(run['id']) / 'run.lock'):
            self.assertTrue(self.runs.busy(run['id']))
            with self.assertRaises(ValueError): self.runs.finish(run['id'])
            with self.assertRaises(ValueError): self.runs.discard(run['id'])

    def test_root_replacement_blocks_restore(self):
        run = self.run_task("from pathlib import Path; Path('code.py').unlink()")
        self.project.rename(self.base / 'old project')
        self.project.mkdir()
        self.assertEqual(self.events(run)['code.py']['recovery_status'], 'conflict')

    def test_failed_agent_still_records_changes(self):
        run = self.run_task("from pathlib import Path; Path('code.py').unlink(); raise SystemExit(2)")
        self.assertEqual(run['exit_code'], 2)
        self.assertEqual(run['status'], 'review')
        self.assertEqual(self.events(run)['code.py']['recovery_status'], 'ready')

    def test_discard_does_not_change_project(self):
        run = self.run_task("from pathlib import Path; Path('code.py').write_text('agent')")
        self.runs.discard(run['id'])
        self.assertFalse(self.runs.list())
        self.assertEqual((self.project / 'code.py').read_text(), 'agent')

    def test_database_files_are_excluded(self):
        (self.project / 'catalog.sqlite').write_bytes(b'database')
        run = self.run_task("from pathlib import Path; Path('catalog.sqlite').write_bytes(b'changed')")
        self.assertEqual(run['excluded_count'], 1)
        self.assertEqual(run['count'], 0)

    def test_current_hardlink_is_blocked(self):
        run = self.run_task("from pathlib import Path; Path('code.py').write_text('agent')")
        os.link(self.project / 'code.py', self.base / 'outside-link')
        self.assertEqual(self.events(run)['code.py']['recovery_status'], 'conflict')

    def test_other_active_run_blocks_recovery(self):
        run = self.run_task("from pathlib import Path; Path('code.py').unlink()")
        event = self.events(run)['code.py']
        self.runs.prepare(self.project)
        with self.assertRaisesRegex(ValueError, 'other run'):
            self.runs.preview(run['id'], [event['id']])

    def test_path_traversal_and_unknown_ids_rejected(self):
        with self.assertRaises(ValueError): self.runs.load('../history')
        with self.assertRaises(FileNotFoundError): self.runs.history('a' * 32)
        self.assertFalse((self.runs.base / ('a' * 32)).exists())

    def test_reserved_storage_prevents_overcommit(self):
        policy = {'budget': 64 * 1024**2, 'max_file': 1024**2}
        self.runs.prepare(self.project, policy)
        second = self.base / 'second'; second.mkdir()
        with self.assertRaisesRegex(ValueError, 'storage budget'):
            self.runs.prepare(second, policy)


if __name__ == '__main__':
    unittest.main()
