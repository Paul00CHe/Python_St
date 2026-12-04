import logging
import os
from pathlib import Path
import re
import sys
from typing import List, Optional, Tuple
from docx import Document
import pandas as pd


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


# Фильтр имен входных файлов (проверяется имя файла без расширения .docx):
# XXXXX.(363XXX | 364XXX | 484XXX | 06XXXX | 301XXX | 307XXX).XXX(или XXXX, или XXXXX)Y
FILENAME_PATTERN = re.compile(
    r"^\d{5}\.(?:363\d{3}|364\d{3}|484\d{3}|06\d{4}|301\d{3}|307\d{3})\.\d{3,5}.*$"
)

# Строгий шаблон: ровно 3 цифры . ровно 4 цифры . ровно 3 цифры
CODE_PATTERN = re.compile(r"(?<!\d)\d{3}\.\d{4}\.\d{3}(?!\d)")

# Разделы, которые пропускаются ПОЛНОСТЬЮ (вместе со всем содержимым до следующего раздела)
SKIP_SECTIONS_FULL = {
    "документация",
}

# Заголовки разделов, у которых удаляется ТОЛЬКО сама строка-заголовок, а позиции остаются
SKIP_HEADERS_ONLY = {
    "сборочные единицы",
    "стандартные изделия",
    "детали",
    "материалы",
    "комплексы",
    "комплекты",
}

# Все известные заголовки разделов (для определения границы конца раздела "Документация")
ALL_SECTION_HEADERS = SKIP_SECTIONS_FULL | SKIP_HEADERS_ONLY


def detect_section_header(cells: List[str]) -> Optional[str]:
    """
    Проверяет, является ли строка заголовком раздела.
    Возвращает нормализованное название раздела или None.
    """
    for cell in cells:
        cleaned = cell.lower().strip(" :._-–—")
        if cleaned in ALL_SECTION_HEADERS:
            return cleaned
    return None


def clean_and_extract(cells: List[str]) -> Tuple[List[str], List[str]]:
    """Вырезает коды 123.1234.123 из ячеек и возвращает (очищенные_ячейки, найденные_коды)."""
    found_codes = []
    cleaned_cells = []
    for cell in cells:
        matches = CODE_PATTERN.findall(cell)
        if matches:
            found_codes.extend(matches)
            cleaned_text = CODE_PATTERN.sub("", cell)
            cleaned_text = re.sub(r"\s{2,}", " ", cleaned_text).strip(" ,;-")
            cleaned_cells.append(cleaned_text)
        else:
            cleaned_cells.append(cell)
    return cleaned_cells, found_codes


def merge_multiline_rows(raw_rows: List[List[str]]) -> List[List[str]]:
    """
    Объединяет многострочные позиции.
    Разделители:
    1) Полностью пустая строка.
    2) Непустая первая ячейка в новой таблице (после удаления первых 2 столбцов и очистки).
    """
    merged_rows: List[List[str]] = []
    current_row: Optional[List[str]] = None
    current_codes: List[str] = []

    for cells in raw_rows:
        cleaned_cells, found_codes = clean_and_extract(cells)

        # Проверяем, есть ли данные хотя бы в одном столбце
        has_data = any(bool(c) for c in cleaned_cells) or bool(found_codes)

        # Условие 1: Полностью пустая строка — закрываем текущую позицию и сбрасываем буфер
        if not has_data:
            if current_row is not None:
                current_row.append(", ".join(current_codes))
                merged_rows.append(current_row)
                current_row = None
                current_codes = []
            continue

        # Условие 2: Проверяем первую ячейку уже в новой таблице (после удаления 2 столбцов и очистки)
        first_cell_not_empty = bool(cleaned_cells and cleaned_cells[0].strip())

        if current_row is None or first_cell_not_empty:
            if current_row is not None:
                current_row.append(", ".join(current_codes))
                merged_rows.append(current_row)

            current_row = list(cleaned_cells)
            current_codes = list(found_codes)
        else:
            # Дочерняя строка (первая ячейка новой таблицы пустая, но в других столбцах есть данные)
            if len(cleaned_cells) > len(current_row):
                current_row.extend([""] * (len(cleaned_cells) - len(current_row)))

            for col_idx, val in enumerate(cleaned_cells):
                if val:
                    if current_row[col_idx]:
                        current_row[col_idx] = f"{current_row[col_idx]} {val}"
                    else:
                        current_row[col_idx] = val

            current_codes.extend(found_codes)

    # Сохраняем последнюю позицию, если файл не закончился пустой строкой
    if current_row is not None:
        current_row.append(", ".join(current_codes))
        merged_rows.append(current_row)

    return merged_rows


