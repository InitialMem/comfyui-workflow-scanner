import json
import os
from io import BytesIO
from threading import Event

import pytest
from PIL import Image, PngImagePlugin
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from comfyui_workflow_scanner import MainWindow


def open_window(qtbot, directory):
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(directory))
    window.show()
    return window


def scan(window, qtbot):
    window.start_button.click()
    qtbot.waitUntil(window.start_button.isEnabled)


def visible_names(window):
    model = window.results.model()
    return [model.index(row, 0).data(Qt.UserRole).path.name for row in range(model.rowCount())]


def save_image(path):
    Image.new("RGB", (4, 4)).save(path)


def test_watch_empty_directory_for_stable_new_images(qtbot, tmp_path):
    window = open_window(qtbot, tmp_path)
    assert not window.watch_directory.isChecked()
    window.watch_directory.click()
    window.sort_direction.setCurrentText("降序")
    window.status_buttons["无工作流"].click()
    scan(window, qtbot)

    image = BytesIO()
    Image.new("RGB", (8, 8)).save(image, format="PNG")
    content = image.getvalue()
    path = tmp_path / "a.png"
    with path.open("wb") as stream:
        for offset in range(0, min(24, len(content)), 4):
            stream.write(content[offset:offset + 4])
            stream.flush()
            qtbot.wait(200)
            assert "已处理: 0" in window.summary.text()
        stream.write(content[24:])

    nested = tmp_path / "new-folder"
    nested.mkdir()
    save_image(nested / "z.png")
    (tmp_path / "broken.png").write_bytes(b"invalid image")
    qtbot.waitUntil(lambda: "已处理: 3" in window.summary.text(), timeout=5000)
    assert visible_names(window) == ["z.png", "a.png"]
    window.status_buttons["检测失败"].click()
    assert visible_names(window) == ["broken.png"]
    window.status_buttons["全部"].click()
    assert visible_names(window) == ["z.png", "broken.png", "a.png"]


def test_watch_after_scan_preserves_selection_and_defaults_off_at_restart(qtbot, tmp_path):
    save_image(tmp_path / "z.png")
    window = open_window(qtbot, tmp_path)
    scan(window, qtbot)
    window.results.selectAll()
    window.watch_directory.click()
    save_image(tmp_path / "a.png")
    qtbot.waitUntil(lambda: visible_names(window) == ["a.png", "z.png"], timeout=5000)
    assert [result.path.name for result in window.results.selected_results()] == ["z.png"]
    assert window.selection_count.text() == "已选 1 张"

    window.close()
    assert not open_window(qtbot, tmp_path).watch_directory.isChecked()


