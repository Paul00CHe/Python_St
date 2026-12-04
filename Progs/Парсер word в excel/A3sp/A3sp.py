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


# Строгий шаблон для кодов внутри таблиц: ровно 3 цифры . ровно 4 цифры . ровно 3 цифры
CODE_PATTERN = re.compile(r"(?<!\d)\d{3}\.\d{4}\.\d{3}(?!\d)")

# Входной фильтр имен файлов (без расширения):
# XXXXX.362[1-5]XX.XXXX(или XXXXX)Y
FILENAME_PATTERN = re.compile(r"^\d{5}\.362[1-5]\d{2}\.\d{3,5}.*$")

# Отдельный паттерн для файлов 3623XX, у которых нужно отбросить 1-й столбец исходной таблицы
PATTERN_3623 = re.compile(r"^\d{5}\.3623\d{2}\.\d{3,5}.*$")

MARKER_SUMMARY = "сводные данные"
MARKER_COMMON = "общие сводные данные"
DEFAULT_MARKERS = (MARKER_SUMMARY, MARKER_COMMON)


def clean_and_extract(cells: List[str]) -> Tuple[List[str], List[str]]:
    """Очищает ячейки от кодов и возвращает (очищенные_ячейки, найденные_коды)."""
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


def merge_multiline_rows(
    raw_rows: List[List[str]], key_col_idx: int = 0
) -> List[List[str]]:
    """Объединяет строки с пустой ключевой ячейкой (key_col_idx) с предыдущей основной строкой."""
    merged_rows: List[List[str]] = []
    current_row: Optional[List[str]] = None
    current_codes: List[str] = []
    text_col_idx = 1  # Текст всегда дописываем во 2-й столбец (индекс 1)

    for cells in raw_rows:
        cleaned_cells, found_codes = clean_and_extract(cells)

        # Проверяем, заполнена ли ключевая ячейка (0 для 1-го столбца, 2 для 3-го столбца)
        is_main_row = (
            len(cleaned_cells) > key_col_idx and bool(cleaned_cells[key_col_idx])
        )

        if is_main_row:
            if current_row is not None:
                current_row.append(", ".join(current_codes))
                merged_rows.append(current_row)

            current_row = list(cleaned_cells)
            current_codes = list(found_codes)
        else:
            if current_row is not None:
                # Добавляем текст из 2-й ячейки (индекс 1), если она есть и не пустая
                if (
                    len(cleaned_cells) > text_col_idx
                    and len(current_row) > text_col_idx
                    and cleaned_cells[text_col_idx]
                ):
                    if current_row[text_col_idx]:
                        current_row[text_col_idx] = (
                            f"{current_row[text_col_idx]} {cleaned_cells[text_col_idx]}"
                        )
                    else:
                        current_row[text_col_idx] = cleaned_cells[text_col_idx]

                # Коды из дочерней строки тоже добавляем в общую копилку основной строки
                current_codes.extend(found_codes)
            else:
                current_row = list(cleaned_cells)
                current_codes = list(found_codes)

    if current_row is not None:
        current_row.append(", ".join(current_codes))
        merged_rows.append(current_row)

    return merged_rows


def extract_clean_row_cells(row, seen_tcs: set) -> List[str]:
    """Извлекает текст ячеек строки, очищая дубликаты от объединенных по вертикали/горизонтали ячеек Word."""
    result = []
    row_seen_tcs = set()
    for cell in row.cells:
        tc = cell._tc
        # Если эта XML-ячейка уже встречалась в предыдущих строках (вертикальное объединение)
        # или в этой же строке (горизонтальное объединение), считаем её пустой
        if tc in seen_tcs or tc in row_seen_tcs:
            result.append("")
        else:
            seen_tcs.add(tc)
            row_seen_tcs.add(tc)
            result.append(cell.text.strip().replace("\n", " "))
    return result