def word_tables_to_excel(docx_path: Path, excel_path: Path) -> bool:
    doc = Document(docx_path)
    if not doc.tables:
        return False

    # Если таблица всего одна — берем её; если несколько — берем все, кроме последней
    target_tables = doc.tables if len(doc.tables) == 1 else doc.tables[:-1]
    file_label = docx_path.stem  # Имя файла без расширения

    collected_rows: List[List[str]] = []
    in_skipped_section = False

    for table_idx, table in enumerate(target_tables):
        table_rows = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            # Удаляем первые 2 столбца таблицы (пустые строки оставляем как разделители)
            trimmed_cells = cells[2:]
            table_rows.append(trimmed_cells)

        # У всех таблиц, кроме первой (table_idx > 0), удаляем первую строку (шапку)
        if table_idx > 0 and table_rows:
            table_rows = table_rows[1:]

        for row in table_rows:
            section = detect_section_header(row)
            if section is not None:
                # Встретили заголовок раздела: вставляем пустую строку-разделитель
                collected_rows.append([""] * len(row))

                if section in SKIP_SECTIONS_FULL:
                    in_skipped_section = True
                else:
                    in_skipped_section = False
                continue

            if in_skipped_section:
                continue

            collected_rows.append(row)

    if not collected_rows:
        return False

    processed_rows = merge_multiline_rows(collected_rows)
    if not processed_rows:
        return False

    all_combined_rows = [[file_label] + row for row in processed_rows]

    with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
        df = pd.DataFrame(all_combined_rows)
        df.to_excel(writer, sheet_name="Данные", index=False, header=False)

    return True


def process_folder(
    input_folder: str, output_folder: Optional[str] = None
) -> None:
    in_dir = Path(input_folder)
    out_dir = Path(output_folder) if output_folder else in_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    all_docx = [f for f in in_dir.glob("*.docx") if not f.name.startswith("~$")]
    if not all_docx:
        logger.warning(f"В папке '{in_dir}' не найдено файлов .docx.")
        return

    # Отбираем только файлы, подходящие под шаблон имени
    docx_files = [f for f in all_docx if FILENAME_PATTERN.match(f.stem)]
    skipped_by_name = len(all_docx) - len(docx_files)

    if skipped_by_name > 0:
        logger.info(f"Отфильтровано по имени файла (не подходят под шаблон): {skipped_by_name}")

    if not docx_files:
        logger.warning("Нет файлов .docx, удовлетворяющих заданному шаблону имени.")
        return

    processed = 0
    for docx_file in docx_files:
        excel_file = out_dir / docx_file.with_suffix(".xlsx").name
        try:
            if word_tables_to_excel(docx_file, excel_file):
                logger.info(f"[OK] {docx_file.name} -> {excel_file.name}")
                processed += 1
            else:
                logger.warning(f"[Пропущен] {docx_file.name} (таблицы не найдены или пусты)")
        except Exception as e:
            logger.error(f"[Ошибка] {docx_file.name}: {e}")

    logger.info(f"Готово! Обработано файлов: {processed} из {len(docx_files)}")


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        current_dir = Path(sys.executable).parent
    else:
        current_dir = Path(__file__).parent


    log_path = os.path.join(current_dir, "A4sp_log.txt")
    setup_logging(log_path)

    logger.info("=== Запуск обработки папки ===")
    process_folder(input_folder=str(current_dir))
    logger.info("=== Обработка завершена ===")
