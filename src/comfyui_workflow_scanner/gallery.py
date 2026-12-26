from collections import OrderedDict
from math import ceil, isqrt
from pathlib import Path

from PySide6.QtCore import (QAbstractListModel, QMimeData, QModelIndex, QObject, QRect, QRunnable,
                            QSize, QSortFilterProxyModel, Qt, QThreadPool, QTimer, QUrl, Signal, Slot)
from PySide6.QtGui import QColor, QDrag, QImage
from PySide6.QtWidgets import QListView, QStyle, QStyledItemDelegate

from .scanner import DetectionStatus, ScanResult, SourceRevision
from .thumbnails import MAX_SIZE, ThumbnailKey, load_thumbnail


NAME_ROLE = Qt.UserRole + 1
TIME_ROLE = Qt.UserRole + 2
SIZE_ROLE = Qt.UserRole + 3
MAX_IN_FLIGHT = 2
PREFETCH_DELAY_MS = 100
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_CACHE_ENTRIES = 1024
BADGES = {
    DetectionStatus.WORKFLOW: "#116644",
    DetectionStatus.PROMPT: "#875500",
    DetectionStatus.NONE: "#54616d",
    DetectionStatus.ERROR: "#ad2839",
}


class ThumbnailSignals(QObject):
    ready = Signal(object, object, object)


class GalleryModel(QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self._results: list[ScanResult] = []
        self._rows: dict[Path, int] = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._results)

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemIsDragEnabled if index.isValid() else flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        result = self._results[index.row()]
        if role == Qt.UserRole:
            return result
        if role == Qt.DisplayRole:
            return f"{result.path.name}　{result.status.value}"
        if role == NAME_ROLE:
            return result.path.name.casefold()
        if role == TIME_ROLE:
            return result.mtime_ns
        if role == SIZE_ROLE:
            return result.size_bytes

    def clear(self):
        self.beginResetModel()
        self._results.clear()
        self._rows.clear()
        self.endResetModel()

    def append(self, results):
        first = len(self._results)
        self.beginInsertRows(QModelIndex(), first, first + len(results) - 1)
        self._results.extend(results)
        self._rows.update((result.path, row) for row, result in enumerate(results, first))
        self.endInsertRows()

    def revisions(self):
        # A deferred read still belongs to the gallery, but the watcher must retry its revision.
        return {result.path: None if result.read_deferred else result.revision for result in self._results}

    def synchronize(self, changes: dict[Path, ScanResult | None]) -> list[ScanResult]:
        previous, additions, removals = [], [], []
        for path, result in changes.items():
            row = self._rows.get(path)
            if row is None:
                if result is not None:
                    additions.append(result)
                continue
            previous.append(self._results[row])
            if result is None:
                removals.append(row)
            else:
                self._results[row] = result
                index = self.index(row, 0)
                self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.UserRole, TIME_ROLE, SIZE_ROLE])
        if removals:
            self._remove_rows(removals)
        if additions:
            self.append(additions)
        return previous

    def _remove_rows(self, rows):
        rows.sort()
        first_removed = rows[0]
        while rows:
            first = last = rows.pop()
            while rows and rows[-1] == first - 1:
                first = rows.pop()
            self.beginRemoveRows(QModelIndex(), first, last)
            for result in self._results[first:last + 1]:
                del self._rows[result.path]
            del self._results[first:last + 1]
            self.endRemoveRows()
        for row in range(first_removed, len(self._results)):
            self._rows[self._results[row].path] = row


