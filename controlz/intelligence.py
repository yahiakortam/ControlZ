"""Evidence-based action summaries, historical diffs and time-window investigation."""
from collections import Counter
from datetime import datetime, timedelta
import difflib
import os
from pathlib import Path
import re
import time

MANIFESTS = {'package.json', 'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'pyproject.toml', 'requirements.txt', 'poetry.lock', 'uv.lock', 'Cargo.toml', 'Cargo.lock', 'go.mod', 'go.sum', 'Dockerfile', 'compose.yaml', '.tool-versions', '.python-version', '.node-version', 'Brewfile', 'Package.swift'}


def summarize(events):
    groups = {}
    for e in events:
        groups.setdefault(e['action_id'], []).append(e)
    actions = []
    for key, items in groups.items():
        e, n = items[0], len(items)
        kind, source = e['kind'], e['source']
        item = e['after'] or e['before']
        label = item.get('name') or Path(item['path']).name
        title = {'deleted': 'Deleted', 'created': 'Created', 'modified': 'Modified', 'moved': 'Moved', 'renamed': 'Renamed'}.get(kind, kind.replace('_', ' ').capitalize())
        if n == 1:
            title += ' ' + label
        else:
            title += f' {n} items in {Path(e["root"]).name}'
        if source in ('app', 'package'):
            verb = {'installed': 'appeared', 'removed': 'was removed', 'updated': 'changed version'}[kind.split('_')[-1]]
            title = f'{label} {verb}' if n == 1 else f'{n} {"apps" if source == "app" else "Homebrew packages"} {verb}'
        if source == 'package' and kind == 'package_installed' and n > 1:
            requested = [x['after']['name'] for x in items if x['after'].get('requested')]
            if len(requested) == 1:
                title = f'Homebrew recorded {requested[0]} and {n-1} dependency packages'
        if source == 'config':
            title = f'{n} shell/Git configuration {"file" if n == 1 else "files"} changed'
        dirs = [x['before'] for x in items if x['kind'] == 'deleted' and x['before']['dir']]
        if dirs:
            top = min(dirs, key=lambda x: len(Path(x['path']).parts))
            if all(Path(top['path']) == Path(x['before']['path']) or Path(top['path']) in Path(x['before']['path']).parents for x in items):
                title = f'Deleted {Path(top["path"]).name} and its contents'
        manifests = [Path((x['after'] or x['before'])['path']).name for x in items if Path((x['after'] or x['before'])['path']).name in MANIFESTS]
        evidence = ('Application bundle version metadata' if source == 'app' else 'Homebrew Cellar installation receipts' if source == 'package' else 'Captured configuration contents' if source == 'config' else 'Filesystem state compared with the prior captured baseline')
        if manifests:
            evidence += ' · Developer manifests: ' + ', '.join(sorted(set(manifests)))
        actions.append({'id': key, 'time': e['time'], 'kind': kind, 'source': source, 'root': e['root'],
                        'title': title, 'events': items, 'count': n, 'evidence': evidence,
                        'actor': 'Unknown', 'recoverable': any(x['recoverable'] for x in items),
                        'fully_recoverable': all(x['recoverable'] or x['done'] for x in items) and any(x['recoverable'] for x in items),
                        'done': all(x['done'] for x in items), 'notable': bool(manifests) or source != 'files' or kind == 'deleted'})
    return sorted(actions, key=lambda a: a['time'], reverse=True)


def compare(history, event_id):
    with history.lock:
        e = history.event(event_id)
        if e['expired']:
            raise ValueError('The contents for this event have expired')
        if e['source'] in ('app', 'package'):
            return {'text': f'Before: {(e["before"] or {}).get("version", "not present")}\nAfter: {(e["after"] or {}).get("version", "not present")}\nEvidence: recorded inventory metadata. This does not establish why a project failed.'}
        def text(version):
            if not version:
                return ''
            if version.get('dir') or not version.get('blob'):
                raise ValueError('No captured text version is available')
            if version['size'] > 256 * 1024:
                raise ValueError('Text comparison is limited to 256 KB; recovery can still restore larger files')
            raw = b''.join(history.store.read(version['blob']))
            if b'\0' in raw:
                raise ValueError('Binary file: use recovery preview instead of text comparison')
            try:
                return raw.decode('utf-8')
            except UnicodeDecodeError as ex:
                raise ValueError('This version is not UTF-8 text') from ex
        before, after = text(e['before']), text(e['after'])
        lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), fromfile='Captured before', tofile='Captured after', lineterm=''))
        return {'text': '\n'.join(lines[:2000]) or 'No text difference.', 'truncated': len(lines) > 2000}


def investigate(history, start, end, path=''):
    start, end = float(start), float(end)
    if start >= end or end - start > 366 * 86400:
        raise ValueError('Choose a valid window of at most one year')
    with history.lock:
        rows = history.db.execute('SELECT * FROM events WHERE time>=? AND time<=? ORDER BY time DESC LIMIT 20000', (start, end)).fetchall()
        events = [history.decode_event(r, detailed=False) for r in rows]
    if path.strip():
        events = [e for e in events if path.lower() in str([(e['before'] or {}).get('path'), (e['after'] or {}).get('path')]).lower()]
    actions = summarize(events)
    return {'actions': actions, 'summary': f'{len(events)} recorded changes across {len(actions)} actions in this window.',
            'note': 'These changes occurred in the selected window. Timing is evidence of proximity, not proof of causation.',
            'truncated': len(rows) == 20000}
