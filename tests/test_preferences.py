from comfyui_workflow_scanner import MainWindow


def launch(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    return window


def test_status_text_follows_theme_immediately(qtbot):
    window = launch(qtbot)
    assert window.theme.currentText() == "跟随系统"
    for theme, dark in [("深色", True), ("浅色", False)]:
        window.theme.setCurrentText(theme)
        colors = window.summary.palette()
        contrast = colors.windowText().color().lightness() - colors.window().color().lightness()
        assert (contrast if dark else -contrast) > 150


def test_restart_restores_choices_without_scanning(qtbot, tmp_path, program_dir):
    window = launch(qtbot)
    window.directory.setText(str(tmp_path))
    window.formats["PNG"].setChecked(False)
    window.theme.setCurrentText("深色")
    window.close()

    reopened = launch(qtbot)
    assert reopened.directory.text() == str(tmp_path)
    assert reopened.theme.currentText() == "深色"
    assert [name for name, box in reopened.formats.items() if box.isChecked()] == ["JPG/JPEG", "WebP"]
    assert "开始扫描" in reopened.summary.text()
    assert (program_dir / "settings.json").is_file()


def test_unwritable_settings_warn_and_allow_scan(qtbot, tmp_path, program_dir):
    from PIL import Image

    (program_dir / "settings.json").mkdir()
    Image.new("RGB", (4, 4)).save(tmp_path / "plain.png")
    for _ in range(2):
        window = launch(qtbot)
        window.directory.setText(str(tmp_path))
        window.start_button.click()
        qtbot.waitUntil(window.start_button.isEnabled)
        assert "无工作流: 1" in window.summary.text()
        assert window.preference_warning.isVisible()
        assert "无法保存偏好" in window.preference_warning.text()
        window.close()


def test_follow_system_tracks_application_palette(qapp, qtbot):
    from PySide6.QtGui import QColor, QPalette

    window = launch(qtbot)
    original = qapp.palette()
    changed = QPalette(original)
    changed.setColor(QPalette.Window, QColor("#345678"))
    try:
        window.theme.setCurrentText("深色")
        qapp.setPalette(changed)
        assert window.summary.palette().window().color() != QColor("#345678")
        window.theme.setCurrentText("跟随系统")
        assert window.summary.palette().window().color() == QColor("#345678")
        qapp.setPalette(original)
        qtbot.waitUntil(lambda: window.summary.palette().window().color() == original.window().color())
    finally:
        qapp.setPalette(original)