def test_watch_replaces_and_deletes_scanned_images(qtbot, tmp_path):
    def image_version(color, size, steps, *, workflow=False):
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("prompt", json.dumps({"1": {"class_type": "KSampler", "inputs": {"steps": steps}}}))
        if workflow:
            metadata.add_text("workflow", '{"nodes":[],"links":[]}')
        stream = BytesIO()
        Image.new("RGB", size, color).save(stream, format="PNG", pnginfo=metadata)
        return stream.getvalue()

    def selected_names():
        return [result.path.name for result in window.results.selected_results()]

    def thumbnail_color(name):
        gallery = window.results
        model = gallery.model()
        for row in range(model.rowCount()):
            result = model.index(row, 0).data(Qt.UserRole)
            if result.path.name == name:
                image, _ = gallery.thumbnail_for(result)
                return image.pixelColor(0, 0) if image is not None else None

    replaced = tmp_path / "same.png"
    kept = tmp_path / "kept.png"
    replaced.write_bytes(image_version("red", (32, 16), 17, workflow=True))
    save_image(kept)
    os.utime(replaced, (100, 100))
    os.utime(kept, (200, 200))
    window = open_window(qtbot, tmp_path)
    window.sort_field.setCurrentText("修改时间")
    window.watch_directory.click()
    scan(window, qtbot)
    assert visible_names(window) == ["same.png", "kept.png"]
    first = window.results.model().index(0, 0)
    qtbot.mouseClick(window.results.viewport(), Qt.LeftButton, pos=window.results.visualRect(first).center())
    qtbot.waitUntil(lambda: "Steps：17" in window.details.parameters.toPlainText())
    qtbot.waitUntil(lambda: thumbnail_color("same.png") == QColor("red"))

    content = image_version("blue", (16, 32), 29)
    with replaced.open("wb") as stream:
        for offset in range(0, 28, 4):
            stream.write(content[offset:offset + 4])
            stream.flush()
            qtbot.wait(200)
            assert thumbnail_color("same.png") == QColor("red")
            assert "Steps：17" in window.details.parameters.toPlainText()
        stream.write(content[28:])

    qtbot.waitUntil(lambda: "Steps：29" in window.details.parameters.toPlainText(), timeout=5000)
    assert visible_names(window) == ["kept.png", "same.png"]
    assert selected_names() == ["same.png"]
    assert "16 × 32" in window.details.properties.text()
    assert "已处理: 2" in window.summary.text()
    assert "包含工作流: 0" in window.summary.text()
    assert "仅执行数据: 1" in window.summary.text()
    qtbot.waitUntil(lambda: thumbnail_color("same.png") == QColor("blue"))

    window.search_mode.setCurrentText("生成参数")
    window.search.setText("17")
    assert visible_names(window) == []
    window.search.setText("29")
    assert visible_names(window) == ["same.png"]
    window.status_buttons["包含工作流"].click()
    assert visible_names(window) == []
    window.status_buttons["仅执行数据"].click()
    assert visible_names(window) == ["same.png"]
    window.results.selectAll()
    replaced.write_bytes(b"invalid image")
    qtbot.waitUntil(lambda: "检测失败: 1" in window.summary.text(), timeout=5000)
    assert visible_names(window) == []
    assert window.selection_count.text() == "已选 0 张"
    assert window.details.properties.text() == "选择图片查看详情"

    window.search.clear()
    window.status_buttons["检测失败"].click()
    assert visible_names(window) == ["same.png"]
    window.status_buttons["全部"].click()
    window.results.selectAll()
    replaced.unlink()
    qtbot.waitUntil(lambda: visible_names(window) == ["kept.png"], timeout=5000)
    assert selected_names() == ["kept.png"]
    assert window.selection_count.text() == "已选 1 张"
    assert "已处理: 1" in window.summary.text()
    assert "检测失败: 0" in window.summary.text()


def exclusive_writer(path, *, truncate=False):
    import ctypes
    import msvcrt
    from ctypes import wintypes

    create_file = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create_file.restype = wintypes.HANDLE
    generic_write, open_existing, truncate_existing = 0x40000000, 3, 5
    mode = truncate_existing if truncate else open_existing
    handle = create_file(str(path), generic_write, 0, None, mode, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY), "wb")


