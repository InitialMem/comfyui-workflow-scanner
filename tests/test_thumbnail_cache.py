import json
import sys
import subprocess
from os import utime
from shutil import move
from threading import Event, Thread

import pytest
from PIL import Image, PngImagePlugin
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QPushButton

from comfyui_workflow_scanner import MainWindow
from comfyui_workflow_scanner import thumbnails
from comfyui_workflow_scanner.output import export_json
from comfyui_workflow_scanner.scanner import DetectionStatus, inspect_image
from comfyui_workflow_scanner.thumbnails import ThumbnailCache


def test_gallery_clears_only_thumbnails_and_regenerates_on_browsing(qtbot, tmp_path, program_dir):
    source = tmp_path / "image.png"
    Image.new("RGB", (80, 80), "red").save(source)
    original = source.read_bytes()
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.show()
    window.scan()
    qtbot.waitUntil(window.start_button.isEnabled)
    gallery = window.results
    index = gallery.model().index(0, 0)

    def preview_ready():
        return gallery.viewport().grab().toImage().pixelColor(
            gallery.visualRect(index).center()) == QColor("red")

    qtbot.waitUntil(preview_ready)
    cache = program_dir / "cache"
    entry, = cache.rglob("*.thumb")
    unrelated = entry.with_name("notes.txt")
    unrelated.write_text("keep me")
    settings, = program_dir.glob("*.json")
    saved_settings = settings.read_bytes()
    clear = next(button for button in window.findChildren(QPushButton)
                 if button.text() == "清理缓存")
    qtbot.mouseClick(clear, Qt.LeftButton)
    qtbot.waitUntil(lambda: window.statusBar().currentMessage() == "缩略图缓存已清理")
    assert not entry.exists()
    assert unrelated.read_text() == "keep me"
    assert source.read_bytes() == original
    assert settings.read_bytes() == saved_settings
    assert gallery.count() == 1
    assert not preview_ready()

    window.search.setText("not found")
    window.search.clear()
    index = gallery.model().index(0, 0)
    qtbot.waitUntil(preview_ready)
    assert entry.exists()


@pytest.mark.parametrize("workers", [1, 3])
def test_gallery_clear_discards_pending_thumbnail_jobs(qtbot, tmp_path, program_dir, monkeypatch, workers):
    for name, color in (("first.png", "red"), ("second.png", "blue")):
        Image.new("RGB", (80, 80), color).save(tmp_path / name)
    original_open = thumbnails.open_image
    started, release = Event(), Event()

    def delayed_open(path):
        started.set()
        assert release.wait(10)
        return original_open(path)

    monkeypatch.setattr(thumbnails, "open_image", delayed_open)
    pool = QThreadPool.globalInstance()
    original_count = pool.maxThreadCount()
    pool.setMaxThreadCount(workers)
    try:
        window = MainWindow()
        qtbot.addWidget(window)
        window.directory.setText(str(tmp_path))
        window.show()
        window.scan()
        qtbot.waitUntil(window.start_button.isEnabled)
        qtbot.waitUntil(started.is_set)
        clear = next(button for button in window.findChildren(QPushButton)
                     if button.text() == "清理缓存")
        qtbot.mouseClick(clear, Qt.LeftButton)
        if workers > 1:
            qtbot.waitUntil(clear.isEnabled)
        release.set()
        qtbot.waitUntil(clear.isEnabled)
        assert pool.waitForDone(5000)
        QApplication.processEvents()
        assert not list((program_dir / "cache").rglob("*.thumb"))

        gallery = window.results
        assert gallery.count() == 2
        first = gallery.model().index(0, 0)
        pixel = gallery.visualRect(first).center()
        assert gallery.viewport().grab().toImage().pixelColor(pixel) != QColor("red")
        gallery.hide()
        gallery.show()
        qtbot.waitUntil(lambda: gallery.viewport().grab().toImage().pixelColor(pixel) == QColor("red"))
        assert list((program_dir / "cache").rglob("*.thumb"))
    finally:
        release.set()
        pool.setMaxThreadCount(original_count)


