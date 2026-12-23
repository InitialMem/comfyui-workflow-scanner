import json
from dataclasses import dataclass

from PIL import ImageOps
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QSize, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QSizePolicy, QTabWidget, QVBoxLayout, QWidget

from .scanner import ScanResult, open_image, require_current
from .parameters import generation_parameters


DETAIL_SIZE = (300, 180)
MAX_IN_FLIGHT = 2


@dataclass(frozen=True)
class PreviewRequest:
    result: ScanResult
    initial_viewport_limit: tuple[int, int] | None
    refresh: bool = False
    verify_only: bool = False


@dataclass(frozen=True)
class PreviewContent:
    properties: str
    image: QImage | None = None
    large: QImage | None = None
    parameters: str = ""
    workflow: str | None = None
    prompt: str | None = None


def load_preview(request: PreviewRequest) -> PreviewContent | None:
    result = request.result
    lines = [str(result.path), f"{result.size_bytes} 字节", result.status.value]
    if result.diagnostic:
        lines.append(result.diagnostic)
    image = large = None
    try:
        require_current(result)
        if request.verify_only:
            return None
        with open_image(result.path) as source:
            viewport_limit = request.initial_viewport_limit
            decode_size = tuple(edge * 2 for edge in viewport_limit) if viewport_limit else DETAIL_SIZE
            rotated = source.getexif().get(274) in (5, 6, 7, 8)
            width, height = source.size[::-1] if rotated else source.size
            source.thumbnail(decode_size[::-1] if rotated else decode_size)
            decoded = ImageQt(ImageOps.exif_transpose(source).convert("RGBA")).copy()
        require_current(result)
        lines[1] = f"{width} × {height}　{lines[1]}"
        image = decoded
        if viewport_limit:
            large = decoded
            if decoded.width() > DETAIL_SIZE[0] or decoded.height() > DETAIL_SIZE[1]:
                image = decoded.scaled(*DETAIL_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    except Exception as exc:
        image = large = None
        lines.append(f"预览失败：{exc}")
        if result.workflow is not None or result.prompt is not None:
            lines.append("生成参数和 JSON 来自上次扫描。")
    workflow, prompt = (
        json.dumps(value, ensure_ascii=False, indent=2) if value is not None else None
        for value in (result.workflow, result.prompt)
    )
    parameters = generation_parameters(result.prompt or {})
    return PreviewContent("\n".join(lines), image, large, parameters, workflow, prompt)


class PreviewSignals(QObject):
    ready = Signal(object, object)


class PreviewJob(QRunnable):
    def __init__(self, request):
        super().__init__()
        self.request = request
        self.signals = PreviewSignals()

    def run(self):
        try:
            content = load_preview(self.request)
        except Exception as exc:
            content = PreviewContent(f"{self.request.result.path}\n预览失败：{exc}")
        self.signals.ready.emit(self.request, content)


class PreviewImage(QLabel):
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.clear()

    def clear(self):
        super().clear()
        self.zoom = 1.0
        self.offset = QPointF()
        self.drag_position = None
        self.unsetCursor()

    def image_rect(self, pixmap):
        bounds = QRectF(self.contentsRect())
        size = pixmap.deviceIndependentSize()
        fit = min(1.0, bounds.width() / size.width(), bounds.height() / size.height())
        target = QRectF(QPointF(), size * (fit * self.zoom))
        x_limit = max(0, (target.width() - bounds.width()) / 2)
        y_limit = max(0, (target.height() - bounds.height()) / 2)
        offset = QPointF(
            max(-x_limit, min(x_limit, self.offset.x())),
            max(-y_limit, min(y_limit, self.offset.y())),
        )
        target.moveCenter(bounds.center() + offset)
        return target

    def paintEvent(self, event):
        pixmap = self.pixmap()
        if pixmap.isNull():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(self.image_rect(pixmap), pixmap, QRectF(pixmap.rect()))

    def move_image_center(self, center):
        self.offset = center - QRectF(self.contentsRect()).center()
        self.update()

    def wheelEvent(self, event):
        pixmap = self.pixmap()
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if pixmap.isNull() or not delta:
            event.ignore()
            return
        previous = self.image_rect(pixmap)
        steps = max(-10, min(10, delta / 120))
        zoom = max(0.2, min(8.0, self.zoom * 1.2 ** steps))
        anchor = event.position()
        center = anchor + (previous.center() - anchor) * (zoom / self.zoom)
        self.zoom = zoom
        self.move_image_center(center)
        event.accept()

    def mousePressEvent(self, event):
        pixmap = self.pixmap()
        if event.button() == Qt.LeftButton and not pixmap.isNull():
            target = self.image_rect(pixmap)
            bounds = self.contentsRect()
            if target.width() > bounds.width() or target.height() > bounds.height():
                self.drag_position = event.position()
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_position is None:
            super().mouseMoveEvent(event)
            return
        center = self.image_rect(self.pixmap()).center() + event.position() - self.drag_position
        self.drag_position = event.position()
        self.move_image_center(center)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self.drag_position is None:
            super().mouseReleaseEvent(event)
            return
        self.drag_position = None
        self.unsetCursor()
        event.accept()


class Details(QWidget):
    def __init__(self, gallery):
        super().__init__()
        self.setFixedWidth(320)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.properties = QLabel("选择图片查看详情")
        self.properties.setTextFormat(Qt.PlainText)
        self.properties.setWordWrap(True)
        self.properties.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.tabs = QTabWidget()
        self.parameters = QPlainTextEdit()
        self.parameters.setReadOnly(True)
        self.tabs.addTab(self.parameters, "生成参数")
        self.workflow = QPlainTextEdit()
        self.prompt = QPlainTextEdit()
        for view, title in ((self.workflow, "画布工作流 JSON"), (self.prompt, "执行数据 JSON")):
            view.setReadOnly(True)
            self.tabs.addTab(view, title)
        layout = QVBoxLayout(self)
        layout.addWidget(self.image)
        layout.addWidget(self.properties)
        layout.addWidget(self.tabs, 1)
        self.preview = QDialog(self)
        self.large = PreviewImage()
        QVBoxLayout(self.preview).addWidget(self.large)
        self.request = None
        self.pending = None
        self.in_flight = 0
        self.loading = False
        self.gallery = gallery
        gallery.selectionModel().selectionChanged.connect(self.show_selection)
        gallery.selectionModel().currentChanged.connect(self.show_selection)
        gallery.clicked.connect(self.refresh)
        gallery.doubleClicked.connect(self.enlarge)
        gallery.model().modelReset.connect(self.clear)
        self.preview.finished.connect(self.large.clear)

    def show_selection(self):
        selected = self.gallery.selectedIndexes()
        current = self.gallery.currentIndex()
        if selected:
            result = (current if current in selected else selected[0]).data(Qt.UserRole)
            if self.request is None or result is not self.request.result:
                self.display(result)
        elif self.request is not None:
            self.clear()

    def refresh(self, index):
        result = index.data(Qt.UserRole)
        if (self.request is not None and result is self.request.result and not self.loading
                and self.gallery.selectionModel().isSelected(index)):
            self.loading = True
            self.request = self.pending = PreviewRequest(
                result, None, refresh=True, verify_only=not self.image.pixmap().isNull())
            self.dispatch()

    def enlarge(self, index):
        self.display(index.data(Qt.UserRole), enlarge=True)

    def clear(self):
        self.request = self.pending = None
        self.loading = False
        self.preview.close()
        self.large.clear()
        self.show_content(PreviewContent("选择图片查看详情"))

    def display(self, result, enlarge=False):
        self.clear()
        self.loading = True
        self.properties.setText(f"{result.path}\n正在加载预览…")
        initial_viewport_limit = None
        if enlarge:
            screen = self.window().screen().availableSize()
            initial_viewport_limit = (int(screen.width() * .9), int(screen.height() * .85))
            self.large.setText("正在加载预览…")
            self.preview.setWindowTitle(result.path.name)
            self.preview.show()
            self.center_preview(self.large.sizeHint())
        self.request = self.pending = PreviewRequest(result, initial_viewport_limit)
        self.dispatch()

    def center_preview(self, image_size):
        margins = self.preview.layout().contentsMargins()
        padding = QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        self.preview.resize(image_size + padding)
        frame = self.preview.frameGeometry()
        frame.moveCenter(self.window().screen().availableGeometry().center())
        self.preview.move(frame.topLeft())

    def dispatch(self):
        if self.pending is None or self.in_flight >= MAX_IN_FLIGHT:
            return
        job = PreviewJob(self.pending)
        self.pending = None
        self.in_flight += 1
        job.signals.ready.connect(self.preview_ready, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)

    @Slot(object, object)
    def preview_ready(self, request, content):
        self.in_flight -= 1
        if request is self.request:
            self.loading = False
            if content is not None:
                self.show_content(content, preserve_tab=request.refresh)
                if content.image is None:
                    self.preview.close()
            if request.initial_viewport_limit and self.preview.isVisible():
                if content.large is None:
                    self.preview.close()
                else:
                    self.large.setPixmap(QPixmap.fromImage(content.large))
                    size = content.large.size()
                    limit = QSize(*request.initial_viewport_limit)
                    if size != size.boundedTo(limit):
                        size.scale(limit, Qt.KeepAspectRatio)
                    self.center_preview(size.expandedTo(QSize(1, 1)))
        self.dispatch()

    def show_content(self, content, *, preserve_tab=False):
        current_tab = self.tabs.currentIndex()
        self.properties.setText(content.properties)
        if content.image is None:
            self.image.clear()
        else:
            self.image.setPixmap(QPixmap.fromImage(content.image))
        for view, document in ((self.workflow, content.workflow), (self.prompt, content.prompt)):
            view.setPlainText(document or "")
            self.tabs.setTabEnabled(self.tabs.indexOf(view), document is not None)
        self.parameters.setPlainText(content.parameters)
        self.tabs.setTabVisible(self.tabs.indexOf(self.parameters), bool(content.parameters))
        if (preserve_tab and current_tab >= 0 and self.tabs.isTabVisible(current_tab)
                and self.tabs.isTabEnabled(current_tab)):
            self.tabs.setCurrentIndex(current_tab)
        elif content.parameters:
            self.tabs.setCurrentWidget(self.parameters)
        else:
            self.tabs.setCurrentWidget(self.workflow if content.workflow is not None else self.prompt)
