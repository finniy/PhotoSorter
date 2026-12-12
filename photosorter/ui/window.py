from photosorter.recognition import faces
from photosorter.recognition import profiles as fp
import sqlite3
from .profile_editor import ProfileEditor, icon_for
from pathlib import Path
from collections import Counter
from threading import Event
from time import monotonic
from PyQt6.QtCore import QVariantAnimation, QSize
from .lazy_views import ThumbnailList, read_image
from PyQt6.QtWidgets import (QStackedWidget, QTreeWidget, QTreeWidgetItem,
                             QListWidget, QListWidgetItem, QListView, QSplitter)
from photosorter.core.library import Library
from photosorter.core.storage import JOURNAL, hide_existing_journal, save_batch, undo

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


def card(layout, icon, title, description, control):
    panel = QFrame()
    panel.setObjectName("card")
    row = QHBoxLayout(panel)
    row.setContentsMargins(16, 13, 18, 13)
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
    row.addWidget(control)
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
    sections = ["Главная", "Галерея", "Люди", "Дубликаты", "Настройки"]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("PhotoSorter • Сортировщик фото и видео")
        self.setAcceptDrops(True)
        self.resize(940, 720)
        self.root = self.library = self.task = None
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
        for _ in range(6):
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(9)
            self.stack.addWidget(page)
            self.pages.append(column)
        self.home()
        self.gallery()
        self.people()
        self.matches()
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
        self.recursive.setChecked(True)
        self.use_file.setChecked(True)
        self.switches[0].setChecked(True)
        self.open_page(0)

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
            ("\ue8c8", "Дубликаты", "Отложить лишние экземпляры одинаковых файлов"),
            ("\ue7f4", "Скриншоты", "По имени, размеру экрана и строкам текста"),
        ]
        for icon, title, detail in methods:
            switch = Switch(title)
            description = card(column, icon, title, detail, switch)
            if not self.switches:
                self.date_description = description
            self.switches.append(switch)
            switch.toggled.connect(self.method_changed)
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

    def change_sensitivity(self, level):
        try:
            fp.set_sensitivity(level)
        except (OSError, sqlite3.Error) as exc:
            self.face_level.blockSignals(True)
            self.face_level.setCurrentIndex(self.saved_level)
            self.face_level.blockSignals(False)
            QMessageBox.warning(self, "Не удалось сохранить настройку", str(exc))
            return
        self.saved_level = level
        if self.library and self.library.options[2]:
            self.reset()

    def matches(self):
        column = self.pages[3]
        self.match_info = label("")
        column.addWidget(self.match_info)
        splitter = QSplitter()
        self.groups = QListWidget()
        self.groups.currentRowChanged.connect(self.show_group)
        splitter.addWidget(self.groups)
        self.comparison = ThumbnailList()
        self.comparison.setIconSize(QSize(150, 124))
        self.comparison.itemDoubleClicked.connect(lambda item: self.show_photo(item.data(Qt.ItemDataRole.UserRole)))
        splitter.addWidget(self.comparison)
        splitter.setStretchFactor(1, 2)
        column.addWidget(splitter)

    def fill_matches(self):
        self.groups.clear()
        self.comparison.clear()
        self.group_data = []
        if not self.library:
            self.match_info.setText("Включите поиск дубликатов и запустите анализ.")
            return
        for number, photos in self.library.exact.items():
            self.group_data.append(photos)
            self.groups.addItem(f"Дубликаты {number:03}   ·   {len(photos)}")
        self.match_info.setText(f"Групп — {len(self.group_data)}. Двойной щелчок открывает файл.")
        self.groups.setCurrentRow(0)

    def show_group(self, index):
        self.comparison.clear()
        if index < 0:
            return
        for photo in self.group_data[index]:
            item = QListWidgetItem(str(photo.path.relative_to(self.root)))
            item.setData(Qt.ItemDataRole.UserRole, str(photo.path))
            self.comparison.addItem(item)

    def settings(self):
        column = self.scroll(self.pages[4])
        self.media_mode = QComboBox()
        self.media_mode.setAccessibleName("Тип файлов")
        self.media_mode.addItem("Фото и видео", "all")
        self.media_mode.addItem("Только фото", "photo")
        self.media_mode.addItem("Только видео", "video")
        self.media_mode.currentIndexChanged.connect(self.reset)
        column.addWidget(self.media_mode)
        self.video_hint = label("Видео сортируются только по дате и месту.")
        column.addWidget(self.video_hint)
        self.recursive = Switch("Вложенные папки")
        self.recursive.toggled.connect(self.reset)
        card(column, "\ue838", "Вложенные папки", "Искать фото и видео во всех подпапках", self.recursive)

        self.use_file = Switch("Использовать дату файла")
        self.use_file.setToolTip("При сортировке по дате используется для файлов без даты съёмки")
        self.use_file.toggled.connect(self.reset)
        card(column, "\ue787", "Использовать дату файла", "Для файлов без даты в метаданных", self.use_file)
        self.date_source = QComboBox()
        self.date_source.setAccessibleName("Источник даты файла")
        self.date_source.addItem("Дата изменения", "modified")
        self.date_source.addItem("Дата создания", "created")
        self.date_source.currentIndexChanged.connect(self.reset)
        column.addWidget(self.date_source)

        self.face_level = QComboBox()
        self.face_level.addItems(fp.LEVELS)
        try:
            self.saved_level = fp.sensitivity()
        except (OSError, sqlite3.Error):
            self.saved_level = 1
        self.face_level.setCurrentIndex(self.saved_level)
        self.face_level.currentIndexChanged.connect(self.change_sensitivity)
        card(column, "\ue716", "Распознавание лиц",
             "Максимальный поиск может давать больше ошибок.", self.face_level).setWordWrap(True)
        self.light = Switch("Светлая тема")
        card(column, "\ue706", "Светлая тема", "Переключить оформление приложения", self.light)
        self.light.toggled.connect(self.theme)
        column.addStretch()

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

    def preview(self):
        column = self.pages[5]
        self.summary = label("")
        self.summary.setWordWrap(True)
        column.addWidget(self.summary)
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
        self.summary.setText(f"{summary} Ошибок — {len(self.library.errors)}.")
        return True

    def open_page(self, index):
        if index == 5 and not self.fill_preview():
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
        if index == 3:
            self.fill_matches()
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
        self.path.setText(self.path.fontMetrics().elidedText(str(self.root), Qt.TextElideMode.ElideMiddle, 320))
        self.path.setToolTip(str(self.root))
        self.reset()
        self.open_page(0)
        try:
            hide_existing_journal(self.root)
        except OSError as exc:
            self.status.setText(f"Не удалось скрыть журнал сортировки — {exc}")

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
        for switch in self.switches[2:]:
            switch.setEnabled(mode != "video")
            switch.parentWidget().setVisible(mode != "video")
        flags = self.active_methods()
        self.date_description.setText("Год съёмки → город или страна" if all(flags[:2])
                                      else "Год и месяц съёмки из метаданных")
        self.video_hint.setVisible(mode != "photo")
        self.video_hint.setText("Видео сортируются только по дате и месту." if any(flags[:2])
                                else "Для обработки видео включите дату или место.")
        self.date_source.setVisible(self.use_file.isChecked())
        self.undo_button.setEnabled(bool(not self.busy and self.root and (self.root / OUTPUT / JOURNAL).is_file()))
        self.method_hint.setVisible(not any(flags))
        preview = self.stack.currentIndex() == 5
        self.start.setText("Сохранить копии" if preview else "Предпросмотр" if self.library else "Анализировать")
        self.start.setEnabled(bool(self.root and any(flags) and not self.busy and (not preview or self.plan)))

    def begin(self):
        if self.stack.currentIndex() == 5:
            self.run_task("save", lambda task: save_batch(self.library, self.plan, task))
        elif self.library:
            self.open_page(5)
        else:
            flags = self.active_methods()
            if flags[2] and not any(p.enabled and p.samples for p in self.read_people()):
                self.open_page(2)
                self.status.setText("Добавьте образцы или включите профиль человека для поиска.")
                return
            fallback = self.date_source.currentData() if self.use_file.isChecked() else None
            self.library = Library(self.root, flags[:3] + [self.recursive.isChecked(), fallback] + flags[3:] + [self.media_mode.currentData()])
            self.run_task("analysis", self.library.load)

    def undo_last(self):
        reply = QMessageBox.question(self, "Отмена последней сортировки",
            "Удалить неизменённые копии и ярлыки последней сортировки в этой папке? Исходные файлы сохранятся.")
        if reply == QMessageBox.StandardButton.Yes:
            self.run_task("undo", lambda task: undo(self.root, task))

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

    def statistics(self, task, lib):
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
        metrics = [("Файлов скопировано", task.done), ("Без копий", lib.total - task.done)]
        if lib.options[5]:
            metrics.append(("Лишних экземпляров", sum(len(g) - 1 for g in lib.exact.values())))
        if lib.options[6]:
            metrics.append(("Скриншотов", sum(p.screen for p in lib.photos.values())))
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
        column.addWidget(label(f"Создано копий — {task.copies}     ·     Ошибок — {len(lib.errors)}", "bold"))
        if lib.options[2]:
            people = {name for entry in self.plan for name in entry.people}
            column.addWidget(label(f"Найдено людей — {len(people)}     ·     Ярлыков — {task.shortcuts}"))
        if task.cancelled and task.copies:
            column.addWidget(label("Для удаления копий нажмите «Отменить сортировку» на главной."))
        row = QHBoxLayout()
        if lib.errors:
            row.addWidget(button("Ошибки", lambda: self.result("Ошибки", "Подробности обработки", lib.errors)))
        if task.copies:
            url = QUrl.fromLocalFile(str(lib.root / OUTPUT))
            row.addWidget(button("Открыть папку", lambda: QDesktopServices.openUrl(url)))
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
        if task.failure:
            self.reset()
            self.open_page(0)
            QMessageBox.warning(self, "Ошибка", task.failure)
            return
        if self.mode == "analysis" and not task.cancelled:
            lib = self.library
            self.analysis_time = task.elapsed
            if lib.raw:
                if lib.faces:
                    page = 2
                elif lib.exact:
                    page = 3
                else:
                    page = 5
                self.open_page(page)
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
            event.accept()
