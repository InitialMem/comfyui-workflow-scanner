from collections import OrderedDict
from contextlib import contextmanager
from functools import partial
from hashlib import sha256
from pathlib import Path
import re
import stat
from threading import Lock
from typing import NamedTuple
from uuid import uuid4

from PIL import ImageOps
from PIL.ImageQt import ImageQt
from PySide6.QtCore import (QObject, QBuffer, QByteArray, QIODevice, QLockFile, QRunnable,
                            QSaveFile, Signal)
from PySide6.QtGui import QImageReader

from .scanner import DetectionStatus, ScanResult, SourceRevision, open_image, require_current


MAX_SIZE = 320
MAX_ENTRY_BYTES = 512 * 1024
MAX_DISK_BYTES = 300_000_000
DISK_STATE = re.compile(rb"[0-9a-f]{32} [0-9a-f]{32}")
EMPTY_DISK_STATE = b"0" * 32, b"0" * 32
ENTRY_NAME = re.compile(r"[0-9a-f]{64}\.thumb")


class ThumbnailKey(NamedTuple):
    source: SourceRevision
    render_size: int
    read_deferred: bool = False


def is_redirect(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def load_thumbnail(result: ScanResult):
    require_current(result)
    with open_image(result.path) as image:
        image.thumbnail((MAX_SIZE, MAX_SIZE))
        thumbnail = ImageQt(ImageOps.exif_transpose(image).convert("RGBA")).copy()
    require_current(result)
    return thumbnail


class ThumbnailCache:
    def __init__(self, directory: Path):
        self.directory = directory / "thumbnails-v1"
        self._state_path = directory / "thumbnails-v1.state"
        self._lock_path = directory / "thumbnails-v1.lock"
        self._writer = uuid4().hex.encode("ascii")
        self._writer_lock = Lock()
        self._generation = 0
        self._directory_version = None
        self._sizes = OrderedDict()
        self._bytes = 0

    def loader(self):
        return partial(self.load, generation=self._generation)

    def invalidate(self):
        self._generation += 1

    def clear(self):
        self.invalidate()
        try:
            if self._directory_info() is None:
                return True
            with self._disk_lock():
                self._directory_version = None
                self._write_state(uuid4().hex.encode("ascii"))
                success = True
                for entry, _ in self._entries():
                    try:
                        entry.unlink(missing_ok=True)
                    except OSError:
                        success = False
                return success
        except OSError:
            return False

    def load(self, result: ScanResult, *, generation=None):
        if generation is None:
            generation = self._generation
        if generation != self._generation:
            raise OSError("缩略图请求已取消")
        if result.status == DetectionStatus.ERROR:
            return load_thumbnail(result)
        require_current(result)
        key = ThumbnailKey(result.revision, MAX_SIZE)
        # The v1 directory always stores the same render size.
        digest = sha256(repr(tuple(key.source)).encode("utf-8", errors="surrogatepass")).hexdigest()
        path = self.directory / f"{digest}.thumb"
        disk_generation = None
        try:
            if self._directory_info() is None:
                self._directory_info(create=True)
            disk_generation, _ = self._read_state()
        except OSError:
            pass
        if disk_generation is not None and generation == self._generation:
            image = self._read(path)
            if image is not None:
                require_current(result)
                return image
        image = load_thumbnail(result)
        if disk_generation is not None and generation == self._generation:
            self._store(path, image, generation, disk_generation)
        require_current(result)
        return image

    @contextmanager
    def _disk_lock(self):
        # Wait locally before entering Qt's cross-process retry loop.
        with self._writer_lock:
            lock = QLockFile(str(self._lock_path))
            # Qt can still recover a lock from a process that exited.
            lock.setStaleLockTime(0)
            if not lock.tryLock(250):
                raise OSError("Could not lock thumbnail cache")
            try:
                yield
            finally:
                lock.unlock()

    def _read_state(self):
        try:
            info = self._state_path.stat(follow_symlinks=False)
        except FileNotFoundError:
            return EMPTY_DISK_STATE
        if not stat.S_ISREG(info.st_mode) or is_redirect(info):
            raise OSError("Invalid thumbnail cache state file")
        with self._state_path.open("rb") as stream:
            data = stream.read(66)
        if not DISK_STATE.fullmatch(data):
            raise OSError("Invalid thumbnail cache state")
        return tuple(data.split())

    def _write_state(self, generation):
        # Atomically publish both the last clear and the last process to change cache contents.
        self._read_state()
        data = generation + b" " + self._writer
        if not self._save(self._state_path, data):
            raise OSError("Could not write thumbnail cache state")

    @staticmethod
    def _save(path, data):
        file = QSaveFile(str(path))
        return file.open(QIODevice.WriteOnly) and file.write(data) == len(data) and file.commit()

    def _directory_info(self, *, create=False):
        for directory in (self.directory.parent, self.directory):
            if create:
                directory.mkdir(exist_ok=True)
            try:
                info = directory.stat(follow_symlinks=False)
            except FileNotFoundError:
                return None
            if is_redirect(info) or not stat.S_ISDIR(info.st_mode):
                raise OSError(f"Invalid cache directory: {directory}")
        return info

    @staticmethod
    def _entry_info(path):
        try:
            info = path.stat(follow_symlinks=False)
        except FileNotFoundError:
            return None
        return info if stat.S_ISREG(info.st_mode) and not is_redirect(info) else None

    def _entries(self):
        for path in self.directory.iterdir():
            if ENTRY_NAME.fullmatch(path.name):
                info = self._entry_info(path)
                if info is not None:
                    yield path, info

    def _sync_sizes(self, directory_info):
        version = (directory_info.st_ino, directory_info.st_mtime_ns)
        if version != self._directory_version:
            entries = sorted(self._entries(), key=lambda entry: entry[1].st_mtime_ns)
            self._sizes = OrderedDict((path, info.st_size) for path, info in entries)
            self._bytes = sum(self._sizes.values())
            self._directory_version = version

    def _trim(self, *, replacing=None, incoming=0):
        target = MAX_DISK_BYTES - incoming + self._sizes.get(replacing, 0)
        if self._bytes <= target:
            return True
        for oldest in tuple(self._sizes):
            if oldest == replacing:
                continue
            try:
                oldest.unlink(missing_ok=True)
            except OSError:
                continue
            self._bytes -= self._sizes.pop(oldest)
            self._directory_version = None
            if self._bytes <= target:
                return True
        return False

    def _read(self, path):
        try:
            if self._entry_info(path) is None:
                return None
            with path.open("rb") as stream:
                data = stream.read(MAX_ENTRY_BYTES + 1)
        except OSError:
            return None
        if len(data) > MAX_ENTRY_BYTES:
            return None
        buffer = QBuffer()
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.ReadOnly)
        reader = QImageReader(buffer, b"png")
        reader.setAutoDetectImageFormat(False)
        size = reader.size()
        if not size.isValid() or size.isEmpty() or max(size.width(), size.height()) > MAX_SIZE:
            return None
        image = reader.read()
        return None if image.isNull() else image

    def _store(self, path, image, generation, disk_generation):
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if not image.save(buffer, "PNG"):
            return
        data = buffer.data()
        if len(data) > min(MAX_ENTRY_BYTES, MAX_DISK_BYTES):
            return
        try:
            with self._disk_lock():
                current_generation, writer = self._read_state()
                if generation != self._generation or current_generation != disk_generation:
                    return
                if writer != self._writer:
                    self._directory_version = None
                    self._write_state(disk_generation)
                self._commit(path, data)
        except OSError:
            return

    def _commit(self, path, data):
        directory_info = self._directory_info()
        if directory_info is None:
            return
        try:
            info = path.stat(follow_symlinks=False)
        except FileNotFoundError:
            info = None
        if info and (is_redirect(info) or not stat.S_ISREG(info.st_mode)):
            return
        self._sync_sizes(directory_info)
        if self._trim(replacing=path, incoming=len(data)) and self._save(path, data):
            self._bytes += len(data) - self._sizes.pop(path, 0)
            self._sizes[path] = len(data)
            info = self.directory.stat(follow_symlinks=False)
            self._directory_version = (info.st_ino, info.st_mtime_ns)


class CacheClearSignals(QObject):
    finished = Signal(bool)


class CacheClearJob(QRunnable):
    def __init__(self, cache):
        super().__init__()
        self.cache = cache
        self.signals = CacheClearSignals()

    def run(self):
        self.signals.finished.emit(self.cache.clear())
