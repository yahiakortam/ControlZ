"""Run a bounded, reproducible recovery soak on disposable files only.

Usage: .venv/bin/python scripts/validate_workload.py --seconds 60
Reports workload timing and process CPU/RSS; does not claim battery validation.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controlz.core import History
from controlz.monitor import Monitor
from controlz.recovery import Recovery


def wait_for(predicate, limit=12):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError('Native event did not arrive before the deadline')


def run(seconds):
    started = time.monotonic()
    cpu = time.process_time()
    latencies, cycles, verified = [], 0, 0
    with tempfile.TemporaryDirectory(prefix='controlz-validation-') as tmp:
        base = Path(tmp).resolve()
        root = base / 'work'
        root.mkdir()
        h = History(base / 'history')
        h.add_root(root)
        monitor = Monitor(h)
        monitor.start()
        try:
            while time.monotonic() - started < seconds:
                project = root / f'Project-{cycles}'
                project.mkdir()
                (project / 'src').mkdir()
                expected = {}
                for i in range(40):
                    data = (f'iteration {cycles}, file {i}\n'.encode() + bytes(range(256))) * 40
                    path = project / 'src' / f'file-{i}.bin'
                    path.write_bytes(data)
                    expected[str(path)] = hashlib.sha256(data).hexdigest()
                wait_for(lambda: len([e for e in h.events() if e['kind']=='created' and (e['after'] or {}).get('path', '').startswith(str(project))]) >= 42)
                t = time.monotonic()
                shutil.rmtree(project)
                event = wait_for(lambda: next((e for e in h.events() if e['kind']=='deleted' and e['before']['path']==str(project)), None))
                latencies.append(time.monotonic() - t)
                recovery = Recovery(h)
                plan = recovery.preview_action(event['action_id'])
                result = recovery.execute(plan['id'])
                assert result['status']=='complete', result['error']
                for path, key in expected.items():
                    assert hashlib.sha256(Path(path).read_bytes()).hexdigest()==key
                    verified += 1
                # A new ordinary edit and an atomic save exercise repeated versioning.
                path = Path(next(iter(expected)))
                path.write_bytes(b'new user work')
                wait_for(lambda: any(e['kind']=='modified' and e['before']['path']==str(path) for e in h.events()))
                cycles += 1
            audit = h.integrity_audit()
            assert not audit['failures'], audit
            report = {'duration_seconds': round(time.monotonic()-started, 3), 'cycles': cycles,
                      'restored_files_verified': verified, 'process_cpu_seconds': round(time.process_time()-cpu, 3),
                      'max_rss_bytes': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                      'mean_deletion_detection_seconds': round(sum(latencies)/len(latencies), 3),
                      'max_deletion_detection_seconds': round(max(latencies), 3),
                      'stored_bytes': h.used, 'versions_verified': audit['checked'],
                      'metrics': h.metrics, 'scope': 'Disposable local workload, native FSEvents, not a battery or long-term production claim'}
        finally:
            monitor.stop()
            h.db.close()
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--seconds', type=int, default=60)
    parser.add_argument('--output', default='docs/validation-report.json')
    args=parser.parse_args()
    report=run(max(5,args.seconds))
    Path(args.output).write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
