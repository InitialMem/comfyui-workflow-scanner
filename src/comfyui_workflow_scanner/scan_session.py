from collections.abc import Iterator
from os import cpu_count
from pathlib import Path
from threading import Condition, Thread

from .scanner import ScanResult, inspect_image


MAX_PENDING_RESULTS = 96
_state = Condition()
_sessions = {}
_workers_started = False


def _scan():
    while True:
        with _state:
            while True:
                session = next((item for item in _sessions if item._can_take_path()), None)
                if session is not None:
                    session._traversing = True
                    session._active += 1
                    # Give other windows a turn when more than one scan is active.
                    _sessions[session] = _sessions.pop(session)
                    break
                _state.wait()
        try:
            path = next(session._paths, None)
            with _state:
                session._traversing = False
                if path is None:
                    _sessions.pop(session, None)
                stopped = session._stopped
                _state.notify_all()
            if path is not None and not stopped:
                result = inspect_image(path)
                with _state:
                    if not session._stopped:
                        session._pending.append(result)
        except Exception as error:
            with _state:
                session._failure = str(error)
                session._stop()
        finally:
            with _state:
                session._active -= 1
                _state.notify_all()


class ScanSession:
    def __init__(self, paths: Iterator[Path]):
        global _workers_started
        self._paths = paths
        self._pending: list[ScanResult] = []
        self._stopped = False
        self._traversing = False
        self._failure = None
        self._active = 0
        with _state:
            _sessions[self] = None
            if not _workers_started:
                for _ in range(min(4, max(2, (cpu_count() or 1) // 2))):
                    Thread(target=_scan, name="image-scan", daemon=True).start()
                _workers_started = True
            _state.notify_all()

    def _can_take_path(self):
        return not self._traversing and len(self._pending) + self._active < MAX_PENDING_RESULTS

    def _stop(self):
        self._stopped = True
        _sessions.pop(self, None)

    def drain(self, *, cancel=False):
        with _state:
            if cancel:
                self._stop()
            batch, self._pending = self._pending, []
            _state.notify_all()
            return batch, self not in _sessions and self._active == 0, self._failure