class ThumbnailJob(QRunnable):
    def __init__(self, ticket, result, size, load):
        super().__init__()
        self.ticket = ticket
        self.result = result
        self.size = size
        self.load = load
        self.signals = ThumbnailSignals()

    def run(self):
        try:
            image = self.load(self.result)
            image = image.scaled(self.size, self.size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            error = None
        except Exception as exc:
            image, error = None, str(exc) or "无法读取图片"
        self.signals.ready.emit(self.ticket, image, error)


class CardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        result = index.data(Qt.UserRole)
        selected = option.state & QStyle.State_Selected
        palette = option.palette
        painter.save()
        painter.fillRect(option.rect, palette.highlight() if selected else palette.base())
        rect = option.rect.adjusted(8, 8, -8, -8)
        preview = QRect(rect.topLeft(), QSize(rect.width(), rect.width()))
        painter.setPen(palette.highlightedText().color() if selected else palette.text().color())
        image, error = self.parent().thumbnail_for(result)
        if error:
            painter.drawText(preview, Qt.AlignCenter, "预览失败")
        elif image is None:
            painter.fillRect(preview, palette.alternateBase())
            painter.drawText(preview, Qt.AlignCenter, "等待缩略图")
        else:
            size = image.size()
            size.scale(preview.size(), Qt.KeepAspectRatio)
            target = QRect(preview.topLeft(), size)
            target.moveCenter(preview.center())
            painter.drawImage(target, image)
        text = option.fontMetrics.elidedText(result.path.name, Qt.ElideMiddle, rect.width())
        rect.setTop(preview.bottom() + 4)
        painter.drawText(rect, Qt.AlignCenter, text)
        badge = option.fontMetrics.boundingRect(result.status.value).adjusted(-7, -4, 7, 4)
        badge.moveTopLeft(preview.topLeft())
        painter.fillRect(badge, QColor(BADGES[result.status]))
        painter.setPen(Qt.white)
        painter.drawText(badge, Qt.AlignCenter, result.status.value)
        painter.restore()


class GalleryProxy(QSortFilterProxyModel):
    status = None
    query = ""
    search_parameters = False

    def data(self, index, role=Qt.DisplayRole):
        if role != Qt.ToolTipRole or not index.isValid():
            return super().data(index, role)
        result = super().data(index, Qt.UserRole)
        _, error = self.parent().thumbnail_for(result)
        lines = [str(result.path)]
        if result.diagnostic:
            lines.append(result.diagnostic)
        if error:
            lines.append(f"预览失败：{error}")
        return "\n".join(lines)

    def filterAcceptsRow(self, row, parent):
        result = self.sourceModel().index(row, 0, parent).data(Qt.UserRole)
        if self.status is not None and result.status != self.status:
            return False
        if not self.query:
            return True
        if self.search_parameters:
            return any(self.query in value for value in result.parameter_values)
        return self.query in result.path.name.casefold()

    def set_filter(self, status, query, *, search_parameters=False):
        if hasattr(self, "endFilterChange"):
            self.beginFilterChange()
        self.status = status
        self.query = query.casefold()
        self.search_parameters = search_parameters
        if hasattr(self, "endFilterChange"):
            self.endFilterChange(self.Direction.Rows)
        else:
            self.invalidateFilter()


class Gallery(QListView):
    def __init__(self, *, thumbnail_loader=load_thumbnail):
        super().__init__()
        self._thumbnail_loader = thumbnail_loader
        self._thumbnail_loading_paused = False
        self._thumbnail_generation = 0
        self._thumbnail_size = self._render_size = 176
        self._thumbnails = OrderedDict()
        self._thumbnail_bytes = 0
        self._in_flight = set()
        self._requested = set()
        self._visible = {}
        self._neighbors = {}
        self._refresh = QTimer(self, singleShot=True)
        self._refresh.timeout.connect(self._refresh_requests)
        self._prefetch = QTimer(self, singleShot=True, interval=PREFETCH_DELAY_MS)
        self._prefetch.timeout.connect(self._dispatch_requests)
        self.items = GalleryModel(self)
        self.proxy = GalleryProxy(self)
        self.proxy.setSourceModel(self.items)
        self.setModel(self.proxy)
        self.setViewMode(QListView.IconMode)
        self.setMovement(QListView.Static)
        self.setSelectionMode(QListView.ExtendedSelection)
        self.setDragDropMode(QListView.DragOnly)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setItemDelegate(CardDelegate(self))
        for signal in (self.proxy.rowsInserted, self.proxy.rowsRemoved, self.proxy.dataChanged, self.proxy.modelReset,
                       self.proxy.layoutChanged):
            signal.connect(self._viewport_changed)

    def set_thumbnail_size(self, size: int):
        self._thumbnail_size = size
        self.setGridSize(QSize(size + 16, size + 24 + self.fontMetrics().height()))
        self.doItemsLayout()
        self._viewport_changed()

    def _thumbnail_key(self, result):
        return ThumbnailKey(result.revision, self._render_size, result.read_deferred)

    def thumbnail_for(self, result):
        key = self._thumbnail_key(result)
        if key not in self._thumbnails:
            return None, None
        self._thumbnails.move_to_end(key)
        return self._thumbnails[key]

    def showEvent(self, event):
        super().showEvent(event)
        self._viewport_changed()

    def hideEvent(self, event):
        self._refresh.stop()
        self._prefetch.stop()
        self._visible.clear()
        self._neighbors.clear()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._viewport_changed()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self._viewport_changed()

    def _viewport_changed(self, *_):
        if not self._thumbnail_loading_paused and self.isVisible():
            self._refresh.start(0)
            self._prefetch.start()

    def _refresh_requests(self):
        viewport = self.viewport().rect()
        # IconMode wraps fixed-size cards in row order. Include one screen above and below.
        nearby = viewport.adjusted(0, -viewport.height(), 0, viewport.height())
        model = self.model()
        low, high = 0, model.rowCount()
        while low < high:
            row = (low + high) // 2
            if self.visualRect(model.index(row, 0)).bottom() < nearby.top():
                low = row + 1
            else:
                high = row
        visible, neighbors = {}, {}
        for row in range(low, model.rowCount()):
            index = model.index(row, 0)
            rect = self.visualRect(index)
            if rect.top() > nearby.bottom():
                break
            if rect.intersects(nearby):
                result = index.data(Qt.UserRole)
                group = visible if rect.intersects(viewport) else neighbors
                group[result.revision] = (result, rect)
        # Budget for a partially visible row so the resolution stays stable as it scrolls.
        grid = self.gridSize()
        columns = max(1, viewport.width() // max(1, grid.width()))
        rows = ceil(viewport.height() / max(1, grid.height())) + 1
        visible_slots = max(1, len(visible), columns * rows)
        render_size = min(self._thumbnail_size, isqrt(MAX_CACHE_BYTES // (4 * visible_slots)))
        if render_size < self._thumbnail_size:
            # Reserve space for neighboring cards when the visible set exceeds the budget.
            render_size = max(1, render_size * 9 // 10)
        if render_size != self._render_size:
            self._render_size = render_size
            self.viewport().update()
        self._visible = {self._thumbnail_key(item[0]): item for item in visible.values()}
        self._neighbors = {
            self._thumbnail_key(item[0]): item
            for item in sorted(neighbors.values(), key=lambda item: abs(item[1].center().y() - viewport.center().y()))
        }
        self._requested.clear()
        self._dispatch_requests()

    def _dispatch_requests(self):
        if self._thumbnail_loading_paused or self._refresh.isActive() or not self.isVisible():
            return
        for key, (result, _) in self._visible.items():
            if len(self._in_flight) >= MAX_IN_FLIGHT:
                return
            self._request(key, result)
        if self._in_flight or self._prefetch.isActive():
            return
        for key, (result, _) in self._neighbors.items():
            if self._request(key, result):
                break

    def _request(self, key, result):
        ticket = (self._thumbnail_generation, key)
        if key in self._thumbnails or ticket in self._in_flight or (key not in self._visible and key in self._requested):
            return False
        self._in_flight.add(ticket)
        self._requested.add(key)
        job = ThumbnailJob(ticket, result, key.render_size, self._thumbnail_loader)
        job.signals.ready.connect(self._thumbnail_ready, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job)
        return True

    @Slot(object, object, object)
    def _thumbnail_ready(self, ticket, image, error):
        self._in_flight.remove(ticket)
        generation, key = ticket
        if generation == self._thumbnail_generation and key.render_size == self._render_size:
            self._requested.add(key)
            self._store_thumbnail(key, image, error)
            if key in self._visible and not self._refresh.isActive():
                self.viewport().update(self._visible[key][1])
        self._dispatch_requests()

    def _store_thumbnail(self, key, image, error):
        self._thumbnails[key] = image, error
        self._thumbnail_bytes += image.sizeInBytes() if image is not None else 0
        while (self._thumbnail_bytes > MAX_CACHE_BYTES
               or len(self._thumbnails) > max(MAX_CACHE_ENTRIES, len(self._visible))):
            least_recent = next(iter(self._thumbnails))
            evicted_key = next((candidate for candidate in self._thumbnails
                                if candidate not in self._visible), least_recent)
            evicted, _ = self._thumbnails.pop(evicted_key)
            if evicted_key in self._visible and not self._refresh.isActive():
                self.viewport().update(self._visible[evicted_key][1])
            if evicted is not None:
                self._thumbnail_bytes -= evicted.sizeInBytes()

    def selected_results(self) -> list[ScanResult]:
        indexes = sorted(self.selectedIndexes(), key=lambda index: index.row())
        return [index.data(Qt.UserRole) for index in indexes]

    def startDrag(self, supported_actions):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(result.path.absolute()))
                      for result in self.selected_results()])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)

    def count(self):
        return self.model().rowCount()

    def clear(self):
        self._reset_thumbnails()
        self.items.clear()

    def pause_thumbnail_loading(self):
        self._thumbnail_loading_paused = True
        self._reset_thumbnails()
        self.viewport().update()

    def resume_thumbnail_loading(self, loader):
        self._thumbnail_loader = loader
        self._thumbnail_loading_paused = False

    def _reset_thumbnails(self):
        self._refresh.stop()
        self._prefetch.stop()
        self._thumbnail_generation += 1
        self._thumbnails.clear()
        self._thumbnail_bytes = 0
        self._visible.clear()
        self._neighbors.clear()
        self._requested.clear()

    def add_results(self, results: list[ScanResult]):
        if results:
            self.items.append(results)

    def watched_revisions(self) -> dict[Path, SourceRevision | None]:
        return self.items.revisions()

    def apply_watch_changes(self, changes: dict[Path, ScanResult | None]) -> list[ScanResult]:
        return self.items.synchronize(changes)
