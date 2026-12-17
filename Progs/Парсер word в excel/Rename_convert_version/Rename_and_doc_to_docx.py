import logging
import sys
import os
import re
import shutil
import win32com.client
from pathlib import Path


logger = logging.getLogger(__name__)


def setup_logging(log_path):
    """Настраивает логгер модуля: файл + консоль."""
    if logger.handlers:          # уже настроен — ничего не делаем
        return logger

    logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_path, mode="w", encoding="utf-8")
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    logger.propagate = False     # чтобы не дублировалось через root
    return logger


def move_unaccounted_files(folder_path):
    """Шаг 1: Перемещение файлов с паттерном ZZ (кроме ВК/BK) и устаревших версий/дубликатов в 'Вне учета'."""
    unaccounted_folder = os.path.join(folder_path, "Вне учета")
    zz_pattern = re.compile(r"[a-zа-яё]{2}", re.IGNORECASE)
    vk_pattern = re.compile(r"[вb][кk]", re.IGNORECASE)
    version_pattern = re.compile(r"^(.*?)(\s*_[аa]\s*(\d+))$", re.IGNORECASE)

    # Этап 1.1: Отсеиваем файлы с паттерном ZZ (без ВК/BK)
    for filename in os.listdir(folder_path):
        file_path = os.path.join(folder_path, filename)
        if not os.path.isfile(file_path) or filename.startswith("~$"):
            continue

        name, ext = os.path.splitext(filename)
        if ext.lower() not in (".doc", ".docx"):
            continue

        if vk_pattern.search(name):
            continue

        if zz_pattern.search(name):
            os.makedirs(unaccounted_folder, exist_ok=True)
            shutil.move(file_path, os.path.join(unaccounted_folder, filename))
            logger.info(f"[Вне учета / Паттерн ZZ] Перемещен: {filename}")

    # Этап 1.2: Среди оставшихся файлов оставляем максимальную версию _аX (1..100) с приоритетом .docx
    groups = {}
    for filename in os.listdir(folder_path):
        file_path = os.path.join(folder_path, filename)
        if not os.path.isfile(file_path) or filename.startswith("~$"):
            continue

        name, ext = os.path.splitext(filename)
        ext_lower = ext.lower()
        if ext_lower not in (".doc", ".docx"):
            continue

        # Приоритет формата: 1 для .docx, 0 для .doc
        ext_priority = 1 if ext_lower == ".docx" else 0

        match = version_pattern.match(name)
        if match:
            base_part = match.group(1).strip()
            version_num = int(match.group(3))
            if 1 <= version_num <= 100:
                groups.setdefault(base_part.lower(), []).append((version_num, ext_priority, filename))
            else:
                groups.setdefault(name.strip().lower(), []).append((0, ext_priority, filename))
        else:
            # Файл без суффикса _аX считается базовой версией (уровень 0)
            groups.setdefault(name.strip().lower(), []).append((0, ext_priority, filename))

    for base_key, items in groups.items():
        if len(items) <= 1:
            continue

        # Находим лучший вариант в группе: сначала по номеру версии (ver), затем по формату (ext_priority)
        best_score = max((ver, prio) for ver, prio, _ in items)

        for ver, prio, filename in items:
            if (ver, prio) < best_score:
                file_path = os.path.join(folder_path, filename)
                if os.path.exists(file_path):
                    os.makedirs(unaccounted_folder, exist_ok=True)
                    shutil.move(file_path, os.path.join(unaccounted_folder, filename))
                    if ver == best_score[0]:
                        logger.info(f"[Вне учета / Дубликат .doc] Перемещен: {filename} (оставлен .docx)")
                    else:
                        logger.info(f"[Вне учета / Устаревшая версия] Перемещен: {filename} (оставлена версия А{best_score[0]})")


