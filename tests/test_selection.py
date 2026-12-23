import pytest
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from comfyui_workflow_scanner import MainWindow


@pytest.fixture
def window(qtbot, tmp_path):
    for name in ("one", "two", "three", "four", "five", "six"):
        (tmp_path / name).mkdir()
        Image.new("RGB", (8, 8)).save(tmp_path / name / "同名 图.png")
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.show()
    window.scan()
    qtbot.waitUntil(lambda: window.results.count() == 6)
    return window


def click(qtbot, gallery, row, modifier=Qt.NoModifier):
    index = gallery.model().index(row, 0)
    gallery.scrollTo(index)
    qtbot.mouseClick(gallery.viewport(), Qt.LeftButton, modifier,
                     pos=gallery.visualRect(index).center())


def test_select_visible_cards_and_keep_select_all_local_to_focus(qtbot, window):
    gallery = window.results
    click(qtbot, gallery, 0)
    click(qtbot, gallery, 2, Qt.ControlModifier)
    assert window.selection_count.text() == "已选 2 张"
    click(qtbot, gallery, 1)
    click(qtbot, gallery, 5, Qt.ShiftModifier)
    assert window.selection_count.text() == "已选 5 张"
    window.directory.setFocus()
    qtbot.keyClick(window.directory, Qt.Key_A, Qt.ControlModifier)
    assert window.directory.selectedText() == window.directory.text()
    assert window.selection_count.text() == "已选 5 张"
    gallery.setFocus()
    qtbot.keyClick(gallery, Qt.Key_A, Qt.ControlModifier)
    assert window.selection_count.text() == "已选 6 张"
    window.scan()
    assert window.selection_count.text() == "已选 0 张"


def test_copy_paths_includes_same_named_originals(qtbot, window, tmp_path):
    window.results.selectAll()
    qtbot.mouseClick(window.copy_paths_button, Qt.LeftButton)
    assert set(QApplication.clipboard().text().splitlines()) == {
        str(path) for path in tmp_path.glob("*/*.png")
    }


def test_locate_one_original_in_explorer(qtbot, window, monkeypatch):
    calls = []
    monkeypatch.setattr("subprocess.Popen", calls.append)
    click(qtbot, window.results, 0)
    original = str(window.results.selected_results()[0].path)
    qtbot.mouseClick(window.locate_button, Qt.LeftButton)
    assert calls == [["explorer.exe", "/select,", original]]
    window.results.selectAll()
    assert not window.locate_button.isEnabled()


def test_drag_offers_only_local_originals_for_copy(qtbot, window, tmp_path, monkeypatch):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QDrag

    originals = {path: path.read_bytes() for path in tmp_path.glob("*/*.png")}
    offers = []

    def accept(drag, actions):
        offers.append((actions, {url.toLocalFile() for url in drag.mimeData().urls()}))
        return Qt.CopyAction

    monkeypatch.setattr(QDrag, "exec", accept)
    gallery = window.results
    gallery.selectAll()
    start = gallery.visualRect(gallery.model().index(0, 0)).center()
    qtbot.mousePress(gallery.viewport(), Qt.LeftButton, pos=start)
    qtbot.mouseMove(gallery.viewport(), start + QPoint(40, 0))
    qtbot.mouseRelease(gallery.viewport(), Qt.LeftButton, pos=start)
    assert offers == [(Qt.CopyAction, {path.as_posix() for path in originals})]
    for path, data in originals.items():
        assert path.read_bytes() == data