def file_version(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino, stat.st_dev


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing modes")
def test_watch_retries_an_exclusively_open_file_from_initial_scan(qtbot, tmp_path):
    path = tmp_path / "image.png"
    Image.new("RGB", (8, 8), "blue").save(path)
    window = open_window(qtbot, tmp_path)
    window.watch_directory.click()

    def thumbnail():
        result, = window.results.selected_results()
        return window.results.thumbnail_for(result)

    with exclusive_writer(path):
        version_while_locked = file_version(path)
        scan(window, qtbot)
        assert "检测失败: 1" in window.summary.text()
        window.results.selectAll()
        qtbot.waitUntil(lambda: bool(thumbnail()[1]))

    assert file_version(path) == version_while_locked
    qtbot.waitUntil(lambda: "无工作流: 1" in window.summary.text(), timeout=5000)
    assert "已处理: 1" in window.summary.text()
    assert "检测失败: 0" in window.summary.text()
    qtbot.waitUntil(lambda: thumbnail()[0] is not None)
    assert thumbnail()[0].pixelColor(0, 0) == QColor("blue")


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing modes")
def test_watch_retries_an_exclusively_open_replacement(qtbot, tmp_path):

    path = tmp_path / "image.png"
    Image.new("RGB", (8, 8), "red").save(path)
    window = open_window(qtbot, tmp_path)
    window.watch_directory.click()
    scan(window, qtbot)
    window.results.selectAll()

    def thumbnail_color():
        result, = window.results.selected_results()
        image, _ = window.results.thumbnail_for(result)
        return image.pixelColor(0, 0) if image is not None else None

    qtbot.waitUntil(lambda: thumbnail_color() == QColor("red"))
    replacement = BytesIO()
    Image.new("RGB", (32, 32), "blue").save(replacement, format="PNG")
    with exclusive_writer(path, truncate=True) as writer:
        writer.write(replacement.getvalue())
        writer.flush()
        version_while_locked = file_version(path)
        qtbot.wait(2400)
        assert thumbnail_color() == QColor("red")
        assert "检测失败: 0" in window.summary.text()

    assert file_version(path) == version_while_locked
    qtbot.waitUntil(lambda: thumbnail_color() == QColor("blue"), timeout=5000)
    assert "检测失败: 0" in window.summary.text()


def test_watch_keeps_results_while_directory_is_inaccessible(qtbot, tmp_path):
    directory = tmp_path / "scanned"
    directory.mkdir()
    save_image(directory / "image.png")
    window = open_window(qtbot, directory)
    window.watch_directory.click()
    scan(window, qtbot)
    window.results.selectAll()
    qtbot.waitUntil(lambda: not window.details.image.pixmap().isNull())

    moved = directory.rename(tmp_path / "offline")
    qtbot.waitUntil(lambda: "无法访问" in window.watch_status.text(), timeout=5000)
    assert visible_names(window) == ["image.png"]
    assert "已处理: 1" in window.summary.text()
    assert window.selection_count.text() == "已选 1 张"

    (moved / "image.png").unlink()
    moved.rename(directory)
    qtbot.waitUntil(lambda: "已处理: 0" in window.summary.text(), timeout=5000)
    assert window.watch_status.text() == "监听中"
    assert visible_names(window) == []
    assert not window.no_matches.isVisible()
    assert window.selection_count.text() == "已选 0 张"


@pytest.mark.parametrize("change", ["directory", "format", "recursive"])
def test_watch_scope_changes_require_another_scan(qtbot, tmp_path, change):
    original = tmp_path / "original"
    original.mkdir()
    window = open_window(qtbot, original)
    window.watch_directory.click()
    scan(window, qtbot)

    destination = original
    if change == "directory":
        destination = tmp_path / "destination"
        destination.mkdir()
        window.directory.setText(str(destination))
    elif change == "format":
        window.formats["JPG/JPEG"].click()
    else:
        window.recursive.click()
    save_image(destination / "new.png")
    assert "扫描" in window.watch_status.text()
    assert visible_names(window) == []

    scan(window, qtbot)
    assert visible_names(window) == ["new.png"]
    save_image(destination / "after.png")
    nested = destination / "nested"
    nested.mkdir()
    save_image(nested / "nested.png")
    save_image(destination / "format.jpg")
    expected = sorted(["after.png", "new.png"] + (["nested.png"] if change != "recursive" else [])
                      + (["format.jpg"] if change != "format" else []))
    qtbot.waitUntil(lambda: visible_names(window) == expected, timeout=5000)


@pytest.mark.parametrize("stop", ["uncheck", "change_scope", "close"])
def test_late_watch_result_is_discarded(qtbot, tmp_path, monkeypatch, stop):
    window = open_window(qtbot, tmp_path)
    window.watch_directory.click()
    scan(window, qtbot)

    from comfyui_workflow_scanner import directory_watch

    inspect_image = directory_watch.inspect_image
    entered, release, completed = Event(), Event(), Event()

    def paused_inspection(path):
        result = inspect_image(path)
        entered.set()
        release.wait(5)
        completed.set()
        return result

    monkeypatch.setattr(directory_watch, "inspect_image", paused_inspection)
    path = tmp_path / "late.png"
    save_image(path)
    try:
        qtbot.waitUntil(entered.is_set, timeout=5000)
        if stop == "uncheck":
            window.watch_directory.click()
        elif stop == "change_scope":
            new_scope = tmp_path / "new-scope"
            new_scope.mkdir()
            window.directory.setText(str(new_scope))
            window.recursive.click()
            scan(window, qtbot)
        else:
            window.close()
    finally:
        release.set()
    qtbot.waitUntil(completed.is_set)
    qtbot.wait(100)
    assert visible_names(window) == []