def word_tables_to_excel(
    docx_path: Path,
    excel_path: Path,
    markers: Tuple[str, ...] = DEFAULT_MARKERS,
) -> bool:
    doc = Document(docx_path)
    if not doc.tables:
        return False

    exported_count = 0
    valid_tables = []
    file_label = docx_path.stem

    # Проверяем, нужно ли отбрасывать первый столбец исходной таблицы
    drop_first_col = bool(PATTERN_3623.match(file_label))

    for table in doc.tables:
        raw_rows = []
        matched_marker: Optional[str] = None
        seen_tcs = set()

        for row in table.rows:
            # Сначала получаем сырой текст для проверки маркера
            raw_text_cells = [
                cell.text.strip().replace("\n", " ") for cell in row.cells
            ]

            if matched_marker is None:
                row_lower = " ".join(c.lower() for c in raw_text_cells)
                for m in sorted(markers, key=len, reverse=True):
                    if m.lower() in row_lower:
                        matched_marker = m.lower()
                        break

                if matched_marker is None:
                    continue

                # Строку с маркером НЕ включаем в результат —
                # она уже помечена, начинаем собирать данные со следующей строки.
                # Но её ячейки нужно «запомнить» в seen_tcs, чтобы не потерять
                # информацию об объединённых ячейках (если маркер был в объединённой
                # по вертикали ячейке, продолжение ниже не должно дублироваться).
                extract_clean_row_cells(row, seen_tcs)
                continue

            # Извлекаем ячейки без дублирования от объединений Word
            cells = extract_clean_row_cells(row, seen_tcs)

            # Для файлов 3623XX не берем первый столбец исходной таблицы
            if drop_first_col:
                cells = cells[1:]

            if not any(cells):
                continue

            raw_rows.append(cells)

        if raw_rows and matched_marker is not None:
            # Для "Общие сводные данные" проверяем 3-й столбец (индекс 2),
            # для "Сводные данные" — 1-й (индекс 0)
            key_idx = 2 if matched_marker == MARKER_COMMON.lower() else 0
            processed_rows = merge_multiline_rows(raw_rows, key_col_idx=key_idx)

            rows_with_filename = [
                [file_label] + row for row in processed_rows
            ]
            valid_tables.append(rows_with_filename)

    if not valid_tables:
        return False

    with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
        for idx, rows in enumerate(valid_tables, start=1):
            df = pd.DataFrame(rows)
            sheet_name = f"Таблица_{idx}"[:31]
            df.to_excel(writer, sheet_name=sheet_name, index=False, header=False)
            exported_count += 1

    return exported_count > 0


def process_folder(
    input_folder: str,
    output_folder: Optional[str] = None,
    markers: Tuple[str, ...] = DEFAULT_MARKERS,
) -> None:
    in_dir = Path(input_folder)
    out_dir = Path(output_folder) if output_folder else in_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    all_docx = [
        f
        for f in in_dir.iterdir()
        if f.is_file()
        and f.suffix.lower() == ".docx"
        and not f.name.startswith("~$")
    ]
    docx_files = [f for f in all_docx if FILENAME_PATTERN.match(f.stem)]

    if not docx_files:
        logger.warning(
            f"В папке '{in_dir}' не найдено файлов .docx, подходящих под шаблон."
        )
        return

    processed = 0
    markers_str = "' или '".join(markers)

    for docx_file in docx_files:
        excel_file = out_dir / docx_file.with_suffix(".xlsx").name
        try:
            if word_tables_to_excel(docx_file, excel_file, markers=markers):
                logger.info(f"[OK] {docx_file.name} -> {excel_file.name}")
                processed += 1
            else:
                logger.warning(
                    f"[Пропущен] {docx_file.name} (маркеры '{markers_str}' не найдены)"
                )
        except Exception as e:
            logger.error(f"[Ошибка] {docx_file.name}: {e}")

    logger.info(
        f"Готово! Обработано файлов: {processed} из {len(docx_files)} (всего .docx в папке: {len(all_docx)})"
    )


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        current_dir = Path(sys.executable).parent
    else:
        current_dir = Path(__file__).parent

    log_path = os.path.join(current_dir, "A3sp_log.txt")
    setup_logging(log_path)

    logger.info("=== Запуск обработки папки ===")
    process_folder(input_folder=str(current_dir), markers=DEFAULT_MARKERS)
    logger.info("=== Обработка завершена ===")
