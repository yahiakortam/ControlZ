"""FSEvents notifications trigger bounded, debounced reconciliation."""
from pathlib import Path
import threading
import time
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from .core import EXCLUDED
from .sources import Sources


class Monitor(FileSystemEventHandler):
    def __init__(self, history, sources=None):
        self.history = history
        self.sources = sources or Sources(history)
        self.observer = Observer()
        self.watches = {}
        self.inventory_watches = {}
        self.dirty = set()
        self.changed_paths = {}
        self.inventory_dirty = False
        self.condition = threading.Condition()
        self.stopping = False
        self.last_event = 0
        self.last_maintenance = 0

    def start(self):
        for root in self.history.roots():
            try:
                self.watch(root)
            except OSError as e:
                self.history.set_coverage(root, 'inaccessible', str(e))
        if self.history.options()['inventories']:
            self.watch_inventories()
        self.observer.start()
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.worker.start()
        self.refresh()

    def watch(self, root):
        if root not in self.watches:
            self.watches[root] = self.observer.schedule(self, root, recursive=True)

    def watch_inventories(self):
        for p in self.sources.locations():
            if str(p) not in self.inventory_watches:
                try:
                    self.inventory_watches[str(p)] = self.observer.schedule(self, str(p), recursive=True)
                except OSError as e:
                    self.history.set_coverage('source:' + str(p), 'inaccessible', str(e))

    def unwatch(self, root):
        watch = self.watches.pop(root, None)
        if watch and watch not in self.inventory_watches.values():
            self.observer.unschedule(watch)

    def refresh(self):
        roots = self.history.roots()
        with self.condition:
            self.dirty.update(roots)
            for root in roots:
                self.changed_paths[root] = {root}
            self.inventory_dirty = self.history.options()['inventories']
            self.condition.notify()

    def on_any_event(self, event):
        paths = [p for p in (event.src_path, getattr(event, 'dest_path', None)) if p]
        relevant = False
        with self.condition:
            for root in list(self.watches):
                for p in paths:
                    if p == root or p.startswith(root + '/'):
                        relative = Path(p).relative_to(root).parts
                        if any(part in EXCLUDED or part.startswith(('.controlz-', '.env.')) for part in relative):
                            continue
                        self.dirty.add(root)
                        self.changed_paths.setdefault(root, set()).add(p)
                        relevant = True
            if self.history.options()['inventories'] and any(self.sources.relevant(p) for p in paths):
                self.inventory_dirty = True
                relevant = True
            if relevant:
                self.last_event = time.monotonic()
                self.condition.notify()

    def run(self):
        while True:
            with self.condition:
                while not self.dirty and not self.inventory_dirty and not self.stopping:
                    self.condition.wait(timeout=3600)
                    if time.monotonic() - self.last_maintenance > 86400:
                        break
                if self.stopping:
                    return
                deadline = time.monotonic() + 4
                while time.monotonic() - self.last_event < 0.8 and time.monotonic() < deadline and not self.stopping:
                    self.condition.wait(timeout=0.4)
                roots, inventories = self.dirty.copy(), self.inventory_dirty
                paths = {r: self.changed_paths.pop(r, None) for r in roots}
                self.dirty.clear()
                self.inventory_dirty = False
            for root in roots:
                if self.stopping:
                    return
                try:
                    self.history.reconcile(root, paths.get(root))
                except Exception as e:
                    self.history.warning = f'Monitoring error: {e}'
            try:
                if inventories:
                    self.sources.refresh()
                if time.monotonic() - self.last_maintenance > 86400:
                    self.history.maintenance()
                    self.last_maintenance = time.monotonic()
            except Exception as e:
                self.history.warning = f'History maintenance needs attention: {e}'

    def stop(self):
        with self.condition:
            self.stopping = True
            self.condition.notify()
        self.observer.stop()
        self.observer.join(timeout=3)
        if hasattr(self, 'worker'):
            self.worker.join(timeout=3)
