from PyQt6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLayout, QPushButton, QVBoxLayout, QWidget


class Segments(QFrame):
    currentIndexChanged = pyqtSignal(int)

    def __init__(self, title, choices):
        super().__init__()
        self.setObjectName("segments")
        self.setAccessibleName(title)
        self.values = [value for _, value in choices]
        self.group = QButtonGroup(self)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(2)
        for index, (name, _) in enumerate(choices):
            item = QPushButton(name)
            item.setObjectName("segment")
            item.setCheckable(True)
            item.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(item, index)
            row.addWidget(item, 1)
        self.group.button(0).setChecked(True)
        self.position = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(160)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self.move_selection)
        self.group.idToggled.connect(self.selection_changed)

    def currentData(self):
        return self.values[self.group.checkedId()]

    def findData(self, value):
        return self.values.index(value) if value in self.values else -1

    def setCurrentIndex(self, index):
        item = self.group.button(index)
        if item is not None:
            item.setChecked(True)

    def selection_changed(self, index, checked):
        if not checked:
            return
        self.animation.stop()
        if self.isVisible():
            self.animation.setStartValue(self.position)
            self.animation.setEndValue(float(index))
            self.animation.start()
        else:
            self.move_selection(float(index))
        self.currentIndexChanged.emit(index)

    def move_selection(self, value):
        self.position = value
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        left = int(self.position)
        right = min(left + 1, len(self.values) - 1)
        start = self.group.button(left).geometry()
        end = self.group.button(right).geometry()
        fraction = self.position - left
        rect = QRectF(start)
        rect.moveLeft(start.x() + fraction * (end.x() - start.x()))
        rect.setWidth(start.width() + fraction * (end.width() - start.width()))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#94cefa"))
        painter.drawRoundedRect(rect, 8, 8)


class OptionsRow(QWidget):
    def __init__(self, control):
        super().__init__()
        self.setObjectName("optionsRow")
        self.control = control
        layout = QVBoxLayout(self)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.addWidget(control, 0, Qt.AlignmentFlag.AlignTop)
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(170)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self.setMaximumHeight)
        self.animation.finished.connect(self.finish)

    def set_expanded(self, expanded):
        self.animation.stop()
        self.control.setEnabled(expanded)
        if not self.parentWidget().isVisible():
            self.setMaximumHeight(16777215)
            self.setVisible(expanded)
            return
        start = self.height() if self.isVisible() else 0
        self.setMaximumHeight(start)
        self.show()
        self.animation.setStartValue(start)
        self.animation.setEndValue(self.sizeHint().height() if expanded else 0)
        self.animation.start()

    def finish(self):
        self.setVisible(self.maximumHeight() > 0)
        self.setMaximumHeight(16777215)
