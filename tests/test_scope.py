import pytest
from PIL import Image
from PySide6.QtCore import Qt

from comfyui_workflow_scanner import MainWindow


@pytest.fixture
def window(qtbot, tmp_path):
    widget = MainWindow()
    qtbot.addWidget(widget)
    widget.directory.setText(str(tmp_path))
    return widget


def scan(window, qtbot):
    window.start_button.click()
    qtbot.waitUntil(window.start_button.isEnabled)


def test_scope_and_same_named_images(window, tmp_path, qtbot):
    (tmp_path / "nested").mkdir()
    names = ["one.PnG", "two.JpG", "three.JPEG", "nested/one.PnG", "nested/four.WebP"]
    for name in names:
        Image.new("RGB", (3, 3)).save(tmp_path / name)

    def check(expected):
        scan(window, qtbot)
        assert window.results.model().rowCount() == len(expected)
        assert {str(window.results.model().index(i, 0).data(Qt.UserRole).path) for i in range(len(expected))} == {
            str(tmp_path / name) for name in expected
        }
        assert f"无工作流: {len(expected)}" in window.summary.text()

    check(names)
    window.recursive.setChecked(False)
    check(names[:3])
    window.formats["PNG"].setChecked(False)
    check(names[1:3])
    window.recursive.setChecked(True)
    window.formats["JPG/JPEG"].setChecked(False)
    check(names[-1:])


def test_scope_feedback(window, tmp_path, qtbot, monkeypatch):
    scan(window, qtbot)
    assert "目录为空" in window.summary.text()
    (tmp_path / "notes.txt").touch()
    scan(window, qtbot)
    assert "没有匹配" in window.summary.text()
    window.directory.clear()
    scan(window, qtbot)
    assert "有效目录" in window.summary.text()
    window.directory.setText(str(tmp_path))
    for option in window.formats.values():
        option.setChecked(False)
    scan(window, qtbot)
    assert "至少选择" in window.summary.text()
    window.formats["PNG"].setChecked(True)
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    (tmp_path / "allowed.png").touch()
    list_directory = type(tmp_path).iterdir

    def deny_access(directory):
        if directory == blocked:
            raise PermissionError
        return list_directory(directory)

    monkeypatch.setattr(type(tmp_path), "iterdir", deny_access)
    scan(window, qtbot)
    assert "无法访问" in window.summary.text()
    assert window.results.model().rowCount() == 1


def test_drop_folder(window, tmp_path):
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDropEvent
    from PySide6.QtWidgets import QApplication

    window.directory.clear()
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(tmp_path))])
    args = (QPointF(2, 2), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
    for event in [QDragEnterEvent(*args), QDropEvent(*args)]:
        QApplication.sendEvent(window, event)
        assert event.isAccepted()
    assert window.directory.text() == str(tmp_path)


@pytest.mark.parametrize("suffix", ["jpg", "jpeg", "webp", "png"])
def test_four_detection_states(window, tmp_path, qtbot, suffix):
    from PIL.PngImagePlugin import PngInfo

    workflow = '{"nodes":[{"type":"SaveImage","pos":[1451,189],"inputs":[]},{"type":"LoadImage","pos":[216,704],"outputs":[]}],"links":[]}'
    prompt = '{"1":{"class_type":"KSampler","inputs":{"seed":7}}}'
    for name, fields in {
        "canvas": {"workflow": workflow, "prompt": prompt},
        "api": {"prompt": prompt},
        "plain": {},
        "broken": {"workflow": "{", "prompt": prompt},
    }.items():
        image = Image.new("RGB", (4, 4))
        path = tmp_path / f"{name}.{suffix}"
        if suffix == "png":
            info = PngInfo()
            for key, value in fields.items():
                info.add_text(key, value)
            image.save(path, pnginfo=info)
        else:
            exif = image.getexif()
            for key, value in fields.items():
                exif[0x110 if key == "prompt" else 0x10F] = f"{key}:{value}"
            image.save(path, exif=exif)
    scan(window, qtbot)
    for status in ("包含工作流", "仅执行数据", "无工作流", "检测失败"):
        assert f"{status}: 1" in window.summary.text()
    for row in range(window.results.count()):
        index = window.results.model().index(row, 0)
        result = index.data(Qt.UserRole)
        if result.path.stem == "broken":
            assert result.diagnostic.startswith("画布工作流字段异常")
        else:
            assert result.diagnostic is None


def test_scan_reports_damaged_and_oversized_images(window, tmp_path, qtbot):
    (tmp_path / "damaged.png").write_bytes(b"broken")
    with (tmp_path / "large.png").open("wb") as image:
        image.truncate(32 * 1024 * 1024 + 1)

    scan(window, qtbot)

    assert "检测失败: 2" in window.summary.text()
    window.results.selectAll()
    diagnostics = {result.path.name: result.diagnostic for result in window.results.selected_results()}
    assert diagnostics["damaged.png"]
    assert diagnostics["large.png"] == "图片文件超过 32 MiB 限制"
