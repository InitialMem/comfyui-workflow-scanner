import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from comfyui_workflow_scanner import MainWindow


@pytest.fixture(autouse=True)
def program_dir(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("portable")
    monkeypatch.setattr(sys, "argv", [str(folder / "scanner.exe")])
    return folder


@pytest.fixture
def scan_selection(qtbot, tmp_path, monkeypatch):
    def scan():
        window = MainWindow()
        qtbot.addWidget(window)
        window.directory.setText(str(tmp_path))
        window.show()
        window.scan()
        qtbot.waitUntil(window.start_button.isEnabled)
        window.results.selectAll()
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path / "out"))
        return window

    return scan


@pytest.fixture
def output_report(qtbot):
    def run(window, button):
        qtbot.mouseClick(button, Qt.LeftButton)
        report = window.findChild(QMessageBox)
        assert report.isVisible()
        return report

    return run
