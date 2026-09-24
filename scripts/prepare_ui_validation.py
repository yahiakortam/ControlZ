"""Prepare an isolated copy of the app with generated, disposable test data.

Does not enroll user folders. Both data and discovery roots are redirected into
/tmp. The bundle has its own identifier and a Validation title.
"""
from pathlib import Path
import plistlib
import shutil
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from controlz.core import History

base = Path(tempfile.mkdtemp(prefix='controlz-ui-')).resolve()
projects = base / 'Projects'
project = projects / 'Orbit'
(project / 'src').mkdir(parents=True)
for i in range(12):
    (project / 'src' / f'component-{i}.txt').write_text(f'Working component {i}\n')
(project / 'package.json').write_text('{"version":"1.0"}\n')
documents = base / 'Documents'
documents.mkdir()
(documents / 'Notes.txt').write_text('These are generated validation notes.\n')
(base / '.zshrc').write_text('export CONTROLZ_TEST=before\n')
app_info = base / 'Applications/Example.app/Contents'
app_info.mkdir(parents=True)
(app_info / 'Info.plist').write_bytes(plistlib.dumps({'CFBundleName':'Example','CFBundleShortVersionString':'1.0'}))
receipt = base / 'Cellar/example/1.0'
receipt.mkdir(parents=True)
(receipt / 'INSTALL_RECEIPT.json').write_text('{"installed_on_request":true}')
h = History(base / 'history')
h.add_root(projects)
(project / 'package.json').write_text('{"version":"1.1"}\n')
h.reconcile(str(projects))
shutil.rmtree(project)
h.reconcile(str(projects))
h.db.close()
app = Path('/tmp/ControlZ Validation.app')
shutil.copytree(root / 'dist/ControlZ.app', app, dirs_exist_ok=True)
plist = app / 'Contents/Info.plist'
info = plistlib.loads(plist.read_bytes())
info.update(CFBundleIdentifier='local.controlz.validation', CFBundleName='ControlZ Validation', CFBundleDisplayName='ControlZ Validation')
plist.write_bytes(plistlib.dumps(info))
launcher = app / 'Contents/MacOS/ControlZ'
source = launcher.read_text().replace('#!/bin/sh\n', f'#!/bin/sh\nexport CONTROLZ_DATA_DIR="{base}/history"\nexport CONTROLZ_DISCOVERY_HOME="{base}"\n')
launcher.write_text(source)
print(f'Data and discovery root: {base}')
print(f'Validation app: {app}')
