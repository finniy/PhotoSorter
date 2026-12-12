from photosorter.recognition.faces import reference_faces
from photosorter.recognition.profiles import Profile, save_profile
from pathlib import Path
import re
import sqlite3

from PyQt6.QtCore import Qt, QThread, QSize
from PyQt6.QtGui import QPixmap, QIcon
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                             QPushButton, QVBoxLayout, QListView)

from photosorter.core.library import valid_name


def icon_for(data):
    pixmap = QPixmap()
    pixmap.loadFromData(data)
    return QIcon(pixmap)


class SampleReader(QThread):
    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.results = []
        self.errors = []

    def run(self):
        for path in self.paths:
            if self.isInterruptionRequested():
                return
            try:
                samples = reference_faces(path)
                if samples:
                    self.results.append((path, samples))
                else:
                    self.errors.append(f"{path.name} — лицо не найдено")
            except Exception as exc:
                self.errors.append(f"{path.name} — {exc}")


def image_list():
    grid = QListWidget()
    grid.setViewMode(QListView.ViewMode.IconMode)
    grid.setMovement(QListView.Movement.Static)
    grid.setResizeMode(QListView.ResizeMode.Adjust)
    grid.setIconSize(QSize(90, 90))
    grid.setGridSize(QSize(106, 112))
    return grid


def choose_face(parent, path, samples):
    if len(samples) == 1:
        return samples[0]
    dialog = QDialog(parent)
    dialog.setWindowTitle("Кого запомнить?")
    dialog.resize(510, 325)
    layout = QVBoxLayout(dialog)
    header = QLabel()
    header.setTextFormat(Qt.TextFormat.PlainText)
    header.setText(path.name)
    layout.addWidget(header)
    grid = image_list()
    for _, data in samples:
        grid.addItem(QListWidgetItem(icon_for(data), ""))
    grid.itemDoubleClicked.connect(dialog.accept)
    layout.addWidget(grid)
    row = QHBoxLayout()
    skip = QPushButton("Пропустить")
    skip.clicked.connect(dialog.reject)
    row.addWidget(skip)
    select = QPushButton("Выбрать лицо")
    select.setEnabled(False)
    grid.currentRowChanged.connect(lambda index: select.setEnabled(index >= 0))
    select.clicked.connect(dialog.accept)
    row.addWidget(select)
    layout.addLayout(row)
    accepted = dialog.exec()
    index = grid.currentRow()
    dialog.deleteLater()
    return samples[index] if accepted and index >= 0 else None


class ProfileEditor(QDialog):
    def __init__(self, parent, profile=None):
        super().__init__(parent)
        self.setWindowTitle("Изменить профиль" if profile else "Добавить человека")
        self.resize(620, 480)
        self.stopping = False
        self.pid = profile.id if profile else 0
        self.samples = list(profile.samples) if profile else []
        self.reader = None
        column = QVBoxLayout(self)
        column.setContentsMargins(22, 22, 22, 22)
        column.setSpacing(12)
        self.name = QLineEdit(profile.name if profile else "")
        self.name.setPlaceholderText("Имя человека")
        self.name.setMaxLength(80)
        column.addWidget(self.name)
        hint = QLabel("Выберите 3–5 фото с разными ракурсами и освещением. На групповом снимке укажите нужное лицо.")
        hint.setWordWrap(True)
        column.addWidget(hint)
        self.grid = image_list()
        column.addWidget(self.grid)
        row = QHBoxLayout()
        self.add = QPushButton("Добавить фото")
        self.add.clicked.connect(self.browse)
        row.addWidget(self.add)
        self.remove = QPushButton("Убрать образец")
        self.remove.clicked.connect(self.discard)
        row.addWidget(self.remove)
        column.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.enabled = QCheckBox("Учитывать при сортировке")
        self.enabled.setChecked(profile is None or profile.enabled)
        column.addWidget(self.enabled)
        actions = QHBoxLayout()
        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.save = QPushButton("Сохранить")
        self.save.setObjectName("start")
        self.save.clicked.connect(self.commit)
        actions.addWidget(self.save)
        column.addLayout(actions)
        self.grid.currentRowChanged.connect(self.refresh)
        self.rebuild()

    def rebuild(self):
        self.grid.clear()
        for index, (_, thumbnail) in enumerate(self.samples, 1):
            self.grid.addItem(QListWidgetItem(icon_for(thumbnail), str(index)))
        self.status.setText(f"Образцов — {len(self.samples)} из 10. Хранятся на этом компьютере.")
        self.refresh()

    def refresh(self):
        idle = self.reader is None
        self.remove.setEnabled(idle and self.grid.currentRow() >= 0)
        self.add.setEnabled(idle and len(self.samples) < 10)
        self.save.setEnabled(idle and bool(self.samples))

    def discard(self):
        self.samples.pop(self.grid.currentRow())
        self.rebuild()

    def browse(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Фотографии человека", "",
                                                "Фотографии (*.jpg *.jpeg *.png *.heic *.heif)")
        if not files:
            return
        if len(files) + len(self.samples) > 10:
            self.status.setText(f"Можно добавить ещё {10 - len(self.samples)} фото.")
            return
        self.reader = SampleReader([Path(f) for f in files])
        self.reader.finished.connect(self.collect)
        self.status.setText("Поиск лиц…")
        self.refresh()
        self.reader.start()

    def collect(self):
        reader = self.reader
        if self.stopping:
            self.reader = None
            self.reject()
            return
        for path, samples in reader.results:
            sample = choose_face(self, path, samples)
            if sample is None:
                continue
            if any(float(sample[0] @ v) > 0.99999 for v, _ in self.samples):
                reader.errors.append(f"{path.name} — образец уже добавлен")
                continue
            self.samples.append(sample)
        self.reader = None
        self.rebuild()
        if reader.errors:
            QMessageBox.information(self, "Пропущенные фото", "\n".join(reader.errors))

    def reject(self):
        if self.reader is not None:
            self.stopping = True
            self.reader.requestInterruption()
            self.status.setText("Остановка…")
            return
        super().reject()

    def commit(self):
        if self.reader is not None or not self.samples:
            return
        name = self.name.text().strip()
        if (not name or not valid_name(name) or name.casefold() in {"на проверку", "лица не найдены"}
                or re.fullmatch(r"человек\s+\d+", name, re.I)):
            self.status.setText("Введите имя, которое можно использовать для папки Windows.")
            return
        try:
            save_profile(Profile(self.pid, name, self.enabled.isChecked(), self.samples))
        except sqlite3.IntegrityError:
            self.status.setText("Такое имя уже есть. Добавьте фото в существующий профиль.")
            return
        except (ValueError, sqlite3.Error, OSError) as exc:
            self.status.setText(str(exc))
            return
        self.accept()
