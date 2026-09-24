"""Automatic, bounded discovery. Discovery never reads user file contents."""
from pathlib import Path

DEFAULTS = ('Desktop', 'Documents', 'Downloads', 'Projects', 'Developer', 'Code', 'src')
MARKERS = {'.git', 'package.json', 'pyproject.toml', 'Cargo.toml', 'go.mod', 'Package.swift'}


def discover(home=None):
    home = Path(home or Path.home()).resolve()
    candidates = []
    for name in DEFAULTS:
        p = home / name
        candidates.append({'path': str(p), 'name': name, 'available': p.is_dir(),
                           'category': 'Projects' if name in DEFAULTS[3:] else 'Personal files'})
    # Find top-level project folders without walking the whole home or Library.
    try:
        for p in sorted(home.iterdir()):
            if p.name.startswith('.') or p.name in DEFAULTS or p.is_symlink() or not p.is_dir():
                continue
            try:
                if any((p / marker).exists() for marker in MARKERS):
                    candidates.append({'path': str(p), 'name': p.name, 'available': True, 'category': 'Discovered project'})
            except OSError:
                pass
    except OSError:
        pass
    return candidates
