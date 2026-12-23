from threading import Event, get_ident

from PIL import Image, PngImagePlugin
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from comfyui_workflow_scanner import MainWindow


def test_gallery_stays_interactive_during_slow_thumbnail_read(qtbot, tmp_path, monkeypatch):
    for row in range(100):
        Image.new("RGB", (20, 20), "red").save(tmp_path / f"{row:03}.png")
    Image.new("RGB", (20, 20), "blue").save(tmp_path / "last.png")
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.scan()
    qtbot.waitUntil(window.start_button.isEnabled)

    open_image = Image.open
    gui_thread = get_ident()
    entered = Event()
    release = Event()
    gui_reads = []
    reads = []

    def slow_open(path, *args, **kwargs):
        reads.append(path.name)
        if path.name != "last.png":
            if get_ident() == gui_thread:
                gui_reads.append(path)
            else:
                entered.set()
                release.wait(timeout=5)
        return open_image(path, *args, **kwargs)

    monkeypatch.setattr(Image, "open", slow_open)
    try:
        window.show()
        gallery = window.results
        viewport = gallery.viewport()
        viewport.grab()
        assert not gui_reads
        qtbot.waitUntil(entered.is_set)
        first = gallery.model().index(0, 0)
        assert first.data().split() == ["000.png", "无工作流"]
        assert str(tmp_path / "000.png") in first.data(Qt.ToolTipRole)
        window.thumbnail_size.setValue(128)
        gallery.verticalScrollBar().setValue(gallery.verticalScrollBar().maximum())
        assert gallery.verticalScrollBar().value() > 0
        viewport.grab()
        release.set()
        last = gallery.model().index(100, 0)
        qtbot.waitUntil(lambda: viewport.grab().toImage().pixelColor(
            gallery.visualRect(last).center()) == QColor("blue"))
        assert all(name == "last.png" or int(name[:3]) < 12 or int(name[:3]) >= 75
                   for name in reads)
        window.search.setText("last")
        assert gallery.count() == 1
        last = gallery.model().index(0, 0)
        assert last.data().split() == ["last.png", "无工作流"]
        qtbot.waitUntil(lambda: viewport.grab().toImage().pixelColor(
            gallery.visualRect(last).center()) == QColor("blue"))
        qtbot.mouseClick(viewport, Qt.LeftButton, pos=gallery.visualRect(last).center())
        assert [result.path.name for result in gallery.selected_results()] == ["last.png"]
        assert not gui_reads
    finally:
        release.set()


