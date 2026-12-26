from __future__ import annotations

import subprocess
import sys
from collections import Counter
from pathlib import Path
from enum import StrEnum
from PySide6.QtCore import Qt, QThreadPool, QTimer, Slot
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QSlider, QMainWindow, QPushButton,
                               QVBoxLayout, QWidget)

from .details import Details
from .directory_watch import DirectoryWatch
from .gallery import Gallery, MAX_SIZE, NAME_ROLE, SIZE_ROLE, TIME_ROLE
from . import preferences
from .output import copy_images, export_json, show_report
from .scanner import DetectionStatus, FORMATS, ScanScope, Traversal
from .scan_session import ScanSession
from .thumbnails import CacheClearJob, ThumbnailCache


class ScanState(StrEnum):
    RUNNING = "扫描中"
    FINISHED = "扫描完成"
    FAILED = "扫描未完成"
    CANCELLED = "扫描已取消（未完成）"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("ComfyUI 工作流扫描器")
        self.resize(1100, 600)
        self.setAcceptDrops(True)
        self.directory = QLineEdit()
        self.directory.setAcceptDrops(False)
        self.directory.setPlaceholderText("粘贴或拖入图片目录")
        browse = QPushButton("浏览…")
        browse.clicked.connect(self.choose_directory)
        start = QPushButton("开始扫描")
        start.clicked.connect(self.scan)
        self.start_button = start
        self.cancel_button = QPushButton("取消扫描")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_scan)
        row = QHBoxLayout()
        row.addWidget(self.directory)
        row.addWidget(browse)
        row.addWidget(start)
        row.addWidget(self.cancel_button)
        options = QHBoxLayout()
        self.formats = {label: QCheckBox(label) for label in FORMATS}
        self.recursive = QCheckBox("包含子目录")
        for option in [*self.formats.values(), self.recursive]:
            option.setChecked(True)
            options.addWidget(option)
        self.watch_directory = QCheckBox("监听所选目录")
        options.addWidget(self.watch_directory)
        options.addStretch()
        self.theme = QComboBox()
        self.theme.setAccessibleName("主题")
        self.theme.addItems(["跟随系统", "浅色", "深色"])
        self.theme.currentTextChanged.connect(self.apply_theme)
        options.addWidget(QLabel("主题"))
        options.addWidget(self.theme)
        self.clear_cache_button = QPushButton("清理缓存")
        self.clear_cache_button.clicked.connect(self.clear_thumbnail_cache)
        options.addWidget(self.clear_cache_button)
        self.statusBar()
        self.summary = QLabel("请选择目录并开始扫描")
        self.thumbnail_cache = ThumbnailCache(preferences.program_path().absolute().with_name("cache"))
        self.results = Gallery(thumbnail_loader=self.thumbnail_cache.loader())
        self.thumbnail_size = QSlider(Qt.Horizontal)
        self.thumbnail_size.setAccessibleName("缩略图大小")
        self.thumbnail_size.setRange(128, MAX_SIZE)
        self.thumbnail_size.valueChanged.connect(self.results.set_thumbnail_size)
        self.thumbnail_size.setValue(176)
        row.addWidget(QLabel("缩略图大小"))
        row.addWidget(self.thumbnail_size)
        self.scan_session = None
        self.scan_scope = None
        self.scan_timer = QTimer(self)
        self.scan_timer.setInterval(25)
        self.scan_timer.timeout.connect(self.drain_pending)
        self.watch_session = None
        self.watch_timer = QTimer(self, interval=100)
        self.watch_timer.timeout.connect(self.drain_watch)
        self.counts = Counter()
        layout = QVBoxLayout()
        layout.addLayout(row)
        layout.addLayout(options)
        self.preference_warning = QLabel("无法保存偏好设置，请检查程序目录写入权限。")
        self.preference_warning.hide()
        layout.addWidget(self.preference_warning)
        layout.addWidget(self.summary)
        self.watch_status = QLabel()
        self.watch_status.setWordWrap(True)
        self.watch_status.hide()
        layout.addWidget(self.watch_status)
        filters = QHBoxLayout()
        self.status_group = QButtonGroup(self)
        self.status_buttons = {}
        for label in ["全部", *(status.value for status in DetectionStatus)]:
            button = QPushButton(label)
            button.setCheckable(True)
            self.status_group.addButton(button)
            self.status_buttons[label] = button
            filters.addWidget(button)
        self.status_buttons["全部"].setChecked(True)
        self.status_group.buttonClicked.connect(self.filter_results)
        self.search_mode = QComboBox()
        self.search_mode.setAccessibleName("搜索范围")
        self.search_mode.addItem("文件名", False)
        self.search_mode.addItem("生成参数", True)
        filters.addWidget(self.search_mode)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索文件名")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_results)
        self.search_mode.currentIndexChanged.connect(self.filter_results)
        filters.addWidget(self.search)
        self.sort_field = QComboBox()
        self.sort_field.setAccessibleName("排序依据")
        self.sort_field.addItem("文件名", NAME_ROLE)
        self.sort_field.addItem("修改时间", TIME_ROLE)
        self.sort_field.addItem("文件大小", SIZE_ROLE)
        self.sort_direction = QComboBox()
        self.sort_direction.setAccessibleName("排序方向")
        self.sort_direction.addItems(["升序", "降序"])
        for combo in (self.sort_field, self.sort_direction):
            combo.currentIndexChanged.connect(self.sort_results)
            filters.addWidget(combo)
        self.sort_results()
        layout.addLayout(filters)
        self.no_matches = QLabel("没有匹配的图片，请调整状态或搜索关键词")
        self.no_matches.hide()
        layout.addWidget(self.no_matches)
        self.details = Details(self.results)
        content = QHBoxLayout()
        content.addWidget(self.results, 1)
        content.addWidget(self.details)
        layout.addLayout(content, 1)
        self.actions_layout = QHBoxLayout()
        self.selection_count = QLabel()
        self.actions_layout.addWidget(self.selection_count)
        self.actions_layout.addStretch()
        self.copy_images_button = QPushButton("复制图片…")
        self.copy_images_button.clicked.connect(self.copy_images)
        self.actions_layout.addWidget(self.copy_images_button)
        self.export_workflow_button = QPushButton("导出画布工作流…")
        self.export_workflow_button.clicked.connect(lambda: self.export_json(api=False))
        self.actions_layout.addWidget(self.export_workflow_button)
        self.export_prompt_button = QPushButton("导出执行数据…")
        self.export_prompt_button.clicked.connect(lambda: self.export_json(api=True))
        self.actions_layout.addWidget(self.export_prompt_button)
        self.copy_paths_button = QPushButton("复制路径")
        self.copy_paths_button.clicked.connect(self.copy_paths)
        self.actions_layout.addWidget(self.copy_paths_button)
        self.locate_button = QPushButton("定位原图")
        self.locate_button.clicked.connect(self.locate_image)
        self.actions_layout.addWidget(self.locate_button)
        layout.addLayout(self.actions_layout)
        self.results.selectionModel().selectionChanged.connect(self.update_selection)
        self.results.model().modelReset.connect(self.update_selection)
        self.update_selection()
        root = QWidget()
        root.setLayout(layout)
        self.setCentralWidget(root)
        self.restore_preferences()
        self.watch_directory.toggled.connect(self.update_watch)
        self.directory.textChanged.connect(self.invalidate_watch_scope)
        self.recursive.toggled.connect(self.invalidate_watch_scope)
        self.theme.currentTextChanged.connect(self.save_preferences)
        for option in self.formats.values():
            option.toggled.connect(self.save_preferences)
            option.toggled.connect(self.invalidate_watch_scope)
        self.directory.editingFinished.connect(self.save_preferences)

    def clear_thumbnail_cache(self):
        self.clear_cache_button.setEnabled(False)
        self.statusBar().showMessage("正在清理缩略图缓存…")
        self.thumbnail_cache.invalidate()
        self.results.pause_thumbnail_loading()
        job = CacheClearJob(self.thumbnail_cache)
        job.signals.finished.connect(self.thumbnail_cache_cleared, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    @Slot(bool)
    def thumbnail_cache_cleared(self, success):
        self.results.resume_thumbnail_loading(self.thumbnail_cache.loader())
        self.clear_cache_button.setEnabled(True)
        message = "缩略图缓存已清理" if success else "无法完全清理缩略图缓存，请检查程序目录写入权限。"
        self.statusBar().showMessage(message, 5000)

    def restore_preferences(self):
        settings = preferences.load_preferences()
        if isinstance(settings.get("theme"), str):
            self.theme.setCurrentText(settings["theme"])
        if isinstance(settings.get("directory"), str):
            self.directory.setText(settings["directory"])
        formats = settings.get("formats")
        if isinstance(formats, list) and all(isinstance(name, str) and name in FORMATS for name in formats):
            for name, box in self.formats.items():
                box.setChecked(name in formats)

    def save_preferences(self):
        saved = preferences.save_preferences({
            "theme": self.theme.currentText(),
            "directory": self.directory.text(),
            "formats": [name for name, box in self.formats.items() if box.isChecked()],
        })
        self.preference_warning.setVisible(not saved)

    def apply_theme(self, name):
        palette = QPalette()
        if name != "跟随系统":
            dark = name == "深色"
            background = QColor("#25282d" if dark else "#f5f6f8")
            foreground = QColor("#f5f6f8" if dark else "#202327")
            for role in (QPalette.Window, QPalette.Button):
                palette.setColor(role, background)
            palette.setColor(QPalette.Base, QColor("#17191d" if dark else "#ffffff"))
            for role in (QPalette.WindowText, QPalette.ButtonText, QPalette.Text):
                palette.setColor(role, foreground)
                palette.setColor(QPalette.Disabled, role, QColor("#888888"))
            palette.setColor(QPalette.Highlight, QColor("#185bb0"))
            palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
        self.setPalette(palette)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = event.mimeData().urls()[0].toLocalFile()
        self.directory.setText(str(Path(path)))
        event.acceptProposedAction()

    def export_json(self, *, api: bool):
        title = "导出执行数据" if api else "导出画布工作流"
        self.write_selection(title, export_json, api=api)

    def copy_images(self):
        self.write_selection("复制图片", copy_images)

    def write_selection(self, title, operation, **options):
        selection = self.results.selected_results()
        directory = QFileDialog.getExistingDirectory(self, f"{title}到")
        if directory:
            show_report(self, title, *operation(selection, Path(directory), **options))

    def copy_paths(self):
        paths = (str(result.path.absolute()) for result in self.results.selected_results())
        QApplication.clipboard().setText("\n".join(paths))

    def locate_image(self):
        result, = self.results.selected_results()
        try:
            subprocess.Popen(["explorer.exe", "/select,", str(result.path.absolute())])
        except OSError as error:
            self.statusBar().showMessage(f"无法打开资源管理器：{error}", 5000)

    def update_selection(self):
        count = len(self.results.selectedIndexes())
        self.copy_paths_button.setEnabled(count > 0)
        self.copy_images_button.setEnabled(count > 0)
        self.export_workflow_button.setEnabled(count > 0)
        self.export_prompt_button.setEnabled(count > 0)
        self.locate_button.setEnabled(count == 1)
        self.selection_count.setText(f"已选 {count} 张")

    def choose_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择目录", self.directory.text())
        if path:
            self.directory.setText(path)

    def scan(self) -> None:
        self.save_preferences()
        text = self.directory.text().strip().strip('"')
        directory = Path(text)
        try:
            if not text or not directory.is_dir():
                self.summary.setText("请选择有效目录")
                return
        except OSError:
            self.summary.setText(f"无法访问：{directory}")
            return
        extensions = frozenset(ext for label, box in self.formats.items() if box.isChecked()
                               for ext in FORMATS[label])
        if not extensions:
            self.summary.setText("请至少选择一种图片格式")
            return
        self.cancel_scan()
        self.stop_watch()
        self.results.clear()
        self.counts = Counter()
        self.update_summary(ScanState.RUNNING)
        self.start_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.traversal = Traversal()
        self.scan_scope = ScanScope(directory, extensions, self.recursive.isChecked())
        self.scan_session = ScanSession(self.scan_scope.paths(self.traversal))
        self.scan_timer.start()
        self.update_watch()

    def closeEvent(self, event):
        self.scan_scope = None
        self.stop_watch()
        self.details.clear()
        self.save_preferences()
        self.cancel_scan()
        super().closeEvent(event)

    def cancel_scan(self):
        if self.scan_session is not None:
            batch, _, _ = self.scan_session.drain(cancel=True)
            self.add_scan_batch(batch)
            self.scan_finished(ScanState.CANCELLED)

    def drain_pending(self):
        if self.scan_session is None:
            return
        batch, finished, error = self.scan_session.drain()
        self.add_scan_batch(batch)
        if finished:
            state = ScanState.FAILED if error is not None else ScanState.FINISHED
            self.scan_finished(state, error)

    def add_scan_batch(self, batch):
        if not batch:
            return
        self.counts.update(result.status for result in batch)
        self.results.add_results(batch)
        self.update_summary(ScanState.RUNNING)

    def invalidate_watch_scope(self):
        self.scan_scope = None
        self.update_watch()

    def stop_watch(self):
        self.watch_timer.stop()
        if self.watch_session is not None:
            self.watch_session.stop()
            self.watch_session = None

    def update_watch(self):
        enabled = self.watch_directory.isChecked()
        self.watch_status.setVisible(enabled)
        if not enabled or self.scan_scope is None or self.scan_session is not None:
            self.stop_watch()
            self.watch_status.setText("扫描成功后开始监听")
        elif self.watch_session is None:
            self.watch_session = DirectoryWatch(self.scan_scope, self.results.watched_revisions())
            self.watch_status.setText("监听中")
            self.watch_timer.start()

    def drain_watch(self):
        if self.watch_session is not None:
            changes, inaccessible = self.watch_session.drain()
            if changes:
                previous = self.results.apply_watch_changes(changes)
                self.counts.subtract(result.status for result in previous)
                self.counts.update(result.status for result in changes.values() if result is not None)
                self.details.show_selection()
                self.update_summary(ScanState.FINISHED)
            message = f"监听暂时无法访问：{inaccessible}" if inaccessible else "监听中"
            if self.watch_status.text() != message:
                self.watch_status.setText(message)

    def sort_results(self):
        order = Qt.DescendingOrder if self.sort_direction.currentIndex() else Qt.AscendingOrder
        self.results.proxy.setSortRole(self.sort_field.currentData())
        self.results.proxy.sort(0, order)

    def filter_results(self):
        label = self.status_group.checkedButton().text()
        status = None if label == "全部" else DetectionStatus(label)
        self.search.setPlaceholderText(f"搜索{self.search_mode.currentText()}")
        self.results.proxy.set_filter(status, self.search.text(), search_parameters=self.search_mode.currentData())
        self.update_matches()

    def update_matches(self):
        self.no_matches.setVisible(any(self.counts.values()) and not self.results.count())

    def update_summary(self, state):
        self.update_matches()
        self.summary.setText(f"{state}　已处理: {sum(self.counts.values())}　" + "　".join(
            f"{status.value}: {self.counts[status]}" for status in DetectionStatus))

    def scan_finished(self, state, error=None):
        message = state.value
        if state == ScanState.FINISHED:
            message = f"{message} {self.traversal.feedback(bool(self.counts))}".strip()
        elif state == ScanState.FAILED:
            message = f"{message}：{error}"
        self.update_summary(message)
        self.start_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.scan_timer.stop()
        self.scan_session = None
        if state != ScanState.FINISHED or self.traversal.inaccessible:
            self.scan_scope = None
        self.update_watch()


def main() -> None:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
