import csv
from io import StringIO


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def report_csv(lib, task, plan, analysis_time, finished):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(("Раздел", "Показатель", "Значение"))

    def row(section, key, value):
        if isinstance(value, float):
            value = f"{value:.2f}".replace(".", ",")
        writer.writerow((section, key, safe_cell(value)))

    row("Сортировка", "Дата и время", finished.strftime("%d.%m.%Y %H:%M:%S"))
    status = "Остановлена" if task.cancelled else "Завершена с ошибками" if lib.errors else "Завершена"
    row("Сортировка", "Статус", status)
    row("Сортировка", "Анализ, с", round(analysis_time, 2))
    row("Сортировка", "Копирование, с", round(task.elapsed, 2))
    row("Сортировка", "Всего, с", round(analysis_time + task.elapsed, 2))
    row("Файлы", "Найдено", lib.total)
    videos = sum(p.video for p in lib.photos.values())
    row("Файлы", "Обработано фотографий", len(lib.photos) - videos)
    row("Файлы", "Обработано видео", videos)
    row("Файлы", "Запланировано копий", len(plan))
    row("Файлы", "Создано копий", task.copies)
    row("Файлы", "Создано ярлыков", task.shortcuts)
    if lib.options[2]:
        row("Анализ", "Найдено людей", len({name for item in plan for name in item.people}))
    checks = (
        ("Дубликаты", lib.options[5], "duplicate"),
        ("Скриншоты", lib.options[6], "screen"),
        ("Повреждённые фотографии", lib.check_damage, "damaged"),
    )
    for title, enabled, field in checks:
        count = sum(getattr(p, field) for p in lib.photos.values()) if enabled else "Не проверялось"
        row("Анализ", title, count)
    row("Ошибки", "Количество", len(lib.errors))
    for number, error in enumerate(lib.errors, 1):
        row("Ошибки", str(number), error)
    return stream.getvalue().encode("utf-8-sig")