def test_gallery_keeps_images_and_statuses_together_when_resized(qtbot, tmp_path):
    canvas = PngImagePlugin.PngInfo()
    canvas.add_text("workflow", '{"nodes":[],"links":[]}')
    api = PngImagePlugin.PngInfo()
    api.add_text("prompt", '{"1":{"class_type":"KSampler","inputs":{}}}')
    Image.new("RGB", (600, 300), "red").save(tmp_path / "wide.png", pnginfo=canvas)
    orientation = Image.Exif()
    orientation[274] = 6
    Image.new("RGB", (600, 300), "blue").save(tmp_path / "tall.png", pnginfo=api, exif=orientation)
    Image.new("RGB", (400, 400), "lime").save(tmp_path / "plain.png")
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.show()
    window.scan()
    gallery = window.results
    qtbot.waitUntil(lambda: gallery.count() == 3)
    for size in (128, 208):
        window.sort_direction.setCurrentIndex(size == 208)
        window.thumbnail_size.setValue(size)
        qtbot.waitUntil(lambda: gallery.gridSize().width() >= size)
        expected = {
            "wide.png": ("包含工作流", "red", size, size // 2),
            "tall.png": ("仅执行数据", "blue", size // 2, size),
            "plain.png": ("无工作流", "lime", size, size),
        }
        for row in range(3):
            index = gallery.model().index(row, 0)
            name, status = index.data().split()
            label, color, width, height = expected.pop(name)
            assert status == label
            area = gallery.visualRect(index)
            x, y = area.width() // 2 + width // 3, area.height() // 2
            qtbot.waitUntil(lambda: gallery.viewport().grab(area).toImage()
                            .scaled(area.size()).pixelColor(x, y) == QColor(color))
            card = gallery.viewport().grab(area).toImage().scaled(area.size())
            assert sum(card.pixelColor(i, y) == QColor(color) for i in range(card.width())) == width
            assert sum(card.pixelColor(x, i) == QColor(color) for i in range(card.height())) == height


def test_gallery_loads_previews_on_demand_and_reports_unreadable_images(qtbot, tmp_path):
    (tmp_path / "broken.png").write_bytes(b"not an image")
    gone = tmp_path / "gone.png"
    Image.new("RGB", (20, 20)).save(gone)
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.scan()
    gallery = window.results
    qtbot.waitUntil(lambda: gallery.count() == 2)
    gone.unlink()
    window.show()
    gallery.viewport().grab()
    expected = {"broken.png": "检测失败", "gone.png": "无工作流"}
    for row in range(2):
        index = gallery.model().index(row, 0)
        name, status = index.data().split()
        assert status == expected.pop(name)
        qtbot.waitUntil(lambda: "预览失败" in index.data(Qt.ToolTipRole))
        tooltip = index.data(Qt.ToolTipRole)
        assert str(tmp_path / name) in tooltip
        assert "预览失败" in tooltip


def test_gallery_reloads_replaced_image_after_rescan(qtbot, tmp_path):
    source = tmp_path / "image.png"
    Image.new("RGB", (80, 80), "red").save(source)
    window = MainWindow()
    qtbot.addWidget(window)
    window.directory.setText(str(tmp_path))
    window.show()
    gallery = window.results

    def displayed_color():
        index = gallery.model().index(0, 0)
        center = gallery.visualRect(index).center()
        return gallery.viewport().grab().toImage().pixelColor(center)

    window.scan()
    qtbot.waitUntil(window.start_button.isEnabled)
    qtbot.waitUntil(lambda: displayed_color() == QColor("red"))

    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("workflow", '{"nodes":[],"links":[]}')
    Image.new("RGB", (160, 80), "blue").save(source, pnginfo=metadata)
    window.scan()
    qtbot.waitUntil(window.start_button.isEnabled)
    index = gallery.model().index(0, 0)
    assert index.data().split() == ["image.png", "包含工作流"]
    qtbot.waitUntil(lambda: displayed_color() == QColor("blue"))

def test_large_viewport_fills_every_visible_thumbnail_within_a_tight_budget(
    qtbot, tmp_path, monkeypatch
):
    from comfyui_workflow_scanner import gallery as gallery_module

    monkeypatch.setattr(gallery_module, "MAX_CACHE_BYTES", 1_500_000)
    for row in range(40):
        Image.new("RGB", (20, 20), "red").save(tmp_path / f"{row:03}.png")
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1600, 1200)
    window.thumbnail_size.setValue(320)
    window.directory.setText(str(tmp_path))
    window.show()
    window.scan()
    qtbot.waitUntil(window.start_button.isEnabled)
    gallery = window.results
    viewport = gallery.viewport()
    red = QColor("red")

    def every_card_painted():
        frame = viewport.grab().toImage()
        points = [gallery.visualRect(gallery.model().index(row, 0)).center()
                  for row in range(gallery.count())]
        centers = [point for point in points if viewport.rect().contains(point)]
        assert len(centers) > 1_500_000 // (320 * 320 * 4)
        return all(frame.pixelColor(point) == red for point in centers)

    qtbot.waitUntil(every_card_painted, timeout=5000)
    gallery.verticalScrollBar().setValue(gallery.verticalScrollBar().maximum())
    qtbot.waitUntil(every_card_painted, timeout=5000)
