"""Package a relocatable local .app using the installed standalone Python runtime.

No Apple compiler is needed. The bundle includes Python, PyObjC and watchdog.
This build is for local use; distribution needs Developer ID signing/notarization.
"""
from pathlib import Path
import plistlib
import shutil
import sys

root = Path(__file__).resolve().parents[1]
app = root / 'dist/ControlZ.app'
contents = app / 'Contents'
resources = contents / 'Resources'
(contents / 'MacOS').mkdir(parents=True, exist_ok=True)
resources.mkdir(exist_ok=True)
runtime = resources / 'runtime'
(runtime / 'bin').mkdir(parents=True, exist_ok=True)
version = f'python{sys.version_info.major}.{sys.version_info.minor}'
base = Path(sys.base_prefix)
shutil.copy2(Path(sys._base_executable).resolve(), runtime / 'bin' / version)
stdlib = runtime / 'lib' / version
shutil.copytree(base / 'lib' / version, stdlib, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('site-packages', '__pycache__', 'test', 'tests'))
site = stdlib / 'site-packages'
site.mkdir(exist_ok=True)
venv_site = root / '.venv/lib' / version / 'site-packages'
for path in venv_site.iterdir():
    if path.name.startswith(('objc', 'pyobjc', 'AppKit', 'Foundation', 'Cocoa', 'CoreFoundation', 'WebKit', 'JavaScriptCore', 'PyObjCTools', 'watchdog', '_watchdog', 'macholib')):
        if path.is_dir():
            shutil.copytree(path, site / path.name, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))
        else:
            shutil.copy2(path, site / path.name)
shutil.copytree(root / 'controlz', resources / 'controlz', dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))
with open(contents / 'Info.plist', 'wb') as f:
    plistlib.dump({'CFBundleName':'ControlZ', 'CFBundleDisplayName':'ControlZ',
                  'CFBundleIdentifier':'local.controlz.desktop', 'CFBundleVersion':'3',
                  'CFBundleShortVersionString':'0.3.0','CFBundlePackageType':'APPL',
                  'CFBundleExecutable':'ControlZ','CFBundleIconFile':'ControlZ.icns','NSHighResolutionCapable':True,
                  'LSMinimumSystemVersion':'12.0',
                  'NSDocumentsFolderUsageDescription':'ControlZ saves local recovery copies in folders you choose.',
                  'NSDesktopFolderUsageDescription':'ControlZ watches your selected Desktop folders for recoverable changes.',
                  'NSDownloadsFolderUsageDescription':'ControlZ watches selected Downloads folders for recoverable changes.'}, f)
shutil.copy2(root / 'controlz/ControlZ.icns', resources / 'ControlZ.icns')
launcher = contents / 'MacOS/ControlZ'
launcher.write_text('#!/bin/sh\nCONTROLZ_RESOURCES="$(CDPATH= cd -- "$(dirname -- "$0")/../Resources" && pwd)"\nexport PYTHONHOME="$CONTROLZ_RESOURCES/runtime"\nexport PYTHONPATH="$CONTROLZ_RESOURCES"\nexport PYTHONNOUSERSITE=1\ncd "$CONTROLZ_RESOURCES"\nexec "$CONTROLZ_RESOURCES/runtime/bin/'+version+'" -m controlz.app "$@"\n')
launcher.chmod(0o755)
print(app)
