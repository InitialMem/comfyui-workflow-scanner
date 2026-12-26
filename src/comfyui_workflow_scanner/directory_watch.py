from pathlib import Path
from threading import Condition, Event, Thread

from .scan_session import MAX_PENDING_RESULTS
from .scanner import ScanResult, ScanScope, SourceRevision, Traversal, inspect_image, source_revision


POLL_INTERVAL_SECONDS = 0.75


class DirectoryWatch:
    def __init__(self, scope: ScanScope, known: dict[Path, SourceRevision | None]):
        self._scope = scope
        self._known = known
        self._observed: dict[Path, SourceRevision] = {}
        self._pending: dict[Path, ScanResult | None] = {}
        self._inaccessible: Path | None = None
        self._stopped = Event()
        self._state = Condition()
        Thread(target=self._run, name="directory-watch", daemon=True).start()

    def stop(self):
        with self._state:
            self._stopped.set()
            self._pending.clear()
            self._state.notify_all()

    def drain(self):
        with self._state:
            batch, self._pending = self._pending, {}
            self._state.notify_all()
            return batch, self._inaccessible

    def _run(self):
        while not self._stopped.is_set():
            self._check_directory()
            self._stopped.wait(POLL_INTERVAL_SECONDS)

    def _check_directory(self):
        traversal = Traversal()
        observed = {}
        missing = set(self._known)
        for path in self._scope.paths(traversal):
            if self._stopped.is_set():
                return
            missing.discard(path)
            try:
                revision = source_revision(path)
                if revision == self._known.get(path):
                    continue
                if revision == self._observed.get(path):
                    if not self._wait_for_space():
                        return
                    result = inspect_image(path)
                    if not result.read_deferred and result.revision == revision == source_revision(path):
                        self._publish(path, result)
                        continue
                observed[path] = revision
            except FileNotFoundError:
                continue
            except OSError:
                traversal.inaccessible = path
        self._observed = observed
        with self._state:
            self._inaccessible = traversal.inaccessible
        if traversal.inaccessible is None:
            for path in missing:
                if not self._wait_for_space():
                    return
                self._publish(path, None)

    def _wait_for_space(self):
        with self._state:
            self._state.wait_for(self._has_space)
            return not self._stopped.is_set()

    def _has_space(self):
        return self._stopped.is_set() or len(self._pending) < MAX_PENDING_RESULTS

    def _publish(self, path, result):
        with self._state:
            if not self._stopped.is_set():
                self._pending[path] = result
                if result is None:
                    del self._known[path]
                else:
                    self._known[path] = result.revision
