"""Bounded, compressed, content-addressed versions with shared 1 MiB chunks.

The v1 raw blobs remain readable. Manifests are committed only after every
chunk is durable. Garbage collection runs against committed database references.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import uuid
import zlib

CHUNK = 1024 * 1024
MAGIC = b'CONTROLZ-V2\n'


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class VersionStore:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.chunks = self.home / 'chunks'
        self.chunks.mkdir(exist_ok=True, mode=0o700)
        self.used = self.measure()

    def measure(self):
        return sum(p.stat().st_size for p in self.home.rglob('*') if p.is_file())

    def _atomic(self, path, data, budget):
        if path.exists():
            return
        if self.used + len(data) > budget:
            raise OSError('Recovery storage limit reached; existing versions remain protected')
        if shutil.disk_usage(self.home).free < len(data) + 16 * 1024 * 1024:
            raise OSError('Insufficient free disk space for a safe recovery copy')
        temp = path.parent / ('.pending-' + uuid.uuid4().hex)
        try:
            fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, path)
            sync_dir(path.parent)
            self.used += len(data)
        finally:
            temp.unlink(missing_ok=True)

    def capture(self, path, expected, max_file, budget):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        chunks, total, whole = [], 0, hashlib.sha256()
        with os.fdopen(fd, 'rb') as f:
            start = os.fstat(f.fileno())
            if not stat.S_ISREG(start.st_mode):
                raise OSError('Not a regular file')
            # SF_DATALESS: avoid silently downloading cloud placeholders.
            if getattr(start, 'st_flags', 0) & 0x40000000:
                raise OSError('Cloud-only file: download locally before it can be protected')
            for data in iter(lambda: f.read(CHUNK), b''):
                total += len(data)
                if total > max_file:
                    raise OSError('Above the configured file-size recovery limit')
                key = hashlib.sha256(data).hexdigest()
                self._atomic(self.chunks / key, zlib.compress(data, level=3), budget)
                whole.update(data)
                chunks.append(key)
            end = os.fstat(f.fileno())
        signature = lambda s: (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size)
        if signature(start) != signature(end) or (start.st_ino, start.st_mtime_ns) != (expected['inode'], expected['mtime']):
            raise OSError('File changed during capture; awaiting a stable version')
        key = whole.hexdigest()
        manifest = MAGIC + json.dumps({'size': total, 'chunks': chunks}, separators=(',', ':')).encode()
        self._atomic(self.home / key, manifest, budget)
        return key

    def has(self, key):
        return isinstance(key, str) and len(key) == 64 and all(c in '0123456789abcdef' for c in key) and (self.home / key).is_file()

    def read(self, key):
        if not self.has(key):
            raise ValueError('Recovery version is unavailable or has expired')
        h = hashlib.sha256()
        with open(self.home / key, 'rb') as f:
            prefix = f.read(len(MAGIC))
            if prefix == MAGIC:
                try:
                    manifest = json.loads(f.read())
                    for chunk_key in manifest['chunks']:
                        if len(chunk_key) != 64 or any(c not in '0123456789abcdef' for c in chunk_key):
                            raise ValueError('Invalid chunk key')
                        compressed = (self.chunks / chunk_key).read_bytes()
                        decoder = zlib.decompressobj()
                        data = decoder.decompress(compressed, CHUNK + 1)
                        if len(data) > CHUNK or not decoder.eof or hashlib.sha256(data).hexdigest() != chunk_key:
                            raise ValueError('Invalid recovery chunk')
                        h.update(data)
                        yield data
                except (OSError, KeyError, TypeError, zlib.error, json.JSONDecodeError) as e:
                    raise ValueError(f'Recovery integrity check failed: {e}') from e
            else:
                f.seek(0)
                for data in iter(lambda: f.read(CHUNK), b''):
                    h.update(data)
                    yield data
        if h.hexdigest() != key:
            raise ValueError('Recovery integrity check failed')

    def verify(self, key):
        for _ in self.read(key):
            pass

    def prune(self, live):
        referenced = set()
        removed = 0
        for path in self.home.iterdir():
            if not path.is_file():
                continue
            if path.name not in live:
                removed += path.stat().st_size
                path.unlink()
                continue
            with open(path, 'rb') as f:
                if f.read(len(MAGIC)) == MAGIC:
                    try:
                        referenced.update(json.loads(f.read())['chunks'])
                    except (ValueError, KeyError):
                        # Never discard chunks if a live manifest is damaged.
                        self.used = self.measure()
                        return removed
        for path in self.chunks.iterdir():
            if path.name not in referenced:
                removed += path.stat().st_size
                path.unlink()
        self.used = self.measure()
        return removed
