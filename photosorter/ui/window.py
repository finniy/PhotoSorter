from photosorter.recognition import faces
from photosorter.recognition import profiles as fp
import shutil
import sqlite3
from .profile_editor import ProfileEditor, icon_for
from .segments import Segments, OptionsRow
from pathlib import Path
from collections import Counter
from threading import Event
from time import monotonic
from datetime import datetime
from photosorter.core.report import report_csv
from .preferences import read_settings, save_settings, saved_folder, save_bytes
from PyQt6.QtCore import QVariantAnimation, QSize, QTimer
from .lazy_views import ThumbnailList, read_image
from PyQt6.QtWidgets import (QStackedWidget, QTreeWidget, QTreeWidgetItem,
                             QListWidgetItem, QListView)
from photosorter.core.library import Library
from photosorter.core.storage import JOURNAL, hide_existing_journal, save_batch, undo, validate_destination

from PyQt6.QtCore import Qt, QThread, pyqtSignal, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame,
    QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from photosorter.core.media_formats import VIDEOS
from photosorter.core.sorter import OUTPUT

STYLE = """
QLineEdit, QListWidget, QTreeWidget { border: 1px solid #425667; border-radius: 10px; padding: 6px; selection-background-color: #345573; }
QPushButton#nav { text-align: left; background: transparent; padding: 12px; }
QPushButton#nav:hover, QPushButton#nav:checked { background: #20374c; color: #94cefa; }
QScrollArea { border: none; }
QToolTip { color: #10161f; background: #f1f5fb; }
QWidget { background: #10161f; color: #f1f5fb; font: 10.5pt 'Segoe UI'; }
QLabel, QCheckBox { background: transparent; }
QLabel#title { font-size: 25px; font-weight: 700; }
QLabel#bold { font-size: 16px; font-weight: 600; }
QLabel#sub { color: #abb9cb; font-size: 13px; }
QLabel#brand { color: #94cefa; font-weight: 700; letter-spacing: 2px; }
QLabel#glyph { font: 21px 'Segoe MDL2 Assets'; color: #94cefa; background: #20374c; border-radius: 12px; }
QFrame#card { background: #192330; border: 1px solid #293645; border-radius: 16px; }
QFrame#card:hover { border-color: #425667; }
QPushButton { background: #2a384a; border: none; border-radius: 10px; padding: 10px 18px; font-weight: 600; }
QPushButton:hover { background: #3a4b60; }
QPushButton#start { background: #94cefa; color: #10263a; padding: 14px; font-size: 16px; }
QPushButton#start:hover { background: #b5dfff; }
QPushButton:disabled, QPushButton#start:disabled { background: #263341; color: #99a9b9; }
QWidget#optionsRow { background: transparent; }
QFrame#segments { background: #10161f; border: 1px solid #293645; border-radius: 12px; }
QPushButton#segment { padding: 7px 6px; background: transparent; border: 1px solid transparent; border-radius: 8px; color: #abb9cb; }
QPushButton#segment:hover { background: #20374c; color: #f1f5fb; }
QPushButton#segment:checked { background: transparent; color: #112a40; }
QPushButton#segment:focus { border-color: #71869f; }
QComboBox { background: #2a384a; border: 1px solid #425667; border-radius: 7px; padding: 5px 10px; }
QComboBox QAbstractItemView { selection-background-color: #345573; }
QCheckBox { spacing: 9px; color: #c1ccda; }
QCheckBox::indicator { width: 14px; height: 14px; border: 2px solid #71869f; border-radius: 5px; background: #192330; }
QCheckBox::indicator:checked { background: #94cefa; border-color: #94cefa; }
QProgressBar { background: #293645; border: none; border-radius: 3px; }
QProgressBar::chunk { background: #94cefa; border-radius: 3px; }
"""