def convert_doc_to_docx(folder_path):
    """Шаг 2: Конвертация оставшихся .doc в .docx с сохранением оригиналов в backup_doc."""
    doc_files = [
        f for f in os.listdir(folder_path)
        if os.path.isfile(os.path.join(folder_path, f))
        and f.lower().endswith(".doc")
        and not f.startswith("~$")
    ]

    if not doc_files:
        return

    word = win32com.client.Dispatch("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    backup_folder = os.path.join(folder_path, "backup_doc")

    try:
        for filename in doc_files:
            doc_path = os.path.join(folder_path, filename)
            docx_path = os.path.splitext(doc_path)[0] + ".docx"

            logger.info(f"[Конвертация] Начата обработка: {filename}")
            try:
                doc = word.Documents.Open(doc_path)
                doc.SaveAs2(docx_path, FileFormat=16)
                doc.Close()

                if os.path.exists(docx_path):
                    os.makedirs(backup_folder, exist_ok=True)
                    shutil.move(doc_path, os.path.join(backup_folder, filename))
                    logger.info(f"[Конвертация] Успешно, оригинал в backup_doc: {filename}")
            except Exception as e:
                logger.error(f"[Ошибка конвертации] {filename}: {e}")
    finally:
        word.Quit()


def rename_docx_files(folder_path):
    """Шаг 3: Переименование .docx файлов по заданным шаблонам."""
    rename_pattern = re.compile(
        r"^(\d{5}\.\d{6}\.\d{3,5})\s*((\d{2}\s*([вb][кk])?)|([вb][кk]))?(?:\s*_[аa]\s*(\d+))?$",
        re.IGNORECASE
    )

    for filename in os.listdir(folder_path):
        file_path = os.path.join(folder_path, filename)
        if not os.path.isfile(file_path) or filename.startswith("~$"):
            continue

        name, ext = os.path.splitext(filename)
        if ext.lower() != ".docx":
            continue

        clean_name = name.strip()
        match = rename_pattern.match(clean_name)

        if not match:
            logger.warning(f"[Без изменений / Не подошел под маску] {filename}")
            continue

        base = match.group(1)          # Базовый код (12345.123456.12345)
        block = match.group(2)         # Блок целиком ('04ВК', '04 ВК', '04', 'ВК' или None)
        only_vk = match.group(5)       # Только 'ВК' без цифр (или None)
        suffix_num = match.group(6)    # Номер после _а ('2' или None)

        # Если нет блока после базового кода и нет версии _аX — имя уже в нужном виде
        if block is None and suffix_num is None:
            logger.warning(f"[Без изменений / Нет кода] {filename}")
            continue

        # Правило ВК без цифр (сохранено из вашей исходной логики)
        if only_vk:
            if suffix_num:
                logger.warning(f"[Без изменений / Правило ВК с версией] {filename}")
            else:
                logger.warning(f"[Без изменений / Правило ВК] {filename}")
            continue

        new_name = base

        if block:
            # Убираем лишние пробелы и приводим латинские B/K к кириллическим ВК
            clean_block = block.replace(" ", "").upper().replace("B", "В").replace("K", "К")
            if clean_block.endswith("ВК"):
                digits = clean_block[:2]
                new_name += f".{digits} ВК"
            else:
                new_name += f".{clean_block}"

        if suffix_num:
            new_name += f" А{suffix_num}"

        new_filename = new_name + ext
        new_path = os.path.join(folder_path, new_filename)

        if new_filename != filename:
            if os.path.exists(new_path):
                logger.warning(f"[Пропуск переименования] Файл {new_filename} уже существует.")
            else:
                os.rename(file_path, new_path)
                logger.info(f"[Переименован] {filename} -> {new_filename}")
        else:
            logger.warning(f"[Без изменений] {filename}")


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        current_dir = Path(sys.executable).parent
    else:
        current_dir = Path(__file__).parent

    log_path = os.path.join(current_dir, "Rename_and_doc_to_docx_log.txt")
    setup_logging(log_path)

    logger.info("=== Запуск обработки папки ===")
    move_unaccounted_files(current_dir)
    convert_doc_to_docx(current_dir)
    rename_docx_files(current_dir)
    logger.info("=== Обработка завершена ===")
