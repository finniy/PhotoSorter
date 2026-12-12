from collections import OrderedDict
from pathlib import Path

from PyQt6.QtCore import QThreadPool, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon, QImage, QImageReader, QPixmap
from PyQt6.QtWidgets import QListWidget, QStyledItemDelegate, QStyleOptionViewItem

from photosorter.core.media_formats import HEIF, VIDEOS, heif_image, video_frame


def read_image(path, size):
    suffix = Path(path).suffix.lower()
    if suffix in HEIF or suffix in VIDEOS:
        image = video_frame(path, size) if suffix in VIDEOS else heif_image(path, size)
        return QImage(image.tobytes(), *image.size, QImage.Format.Format_RGB888).copy()
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    reader.setScaledSize(reader.size().scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio))
    return reader.read()


class VisibleDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        view = self.parent()
        path = index.data(Qt.ItemDataRole.UserRole)
        if path and path not in view.icons:
            view.request(path, index.row())
        super().paint(painter, option, index)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        view = self.parent()
        path = index.data(Qt.ItemDataRole.UserRole)
        option.features |= QStyleOptionViewItem.ViewItemFeature.HasDecoration
        option.decorationSize = view.iconSize()
        if path in view.icons:
            option.icon = view.icons[path]
            view.icons.move_to_end(path)


class ThumbnailList(QListWidget):
    ready = pyqtSignal(int, str, QImage)

    def __init__(self):
        super().__init__()
        self.icons = OrderedDict()
        self.pending = {}
        self.running = set()
        self.generation = 0
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.setItemDelegate(VisibleDelegate(self))
        self.setUniformItemSizes(True)
        self.ready.connect(self.accept_image)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dispatch)

    def clear(self):
        self.generation += 1
        self.pending.clear()
        self.icons.clear()
        super().clear()

    def request(self, path, row):
        if (self.generation, path) not in self.running:
            self.pending[path] = row
            if not self.timer.isActive():
                self.timer.start(15)

    def dispatch(self):
        while self.pending and len(self.running) < 2:
            path, row = self.pending.popitem()
            item = self.item(row)
            if not self.isVisible() or not item or not self.visualItemRect(item).intersects(self.viewport().rect()):
                continue
            key = (self.generation, path)
            self.running.add(key)
            self.pool.start(lambda job=key: self.decode(*job))

    def decode(self, generation, path):
        try:
            image = read_image(path, 150)
        except Exception:
            image = QImage()
        self.ready.emit(generation, path, image)

    def accept_image(self, generation, path, image):
        self.running.discard((generation, path))
        if generation == self.generation:
            self.icons[path] = QIcon(QPixmap.fromImage(image))
            if len(self.icons) > 160:
                self.icons.popitem(last=False)
            self.viewport().update()
        self.dispatch()