class Switch(QCheckBox):
    def __init__(self, title):
        super().__init__()
        self.position = 0.0
        self.slide = QVariantAnimation(self)
        self.slide.setDuration(145)
        self.slide.valueChanged.connect(self.move_knob)
        self.toggled.connect(self.animate)
        self.setAccessibleName(title)
        self.setFixedSize(50, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def animate(self, checked):
        self.slide.stop()
        self.slide.setStartValue(self.position)
        self.slide.setEndValue(float(checked))
        self.slide.start()

    def move_knob(self, value):
        self.position = value
        self.update()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("white") if self.hasFocus() else Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#94cefa" if self.isChecked() else "#445268"))
        painter.drawRoundedRect(1, 1, 48, 26, 13, 13)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#112a40" if self.isChecked() else "#eef3fa"))
        painter.drawEllipse(5 + round(20 * self.position), 5, 18, 18)


def label(text, style="sub"):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(style)
    return item


def card(layout, icon, title, description, control, options=None):
    panel = QFrame()
    panel.setObjectName("card")
    body = QVBoxLayout(panel)
    body.setContentsMargins(16, 13, 18, 13)
    body.setSpacing(0)
    row = QHBoxLayout()
    body.addLayout(row)
    row.setSpacing(14)
    glyph = label(icon, "glyph")
    glyph.setFixedSize(44, 44)
    glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
    row.addWidget(glyph)
    column = QVBoxLayout()
    column.setSpacing(2)
    column.addWidget(label(title, "bold"))
    detail = label(description)
    column.addWidget(detail)
    row.addLayout(column, 1)
    if control is not None:
        row.addWidget(control)
    if options is not None:
        body.addWidget(options)
    layout.addWidget(panel)
    return detail


def button(text, action, style=""):
    widget = QPushButton(text)
    widget.setObjectName(style)
    widget.clicked.connect(action)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def clock(seconds):
    seconds = int(seconds)
    return f"{seconds // 60:02}:{seconds % 60:02}"


class Cancelled(Exception):
    pass


class Task(QThread):
    progress = pyqtSignal(int, int, str, object, str)

    def __init__(self, action):
        super().__init__()
        self.action = action
        self.gate = Event()
        self.gate.set()
        self.cancelled = False
        self.done = self.copies = self.shortcuts = 0
        self.failure = ""
        self.errors = []
        self.stage = ""
        self.elapsed = 0

    def check(self):
        if not self.gate.is_set():
            start = monotonic()
            self.gate.wait()
            if QThread.currentThread() is self:
                self.paused += monotonic() - start
        if self.cancelled:
            raise Cancelled()

    def tick(self, i, total, stage, path):
        self.check()
        now = monotonic() - self.paused
        if stage != self.stage:
            self.stage = stage
            self.since = now
            self.last = 0
        if i == total or now - self.last > 0.18:
            self.last = now
            eta = clock((now - self.since) * (total - i) / (i - 1)) if i > 1 else "…"
            self.progress.emit(i, total, stage, path, eta)

    def run(self):
        start = monotonic()
        self.paused = 0
        try:
            self.action(self)
        except Cancelled:
            self.cancelled = True
        except Exception as exc:
            self.failure = str(exc) or type(exc).__name__
        self.elapsed = monotonic() - start - self.paused


def thumbnail(path, size=142):
    try:
        return QPixmap.fromImage(read_image(path, size))
    except (OSError, ValueError):
        return QPixmap()


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()


class Window(QWidget):
    sections = ["Главная", "Галерея", "Люди", "Настройки"]
    SETTINGS_PAGE = 3
    PREVIEW_PAGE = len(sections)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("PhotoSorter • Сортировщик фото и видео")
        self.setAcceptDrops(True)
        self.resize(940, 720)
        self.root = self.library = self.task = None
        self.destination = None
        self.busy = False
        self.gallery_paths = []
        self.nav = []
        self.switches = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 18, 24, 18)
        layout.setSpacing(22)
        menu = QVBoxLayout()
        menu.addWidget(label("  PHOTOSORTER", "brand"))
        menu.addSpacing(22)
        for i, title in enumerate(self.sections):
            tab = button(title, lambda checked, page=i: self.open_page(page), "nav")
            tab.setFixedWidth(150)
            tab.setCheckable(True)
            self.nav.append(tab)
            menu.addWidget(tab)
        menu.addStretch()
        self.undo_button = button("Отменить\nсортировку", self.undo_last)
        menu.addWidget(self.undo_button)
        layout.addLayout(menu)
        body = QVBoxLayout()
        body.setSpacing(10)
        layout.addLayout(body, 1)
        self.title = label("Сортировка фото и видео", "title")
        body.addWidget(self.title)
        self.choose = button("Выбрать", self.select)
        self.path = card(body, "\ue838", "Папка с фото и видео", "Перетащите папку сюда или выберите её", self.choose)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.pages = []
        for _ in range(len(self.sections) + 1):
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(9)
            self.stack.addWidget(page)
            self.pages.append(column)
        self.home()
        self.gallery()
        self.people()
        self.settings()
        self.preview()
        self.status = label("Оригиналы сохраняются. Копии появятся в папке «Отсортировано».")
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        self.progress_box = QWidget()
        row = QHBoxLayout(self.progress_box)
        row.setContentsMargins(0, 0, 0, 0)
        self.sample = QLabel()
        self.sample.setFixedSize(52, 48)
        self.sample.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.sample)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        row.addWidget(self.progress, 1)
        self.pause = button("Пауза", self.toggle_pause)
        self.stop = button("Отмена", self.cancel)
        row.addWidget(self.pause)
        row.addWidget(self.stop)
        body.addWidget(self.progress_box)
        self.progress_box.hide()
        self.start = button("Анализировать", self.begin, "start")
        body.addWidget(self.start)
        self.settings_path = fp.DATABASE.with_name("settings.json")
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(400)
        self.save_timer.timeout.connect(self.persist_settings)
        self.open_page(0)
        try:
            self.apply_settings(read_settings(self.settings_path))
        except (OSError, ValueError):
            self.apply_settings({})
            self.status.setText("Не удалось прочитать настройки. Использованы значения по умолчанию.")
        for switch in (*self.switches, self.damage, self.recursive, self.use_file, self.convert_heif, self.light):
            switch.toggled.connect(self.queue_settings)
        for combo in (self.media_mode, self.date_source):
            combo.currentIndexChanged.connect(self.queue_settings)

    def queue_settings(self):
        self.save_timer.start()

    def preferences(self):
        size = self.normalGeometry().size() if self.isMaximized() else self.size()
        return {
            "methods": [switch.isChecked() for switch in self.switches],
            "damage": self.damage.isChecked(),
            "recursive": self.recursive.isChecked(),
            "convert_heif": self.convert_heif.isChecked(),
            "use_file": self.use_file.isChecked(),
            "date_source": self.date_source.currentData(),
            "media_mode": self.media_mode.currentData(),
            "light": self.light.isChecked(),
            "width": size.width(), "height": size.height(),
            "maximized": self.isMaximized(),
            "source": str(self.root) if self.root else None,
            "destination": str(self.destination) if self.destination else None,
        }

    def persist_settings(self):
        self.save_timer.stop()
        try:
            save_settings(self.settings_path, self.preferences())
        except OSError as exc:
            self.status.setText(f"Не удалось сохранить настройки — {exc}")
            return False
        return True

    def apply_settings(self, values):
        methods = values.get("methods")
        if not isinstance(methods, list) or len(methods) != len(self.switches) or not all(
                isinstance(value, bool) for value in methods):
            methods = [True, False, False, False, False]
        for switch, checked in zip(self.switches, methods):
            switch.setChecked(checked)
        self.damage.setChecked(values.get("damage") is True)
        self.recursive.setChecked(values.get("recursive") is not False)
        self.convert_heif.setChecked(values.get("convert_heif") is True)
        self.use_file.setChecked(values.get("use_file") is not False)
        self.light.setChecked(values.get("light") is True)
        self.theme(self.light.isChecked())
        for combo, key in ((self.media_mode, "media_mode"), (self.date_source, "date_source")):
            value = values.get(key)
            combo.setCurrentIndex(max(0, combo.findData(value)) if isinstance(value, str) else 0)
        screen = self.screen().availableGeometry()
        width, height = values.get("width"), values.get("height")
        width = width if type(width) is int and width > 0 else 940
        height = height if type(height) is int and height > 0 else 720
        self.resize(min(width, screen.width()), min(height, screen.height()))
        if values.get("maximized") is True:
            self.setWindowState(Qt.WindowState.WindowMaximized)
        self.destination = saved_folder(values.get("destination"))
        source = saved_folder(values.get("source"))
        self.root = None
        self.path.setText("Перетащите папку сюда или выберите её")
        self.path.setToolTip("")
        if source and source.is_dir():
            self.set_folder(source)
        else:
            self.update_destination_label()
            self.reset()
            self.refresh_journal()
            if source:
                self.status.setText("Последняя исходная папка недоступна. Выберите папку с фото и видео.")

    def restore_defaults(self):
        reply = QMessageBox.question(self, "Сброс настроек",
            "Вернуть настройки по умолчанию и сбросить выбранные папки? Профили людей и файлы сохранятся.")
        if reply != QMessageBox.StandardButton.Yes:
            return
        self.showNormal()
        self.apply_settings({})
        if self.persist_settings():
            self.status.setText("Настройки по умолчанию восстановлены.")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "save_timer") and not self.isMinimized():
            self.queue_settings()

    def scroll(self, layout):
        area = QScrollArea()
        area.setWidgetResizable(True)
        panel = QWidget()
        inner = QVBoxLayout(panel)
        inner.setContentsMargins(0, 0, 10, 0)
        inner.setSpacing(8)
        area.setWidget(panel)
        layout.addWidget(area)
        return inner

    def home(self):
        column = self.scroll(self.pages[0])
        methods = [
            ("\ue787", "По дате", "Год и месяц съёмки из метаданных"),
            ("\ue707", "По месту", "По странам, в России — по крупным городам"),
            ("\ue716", "По людям", "По сохранённым образцам из раздела «Люди»"),
            ("\ue8c8", "Дубликаты", "Найдёт дубликаты фотографий и переместит их в отдельную папку"),
            ("\ue7f4", "Скриншоты", "Найдёт снимки экрана и переместит их в отдельную папку"),
        ]
        for icon, title, detail in methods:
            switch = Switch(title)
            description = card(column, icon, title, detail, switch)
            if title in ("Дубликаты", "Скриншоты"):
                description.setWordWrap(True)
            if not self.switches:
                self.date_description = description
            self.switches.append(switch)
            switch.toggled.connect(self.method_changed)
        self.damage = Switch("Поиск повреждённых фотографий")
        self.damage.toggled.connect(self.reset)
        card(column, "\ue7ba", "Поиск повреждённых фотографий",
             "Проверять структуру фото и собирать повреждённые файлы в отдельной папке.",
             self.damage).setWordWrap(True)
        column.addStretch()
        self.method_hint = label("Выберите хотя бы один способ сортировки")
        self.method_hint.setWordWrap(True)
        self.pages[0].addWidget(self.method_hint)

    def gallery(self):
        column = self.pages[1]
        self.filter = QComboBox()
        self.filter.addItems(["Все файлы", "Скриншоты", "Дубликаты", "Фото", "Видео"])
        self.filter.currentIndexChanged.connect(self.fill_gallery)
        column.addWidget(self.filter)
        self.grid = ThumbnailList()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setIconSize(QSize(142, 142))
        self.grid.setGridSize(QSize(165, 180))
        self.grid.itemDoubleClicked.connect(lambda item: self.show_photo(item.data(Qt.ItemDataRole.UserRole)))
        column.addWidget(self.grid)

    def show_photo(self, path):
        if Path(path).suffix.lower() in VIDEOS:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(Path(path).name)
        layout = QVBoxLayout(dialog)
        view = QLabel()
        view.setPixmap(thumbnail(path, min(850, int(self.height() * 0.85))))
        layout.addWidget(view)
        dialog.exec()

    def fill_gallery(self):
        self.grid.clear()
        if not self.library:
            return
        index = self.filter.currentIndex()
        self.gallery_paths = [p.path for p in self.library.photos.values()
                              if (True, p.screen, p.duplicate, not p.video, p.video)[index]]
        self.status.setText(f"Файлов в выборке — {len(self.gallery_paths)}. Двойной щелчок открывает файл.")
        for path in self.gallery_paths:
            item = QListWidgetItem(path.name)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(str(path))
            self.grid.addItem(item)

    def people(self):
        column = self.pages[2]
        row = QHBoxLayout()
        hint = label("Добавьте 3–5 фото каждого человека с разных ракурсов. "
                     "Имена, миниатюры и признаки лиц сохраняются на этом компьютере.")
        hint.setWordWrap(True)
        row.addWidget(hint, 1)
        row.addWidget(button("Добавить человека", lambda: self.edit_person(), "start"))
        column.addLayout(row)
        self.people_list = self.scroll(column)

    def read_people(self):
        try:
            return fp.profiles()
        except (OSError, sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(self, "Не удалось открыть профили", str(exc))
            return []

    def fill_people(self):
        clear(self.people_list)
        people = self.read_people()
        if not people:
            self.people_list.addWidget(label("Пока нет образцов. Поиск работает только для добавленных людей."))
        analyzed = self.library and getattr(self.library, "faces", {})
        counts = Counter(name for entry in self.library.plan() for name in entry.people) if analyzed else {}
        for person in people:
            panel = QFrame()
            panel.setObjectName("card")
            column = QVBoxLayout(panel)
            row = QHBoxLayout()
            row.addWidget(label(person.name, "bold"), 1)
            state = "В поиске" if person.enabled else "Не учитывать"
            if analyzed and person.enabled:
                state = f"Фото с ярлыками — {counts.get(person.name, 0)}"
            row.addWidget(label(state))
            row.addWidget(button("Изменить", lambda _, p=person: self.edit_person(p)))
            row.addWidget(button("Удалить", lambda _, p=person: self.remove_person(p)))
            column.addLayout(row)
            samples = QHBoxLayout()
            samples.addWidget(label(f"Образцы ({len(person.samples)})"))
            for _, data in person.samples:
                thumb = QLabel()
                thumb.setPixmap(icon_for(data).pixmap(45, 45))
                samples.addWidget(thumb)
            samples.addStretch()
            column.addLayout(samples)
            if analyzed and analyzed.get(person.name):
                hits = QHBoxLayout()
                hits.addWidget(label("Найденные лица"))
                for face in analyzed[person.name]:
                    picture = QLabel()
                    image = QImage(face.tobytes(), face.width, face.height, face.width * 3, QImage.Format.Format_RGB888)
                    picture.setPixmap(QPixmap.fromImage(image).scaledToWidth(60, Qt.TransformationMode.SmoothTransformation))
                    hits.addWidget(picture)
                hits.addStretch()
                column.addLayout(hits)
            self.people_list.addWidget(panel)
        self.people_list.addStretch()

    def profiles_changed(self):
        if self.library and self.library.options[2]:
            self.reset()
            self.status.setText("Профили изменены. Запустите анализ заново.")
        self.fill_people()

    def edit_person(self, profile=None):
        dialog = ProfileEditor(self, profile)
        accepted = dialog.exec()
        dialog.deleteLater()
        if accepted:
            self.profiles_changed()

    def remove_person(self, person):
        if QMessageBox.question(self, "Удаление профиля",
                f"Удалить профиль «{person.name}» и его образцы? Фотографии и готовые ярлыки сохранятся.") == QMessageBox.StandardButton.Yes:
            try:
                fp.delete_profile(person.id)
            except (OSError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "Не удалось удалить профиль", str(exc))
                return
            self.profiles_changed()

    def settings(self):
        column = self.scroll(self.pages[self.SETTINGS_PAGE])
        self.media_mode = Segments("Тип файлов", [
            ("Фото и видео", "all"), ("Только фото", "photo"), ("Только видео", "video")
        ])
        self.media_mode.currentIndexChanged.connect(self.reset)
        self.video_hint = card(column, "\ue91b", "Тип файлов", "Выберите файлы для обработки",
                               None, OptionsRow(self.media_mode))
        self.video_hint.setWordWrap(True)
        controls = QWidget()
        controls.setObjectName("destinationActions")
        controls.setStyleSheet("QWidget#destinationActions { background: transparent; }")
        actions = QHBoxLayout(controls)
        actions.setContentsMargins(0, 0, 0, 0)
        self.default_folder = button("Сбросить", lambda: self.set_destination(None))
        self.default_folder.setToolTip("Сохранять в исходной папке")
        actions.addWidget(self.default_folder)
        actions.addWidget(button("Выбрать…", self.choose_destination))
        self.destination_label = card(column, "\ue8b7", "Папка назначения", "", controls)
        self.destination_label.setMinimumWidth(0)
        self.destination_label.setWordWrap(True)
        self.update_destination_label()
        self.convert_heif = Switch("Конвертировать HEIC в JPEG")
        self.convert_heif.toggled.connect(self.conversion_changed)
        card(column, "\ueb9f", "Конвертировать HEIC в JPEG",
             "Сохранять копии HEIC и HEIF в формате JPEG. Оригиналы останутся без изменений.",
             self.convert_heif).setWordWrap(True)
        self.recursive = Switch("Вложенные папки")
        self.recursive.toggled.connect(self.reset)
        card(column, "\ue838", "Вложенные папки", "Искать фото и видео во всех подпапках", self.recursive)

        self.use_file = Switch("Использовать дату файла")
        self.use_file.setToolTip("При сортировке по дате используется для файлов без даты съёмки")
        self.date_source = Segments("Источник даты файла", [
            ("Дата изменения", "modified"), ("Дата создания", "created")
        ])
        self.date_source.currentIndexChanged.connect(self.reset)
        self.date_options = OptionsRow(self.date_source)
        card(column, "\ue787", "Использовать дату файла", "Если дата съёмки отсутствует",
             self.use_file, self.date_options)
        self.date_options.set_expanded(False)
        self.use_file.toggled.connect(self.date_options.set_expanded)
        self.use_file.toggled.connect(self.reset)

        self.light = Switch("Светлая тема")
        card(column, "\ue706", "Светлая тема", "Переключить оформление приложения", self.light)
        self.light.toggled.connect(self.theme)
        column.addWidget(button("Вернуть настройки по умолчанию", self.restore_defaults))
        column.addStretch()

    def conversion_changed(self, checked):
        if self.library:
            self.library.convert_heif = checked and self.media_mode.currentData() != "video"

    def theme(self, light):
        style = STYLE
        if light:
            for old, new in {"#10161f": "#f5f7fb", "#f1f5fb": "#162838", "#192330": "#ffffff",
                             "#293645": "#d9e3ed", "#abb9cb": "#516678", "#c1ccda": "#32495d",
                             "#2a384a": "#dce7f1", "#3a4b60": "#c7dae8", "#20374c": "#dceeff",
                             "#94cefa": "#24689d", "#10263a": "#ffffff", "#263341": "#e0e7ef",
                             "#99a9b9": "#566779", "#345573": "#bddffa"}.items():
                style = style.replace(old, new)
        QApplication.instance().setStyleSheet(style)

    @staticmethod
    def format_space(size):
        for scale, unit in ((10**12, "ТБ"), (10**9, "ГБ"), (10**6, "МБ"), (1000, "КБ")):
            if size >= scale:
                return f"{size / scale:.2f} {unit}".replace(".", ",")
        return f"{size} Б"

    def check_space(self):
        self.space_ok = False
        try:
            root = self.library.result_root
            free = shutil.disk_usage(root).free
            remaining = free - self.required_space
            self.space_free.setText(self.format_space(free))
            self.space_after.setText(self.format_space(remaining) if remaining >= 0 else "—")
            self.space_ok = remaining >= 0
            message = "✓ Места достаточно" if self.space_ok else (
                f"Не хватает {self.format_space(-remaining)}. Освободите место или смените папку в настройках.")
        except OSError:
            self.space_free.setText("—")
            self.space_after.setText("—")
            message = "Не удалось проверить свободное место. Проверьте диск и нажмите «Обновить»."
        self.space_status.setText(message)
        self.space_status.setStyleSheet("" if self.space_ok else
            ("color: #a32c20;" if self.light.isChecked() else "color: #ffaba0;"))
        self.refresh()
        return self.space_ok

    def preview(self):
        column = self.pages[self.PREVIEW_PAGE]
        self.summary = label("")
        self.summary.setWordWrap(True)
        column.addWidget(self.summary)
        self.space_ok = False
        panel = QFrame()
        panel.setObjectName("card")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 12, 16, 10)
        values = QHBoxLayout()
        self.space_needed = label("", "bold")
        self.space_free = label("", "bold")
        self.space_after = label("", "bold")
        for title, value in (("Необходимо ≈", self.space_needed), ("Свободно на диске", self.space_free),
                             ("После сортировки ≈", self.space_after)):
            field = QVBoxLayout()
            field.setSpacing(2)
            field.addWidget(label(title))
            field.addWidget(value)
            values.addLayout(field, 1)
        layout.addLayout(values)
        state = QHBoxLayout()
        self.space_status = label("", "normal")
        self.space_status.setWordWrap(True)
        state.addWidget(self.space_status, 1)
        state.addWidget(button("Обновить", self.check_space))
        layout.addLayout(state)
        column.addWidget(panel)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Папка назначения", "Копий", "Ярлыков"])
        self.tree.setColumnWidth(0, 340)
        self.tree.setColumnWidth(1, 80)
        column.addWidget(self.tree)
        column.addWidget(button("Вернуться к настройке", lambda: self.open_page(0)))

    def fill_preview(self):
        self.plan = self.library.plan()
        self.tree.clear()
        copies = Counter(entry.folder for entry in self.plan)
        shortcuts = Counter(folder for entry in self.plan for folder in entry.shortcuts)
        self.tree.setColumnHidden(2, not shortcuts)
        nodes = {}
        totals = Counter()
        for folder in sorted(copies.keys() | shortcuts.keys()):
            parent = self.tree
            current = Path()
            for part in (OUTPUT, *folder.parts):
                current /= part
                if current not in nodes:
                    nodes[current] = QTreeWidgetItem(parent, [part])
                parent = nodes[current]
                totals[current, 1] += copies[folder]
                totals[current, 2] += shortcuts[folder]
        for (key, column), count in totals.items():
            nodes[key].setText(column, str(count) if count else "—")
        self.tree.expandToDepth(1)
        if len(nodes) < 70:
            self.tree.expandAll()
        summary = f"Выбрано файлов — {len(self.plan)} из {self.library.total}."
        if shortcuts:
            summary += f" Ярлыков — {sum(shortcuts.values())}."
        if self.library.check_damage:
            damaged = sum(entry.photo.damaged for entry in self.plan)
            summary += f" Повреждённых фото — {damaged}."
        summary += f" Ошибок — {len(self.library.errors)}."
        if self.library.destination:
            summary += f"\nКопии будут сохранены в {self.library.result_root / OUTPUT}"
        self.required_space = 0
        conversions = 0
        for entry in self.plan:
            size = entry.photo.signature[0]
            if self.library.needs_jpeg(entry.photo):
                conversions += 1
                size = 2 * size + 65536
            self.required_space += ((size + 4095) // 4096) * 4096
        if conversions:
            summary += f"\nВ JPEG — {conversions}. Размер после конвертации рассчитан приблизительно."
        self.summary.setText(summary)
        links = sum(shortcuts.values())
        self.required_space += 4096 * links + 1024 * (len(self.plan) + links)
        self.space_needed.setText(self.format_space(self.required_space))
        hint = "Размер копий с оценкой места для ярлыков, журнала и округления до блоков 4 КБ."
        if conversions:
            hint += " Для JPEG заложен двойной размер оригинала и ещё 64 КБ на снимок."
        self.space_needed.setToolTip(hint)
        self.check_space()
        return True

    def open_page(self, index):
        if index == self.PREVIEW_PAGE and not self.fill_preview():
            return
        self.stack.setCurrentIndex(index)
        self.title.setText((["Сортировка фото и видео"] + self.sections[1:] + ["Предпросмотр"])[index])
        for i, tab in enumerate(self.nav):
            tab.setChecked(i == index)
        self.status.setText("Оригиналы сохраняются. Результат появится в папке «Отсортировано».")
        if index == 1:
            self.fill_gallery()
        if index == 2:
            self.fill_people()
        self.refresh()

    def select(self):
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку с фото и видео")
        if folder:
            self.set_folder(Path(folder))

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self.busy and len(urls) == 1 and urls[0].isLocalFile() and Path(urls[0].toLocalFile()).is_dir():
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self.busy:
            self.set_folder(Path(event.mimeData().urls()[0].toLocalFile()))
            event.acceptProposedAction()

    def set_folder(self, root):
        self.root = root.resolve()
        self.queue_settings()
        self.path.setText(self.path.fontMetrics().elidedText(str(self.root), Qt.TextElideMode.ElideMiddle, 320))
        self.path.setToolTip(str(self.root))
        self.update_destination_label()
        self.reset()
        self.open_page(0)
        self.refresh_journal()

    @property
    def result_root(self):
        return self.destination or self.root

    def update_destination_label(self):
        self.default_folder.setVisible(self.destination is not None)
        if self.destination is None:
            text = "Результат сохранится в подпапке «Отсортировано» внутри исходной папки."
        else:
            path = str(self.destination / OUTPUT)
            text = self.destination_label.fontMetrics().elidedText(path, Qt.TextElideMode.ElideMiddle, 245)
        self.destination_label.setText(text)
        self.destination_label.setToolTip(str(self.result_root / OUTPUT) if self.result_root else text)

    def choose_destination(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Где создать папку «Отсортировано»?", str(self.result_root or ""))
        if folder:
            self.set_destination(Path(folder))

    def set_destination(self, folder):
        if folder is not None:
            try:
                folder = folder.resolve(strict=True)
                validate_destination(folder, self.root)
            except (OSError, RuntimeError) as exc:
                QMessageBox.warning(self, "Папка назначения", str(exc))
                return
        self.destination = folder
        self.queue_settings()
        if self.library:
            self.library.destination = folder
        self.update_destination_label()
        self.refresh()
        self.refresh_journal()

    def refresh_journal(self):
        if not self.result_root:
            return
        try:
            validate_destination(self.result_root, self.root)
            hide_existing_journal(self.result_root)
        except OSError as exc:
            self.status.setText(str(exc))

    def method_changed(self, checked):
        place, people = self.switches[1:3]
        if checked and place.isChecked() and people.isChecked():
            other = people if self.sender() is place else place
            other.setChecked(False)
            return
        self.reset()

    def reset(self):
        self.library = None
        self.plan = []
        self.grid.clear()
        self.gallery_paths = []
        self.refresh()

    def active_methods(self):
        video_only = self.media_mode.currentData() == "video"
        return [switch.isChecked() and (i < 2 or not video_only)
                for i, switch in enumerate(self.switches)]

    def refresh(self):
        mode = self.media_mode.currentData()
        for switch in (*self.switches[2:], self.damage):
            switch.setEnabled(mode != "video")
            switch.parentWidget().setVisible(mode != "video")
        flags = self.active_methods()
        self.date_description.setText("Год съёмки → город или страна" if all(flags[:2])
                                      else "Год и месяц съёмки из метаданных")
        if mode == "photo":
            self.video_hint.setText("Обрабатываются только фотографии.")
        else:
            self.video_hint.setText("Видео сортируются только по дате и месту." if any(flags[:2])
                                    else "Для обработки видео включите дату или место.")
        self.convert_heif.setEnabled(mode != "video")
        self.undo_button.setEnabled(bool(not self.busy and self.result_root
                                         and (self.result_root / OUTPUT / JOURNAL).is_file()))
        active = any(flags) or (self.damage.isChecked() and mode != "video")
        self.method_hint.setVisible(not active)
        preview = self.stack.currentIndex() == self.PREVIEW_PAGE
        self.start.setText("Сохранить копии" if preview else "Предпросмотр" if self.library else "Анализировать")
        self.start.setEnabled(bool(self.root and active and not self.busy and (not preview or (self.plan and self.space_ok))))

    def begin(self):
        if self.stack.currentIndex() == self.PREVIEW_PAGE and (not self.plan or not self.check_space()):
            return
        if self.destination:
            try:
                validate_destination(self.destination, self.root)
            except OSError as exc:
                QMessageBox.warning(self, "Папка назначения", str(exc))
                return
        if self.stack.currentIndex() == self.PREVIEW_PAGE:
            self.run_task("save", lambda task: save_batch(self.library, self.plan, task))
        elif self.library:
            self.open_page(self.PREVIEW_PAGE)
        else:
            flags = self.active_methods()
            if flags[2] and not any(p.enabled and p.samples for p in self.read_people()):
                self.open_page(2)
                self.status.setText("Добавьте образцы или включите профиль человека для поиска.")
                return
            fallback = self.date_source.currentData() if self.use_file.isChecked() else None
            self.library = Library(self.root, flags[:3] + [self.recursive.isChecked(), fallback] + flags[3:] + [self.media_mode.currentData()],
                                   destination=self.destination,
                                   check_damage=self.damage.isChecked() and self.media_mode.currentData() != "video",
                                   convert_heif=self.convert_heif.isChecked() and self.media_mode.currentData() != "video")
            self.run_task("analysis", self.library.load)

    def undo_last(self):
        root = self.result_root
        try:
            validate_destination(root, self.root)
        except OSError as exc:
            QMessageBox.warning(self, "Папка назначения", str(exc))
            return
        reply = QMessageBox.question(self, "Отмена последней сортировки",
            f"Удалить неизменённые копии и ярлыки последней сортировки из папки\n{root / OUTPUT}?\n"
            "Исходные файлы сохранятся.")
        if reply == QMessageBox.StandardButton.Yes:
            self.run_task("undo", lambda task: undo(root, task))

    def run_task(self, mode, action):
        self.mode = mode
        self.busy = True
        self.task = Task(action)
        self.task.progress.connect(self.update_progress)
        self.task.finished.connect(self.finished)
        self.progress.setRange(0, 0)
        self.sample.clear()
        self.pause.setText("Пауза")
        self.pause.setEnabled(True)
        self.stop.setEnabled(True)
        self.progress_box.show()
        self.start.hide()
        self.status.setText("Подготовка…")
        for widget in [self.stack, self.choose, *self.nav]:
            widget.setEnabled(False)
        self.refresh()
        self.task.start()

    def toggle_pause(self):
        if self.task.gate.is_set():
            self.task.gate.clear()
            self.pause.setText("Продолжить")
            self.status.setText("Пауза после текущего файла")
        else:
            self.task.gate.set()
            self.pause.setText("Пауза")
            self.status.setText("Продолжаем…")

    def cancel(self):
        self.task.cancelled = True
        self.task.gate.set()
        self.pause.setEnabled(False)
        self.stop.setEnabled(False)
        self.status.setText("Остановка…")

    def update_progress(self, current, total, stage, path, eta):
        if not self.task.gate.is_set() or self.task.cancelled:
            return
        self.progress.setRange(0, total)
        self.progress.setValue(current)
        self.status.setText(f"{stage}  ·  {current} из {total}  ·  Осталось на этапе ≈ {eta}")
        if path:
            self.sample.setText(path.suffix[1:].upper())
            self.sample.setToolTip(str(path))

    def result(self, title, text, errors):
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        if errors:
            box.setDetailedText("\n".join(errors))
        box.addButton("Закрыть", QMessageBox.ButtonRole.RejectRole)
        box.exec()

    def export_report(self, dialog, task, lib, finished):
        name = finished.strftime("PhotoSorter_%Y-%m-%d_%H-%M-%S.csv")
        folder = lib.result_root / OUTPUT
        path, _ = QFileDialog.getSaveFileName(dialog, "Сохранить отчёт CSV", str(folder / name),
                                               "Таблица CSV (*.csv)")
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != ".csv":
            target = Path(path + ".csv")
            if target.exists() and QMessageBox.question(dialog, "Заменить отчёт?",
                    f"Файл {target.name} уже существует. Заменить его?") != QMessageBox.StandardButton.Yes:
                return
        try:
            save_bytes(target, report_csv(lib, task, self.plan, self.analysis_time, finished))
        except OSError as exc:
            QMessageBox.warning(dialog, "Не удалось сохранить отчёт", str(exc))
            return
        QMessageBox.information(dialog, "Отчёт сохранён", str(target))

    def statistics(self, task, lib):
        finished = datetime.now()
        dialog = QDialog(self)
        dialog.setWindowTitle("PhotoSorter")
        dialog.setMinimumWidth(490)
        column = QVBoxLayout(dialog)
        column.setContentsMargins(24, 24, 24, 24)
        column.setSpacing(12)
        column.addWidget(label("Остановлено" if task.cancelled else "Итоги сортировки", "title"))
        column.addWidget(label(f"Найдено файлов — {lib.total}     ·     Время работы — {clock(task.elapsed + self.analysis_time)}"))
        videos = sum(item.video for item in lib.photos.values())
        column.addWidget(label(f"Распознано фото — {len(lib.photos) - videos}     ·     Видео — {videos}"))
        metrics = [("Файлов скопировано", task.copies)]
        if lib.options[5]:
            metrics.append(("Дубликатов", sum(len(g) - 1 for g in lib.exact.values())))
        if lib.options[6]:
            metrics.append(("Скриншотов", sum(p.screen for p in lib.photos.values())))
        if lib.check_damage:
            metrics.append(("Повреждённых фотографий", sum(p.damaged for p in lib.photos.values())))
        for title, count in metrics:
            row = QHBoxLayout()
            row.addWidget(label(title, "normal"))
            row.addStretch()
            row.addWidget(label(str(count), "bold"))
            column.addLayout(row)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setRange(0, lib.total)
            bar.setValue(count)
            bar.setFixedHeight(6)
            column.addWidget(bar)
        column.addWidget(label(f"Ошибок — {len(lib.errors)}", "bold"))
        if lib.options[2]:
            people = {name for entry in self.plan for name in entry.people}
            column.addWidget(label(f"Найдено людей — {len(people)}     ·     Ярлыков — {task.shortcuts}"))
        if task.cancelled and task.copies:
            column.addWidget(label("Для удаления копий нажмите «Отменить сортировку» на главной."))
        row = QHBoxLayout()
        if lib.errors:
            row.addWidget(button("Ошибки", lambda: self.result("Ошибки", "Подробности обработки", lib.errors)))
        if task.copies:
            url = QUrl.fromLocalFile(str(lib.result_root / OUTPUT))
            row.addWidget(button("Открыть папку", lambda: QDesktopServices.openUrl(url)))
        row.addWidget(button("Сохранить отчёт CSV", lambda: self.export_report(dialog, task, lib, finished)))
        row.addWidget(button("Готово", dialog.accept, "start"))
        column.addLayout(row)
        dialog.exec()

    def finished(self):
        task = self.task
        self.busy = False
        self.progress_box.hide()
        self.start.show()
        for widget in [self.stack, self.choose, *self.nav]:
            widget.setEnabled(True)
        if task.failure and self.mode == "save" and not task.copies:
            self.open_page(self.SETTINGS_PAGE)
            QMessageBox.warning(self, "Не удалось сохранить копии",
                                f"Проверьте доступ на запись или выберите другую папку.\n{task.failure}")
            return
        if task.failure:
            self.reset()
            self.open_page(0)
            QMessageBox.warning(self, "Ошибка", task.failure)
            return
        if self.mode == "analysis" and not task.cancelled:
            lib = self.library
            self.analysis_time = task.elapsed
            if lib.raw:
                self.open_page(2 if lib.faces else self.PREVIEW_PAGE)
                self.status.setText(f"Проанализировано — {len(lib.raw)}. Скриншотов — "
                                    f"{sum(p.screen for p in lib.photos.values())}. Ошибок — {len(lib.errors)}.")
                return
            self.result("Результат анализа", "Нет доступных файлов для выбранных методов. Проверьте тип файлов и поиск во вложенных папках.", lib.errors)
        if self.mode == "save":
            self.statistics(task, self.library)
        if self.mode == "undo":
            self.result("Отмена сортировки", f"Удалено копий — {task.done}. Ярлыков — {task.shortcuts}. Ошибок — {len(task.errors)}.", task.errors)
        self.reset()
        self.open_page(0)
        self.status.setText("Остановлено" if task.cancelled else "Готово")

    def closeEvent(self, event):
        if self.busy:
            self.cancel()
            event.ignore()
        else:
            self.persist_settings()
            event.accept()