def test_gallery_reuses_portable_cache_after_moving_program(
    qtbot, tmp_path, program_dir, monkeypatch
):
    source = tmp_path / "image.png"
    Image.new("RGB", (80, 80), "red").save(source)

    def scan():
        window = MainWindow()
        qtbot.addWidget(window)
        window.directory.setText(str(tmp_path))
        window.show()
        window.scan()
        qtbot.waitUntil(window.start_button.isEnabled)
        gallery = window.results
        assert gallery.count() == 1
        index = gallery.model().index(0, 0)
        assert index.data().split() == ["image.png", "无工作流"]
        qtbot.waitUntil(lambda: gallery.viewport().grab().toImage().pixelColor(
            gallery.visualRect(index).center()) == QColor("red"))
        window.close()

    assert not (program_dir / "cache").exists()
    scan()
    moved = tmp_path / "moved"
    move(program_dir, moved)
    entries = list((moved / "cache").rglob("*.thumb"))
    assert len(entries) == 1

    monkeypatch.setattr(sys, "argv", [str(moved / "scanner.exe")])
    original_open = Image.open
    reads = []

    def track_open(path, *args, **kwargs):
        if path == source:
            reads.append(path)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Image, "open", track_open)
    scan()
    assert len(reads) == 2


def test_cache_distinguishes_same_name_and_replaced_sources(tmp_path):
    first_dir, second_dir = tmp_path / "first", tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    first, second = first_dir / "image.png", second_dir / "image.png"
    cache_dir = tmp_path / "cache"
    cache = ThumbnailCache(cache_dir)
    workflow = PngImagePlugin.PngInfo()
    workflow.add_text("workflow", '{"nodes":[],"links":[]}')

    def save(path, color):
        Image.new("RGB", (80, 80), color).save(path, pnginfo=workflow)
        path.write_bytes(path.read_bytes().ljust(512, b"\0"))

    save(first, "red")
    save(second, "blue")
    stamp = first.stat()
    utime(second, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    red = inspect_image(first)
    blue = inspect_image(second)
    assert cache.load(red).pixelColor(40, 40) == QColor("red")
    assert ThumbnailCache(cache_dir).load(blue).pixelColor(40, 40) == QColor("blue")

    replacement = tmp_path / "replacement.png"
    save(replacement, "lime")
    utime(replacement, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    replacement.replace(first)
    with pytest.raises(OSError, match="重新扫描"):
        cache.load(red)
    succeeded, skipped, failures = export_json([red], first_dir, api=False)
    assert succeeded == 0 and not skipped and "重新扫描" in failures[0]
    assert not list(first_dir.glob("*.json"))

    assert cache.load(inspect_image(first)).pixelColor(40, 40) == QColor("lime")
    first.write_bytes(b"broken")
    result = inspect_image(first)
    assert result.status == DetectionStatus.ERROR
    with pytest.raises(OSError):
        cache.load(result)
    second.unlink()
    with pytest.raises(OSError, match="重新扫描"):
        cache.load(blue)


def test_disk_cache_evicts_oldest_entries_and_regenerates_them(tmp_path, monkeypatch):
    monkeypatch.setattr(thumbnails, "MAX_DISK_BYTES", 1500)
    cache_dir = tmp_path / "cache"
    sources = []
    for color in ("red", "blue", "lime"):
        path = tmp_path / f"{color}.png"
        Image.new("RGB", (180, 180), color).save(path)
        sources.append(inspect_image(path))

    cache = ThumbnailCache(cache_dir)
    cache.load(sources[0])
    first, = cache_dir.rglob("*.thumb")
    cache.load(sources[1])
    second, = set(cache_dir.rglob("*.thumb")) - {first}
    utime(first, (1, 1))
    cache = ThumbnailCache(cache_dir)
    cache.load(sources[2])

    assert second.exists()
    assert not first.exists()
    assert sum(path.stat().st_size for path in cache_dir.rglob("*.thumb")) <= 1500
    assert cache.load(sources[0]).pixelColor(40, 40) == QColor("red")
    assert first.exists()


def test_cache_recovers_when_storage_is_blocked_or_entry_is_corrupt(tmp_path, monkeypatch):
    source = tmp_path / "image.png"
    Image.new("RGB", (80, 80), "red").save(source)
    result = inspect_image(source)
    cache_dir = tmp_path / "cache"
    cache_dir.write_bytes(b"existing file")
    assert ThumbnailCache(cache_dir).load(result).pixelColor(40, 40) == QColor("red")
    assert cache_dir.read_bytes() == b"existing file"

    cache_dir.unlink()
    assert ThumbnailCache(cache_dir).load(result).pixelColor(40, 40) == QColor("red")
    entry, = (path for path in cache_dir.rglob("*") if path.suffix == ".thumb")
    entry.write_bytes(b"damaged entry")
    assert ThumbnailCache(cache_dir).load(result).pixelColor(40, 40) == QColor("red")

    def fail_open(*args, **kwargs):
        pytest.fail("The repaired entry should load without opening the original for preview")

    monkeypatch.setattr(Image, "open", fail_open)
    assert ThumbnailCache(cache_dir).load(result).pixelColor(40, 40) == QColor("red")


def test_blocked_cache_allows_gallery_large_preview_and_export(
    qtbot, tmp_path, program_dir, scan_selection, output_report
):
    cache = program_dir / "cache"
    cache.write_bytes(b"existing file")
    source = tmp_path / "image.png"
    workflow = {"nodes": [], "links": []}
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("workflow", json.dumps(workflow))
    Image.new("RGB", (640, 320), "blue").save(source, pnginfo=metadata)
    window = scan_selection()
    gallery = window.results
    index = gallery.model().index(0, 0)
    pixel = gallery.visualRect(index).center()
    qtbot.waitUntil(lambda: gallery.viewport().grab().toImage().pixelColor(pixel) == QColor("blue"))
    qtbot.mouseClick(gallery.viewport(), Qt.LeftButton, pos=pixel)
    qtbot.mouseDClick(gallery.viewport(), Qt.LeftButton, pos=pixel)
    qtbot.waitUntil(lambda: window.details.preview.isVisible() and not window.details.large.pixmap().isNull())
    assert window.details.large.pixmap().toImage().pixelColor(5, 5) == QColor("blue")
    window.details.preview.close()

    target = tmp_path / "out"
    target.mkdir()
    report = output_report(window, window.export_workflow_button)
    assert report.text() == "成功 1，跳过 0，失败 0"
    assert json.loads((target / "image.json").read_bytes()) == workflow
    assert cache.read_bytes() == b"existing file"


def test_clear_from_another_launch_discards_thumbnail_already_decoding(tmp_path, monkeypatch):
    source = tmp_path / "image.png"
    Image.new("RGB", (80, 80), "red").save(source)
    cache_dir = tmp_path / "cache"
    cache = ThumbnailCache(cache_dir)
    result = inspect_image(source)
    cache.load(result)
    entry, = cache_dir.rglob("*.thumb")
    entry.write_bytes(b"force preview to decode again")
    opened, release = Event(), Event()
    open_image = thumbnails.open_image
    images = []

    def delayed_open(path):
        opened.set()
        release.wait(10)
        return open_image(path)

    monkeypatch.setattr(thumbnails, "open_image", delayed_open)
    worker = Thread(target=lambda: images.append(cache.load(result)), daemon=True)
    worker.start()
    try:
        assert opened.wait(5)
        subprocess.run(
            [sys.executable, "-c",
             "from pathlib import Path; import sys; "
             "from comfyui_workflow_scanner.thumbnails import ThumbnailCache; "
             "sys.exit(0 if ThumbnailCache(Path(sys.argv[1])).clear() else 1)",
             str(cache_dir)],
            check=True, timeout=10,
        )
        assert not entry.exists()
    finally:
        release.set()
        worker.join(5)
    assert images[0].pixelColor(40, 40) == QColor("red")
    assert not entry.exists()
    assert cache.load(result).pixelColor(40, 40) == QColor("red")
    assert entry.exists()

def test_concurrent_launches_keep_combined_cache_under_cap(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    ready = tmp_path / "writing"
    resume = tmp_path / "resume"
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    Image.new("RGB", (180, 180), "red").save(a)
    Image.new("RGB", (180, 180), "blue").save(b)
    monkeypatch.setattr(thumbnails, "MAX_DISK_BYTES", 1000)
    child = """
import sys
import time
from pathlib import Path
from PySide6.QtGui import QColor
from comfyui_workflow_scanner import thumbnails
from comfyui_workflow_scanner.scanner import inspect_image

cache, source, ready, resume = map(Path, sys.argv[1:])
thumbnails.MAX_DISK_BYTES = 1000
save_file = thumbnails.QSaveFile

class PausedSaveFile(save_file):
    def __init__(self, path):
        super().__init__(path)
        self.thumbnail = path.endswith(".thumb")

    def commit(self):
        if self.thumbnail:
            ready.touch()
            deadline = time.monotonic() + 10
            while not resume.exists() and time.monotonic() < deadline:
                time.sleep(.01)
        return super().commit()

thumbnails.QSaveFile = PausedSaveFile
image = thumbnails.ThumbnailCache(cache).load(inspect_image(source))
assert image.pixelColor(90, 90) == QColor("red")
"""
    from time import monotonic, sleep

    with subprocess.Popen([sys.executable, "-c", child, str(cache_dir), str(a),
                           str(ready), str(resume)]) as process:
        try:
            deadline = monotonic() + 5
            while not ready.exists() and monotonic() < deadline:
                sleep(.01)
            assert ready.exists()
            image = ThumbnailCache(cache_dir).load(inspect_image(b))
            assert image.pixelColor(90, 90) == QColor("blue")
        finally:
            resume.touch()
        assert process.wait(5) == 0

    entries = list(cache_dir.rglob("*.thumb"))
    assert entries
    assert sum(path.stat().st_size for path in entries) <= 1000
    assert ThumbnailCache(cache_dir).load(inspect_image(b)).pixelColor(90, 90) == QColor("blue")
    assert sum(path.stat().st_size for path in cache_dir.rglob("*.thumb")) <= 1000

def test_concurrent_decodes_from_one_cache_can_both_persist(tmp_path, monkeypatch):
    cache = ThumbnailCache(tmp_path / "cache")
    for filename in ("first.png", "second.png"):
        Image.new("RGB", (80, 80), "red").save(tmp_path / filename)
    first, second = (inspect_image(tmp_path / name) for name in ("first.png", "second.png"))
    committing, release, second_returned = Event(), Event(), Event()
    save_file = thumbnails.QSaveFile

    class PausedSaveFile(save_file):
        def __init__(self, path):
            super().__init__(path)
            self.thumbnail = path.endswith(".thumb")

        def commit(self):
            if self.thumbnail and not committing.is_set():
                committing.set()
                release.wait(5)
            return super().commit()

    def load_second():
        cache.load(second)
        second_returned.set()

    monkeypatch.setattr(thumbnails, "QSaveFile", PausedSaveFile)
    first_worker = Thread(target=cache.load, args=(first,), daemon=True)
    second_worker = Thread(target=load_second, daemon=True)
    first_worker.start()
    try:
        assert committing.wait(5)
        second_worker.start()
        # Hold the first commit past the timeout for contention from another launch.
        second_returned.wait(.5)
    finally:
        release.set()
        first_worker.join(5)
        if second_worker.ident is not None:
            second_worker.join(5)
    assert len(list((tmp_path / "cache").rglob("*.thumb"))) == 2
