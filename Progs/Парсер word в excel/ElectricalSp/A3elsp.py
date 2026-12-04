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


# Строгий шаблон для кодов внутри таблиц: zzz.zzzz.zzz (цифры 0-9)
CODE_PATTERN = re.compile(r"(?<!\d)\d{3}\.\d{4}\.\d{3}(?!\d)")

# Ветка 1: XXXXX.362676.XXXXY, где Y — любые символы, КРОМЕ сочетаний ПЭ, ТБ, ВК
FILENAME_MAIN_PATTERN = re.compile(
    r"^\d{5}\.362676\.\d{4}(?!.*(?:ПЭ|ТБ|ВК)).*$", re.IGNORECASE
)

# Ветка 2 (ВК): XXXXX.362676.XXXXY, где Y содержит ВК (и не содержит ПЭ, ТБ)
FILENAME_VK_PATTERN = re.compile(
    r"^\d{5}\.362676\.\d{4}(?!.*(?:ПЭ|ТБ))(?=.*ВК).*$", re.IGNORECASE
)

# Целевой кортеж маркеров (регистр при поиске не учитывается)
TARGET_MARKERS = (
    "сводные данные по креплению изделий",
    "сводные данные по заземлению изделий",
    "доизоляционные изделия",
)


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
    raw_rows: List[List[str]],
    key_col_indices: Tuple[int, ...] = (0,),
    text_col_idx: int = 1,
    require_codes: bool = False,
) -> List[List[str]]:
    """Объединяет многострочные записи (основная ветка).

    Новая основная запись начинается только если заполнены ВСЕ ячейки из key_col_indices.
    Текст дочерних строк дописывается в text_col_idx.
    Если require_codes=True, оставляет только строки с найденными кодами.
    """
    merged_rows: List[List[str]] = []
    current_row: Optional[List[str]] = None
    current_codes: List[str] = []

    def flush_row(row: Optional[List[str]], codes: List[str]) -> None:
        if row is None:
            return
        if require_codes and not codes:
            return
        row.append(", ".join(codes))
        merged_rows.append(row)

    for cells in raw_rows:
        cleaned_cells, found_codes = clean_and_extract(cells)

        is_main_row = all(
            len(cleaned_cells) > idx and bool(cleaned_cells[idx])
            for idx in key_col_indices
        )

        if is_main_row:
            flush_row(current_row, current_codes)
            current_row = list(cleaned_cells)
            current_codes = list(found_codes)
        else:
            if current_row is not None:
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

                current_codes.extend(found_codes)
            else:
                current_row = list(cleaned_cells)
                current_codes = list(found_codes)

    flush_row(current_row, current_codes)
    return merged_rows


def merge_vk_rows(raw_rows: List[List[str]]) -> List[List[str]]:
    """Склейка для ветки ВК: новая запись начинается при непустой 1-й ячейке.

    В дочерних строках (где 1-я ячейка пустая) склеиваются ВСЕ непустые столбцы.
    """
    merged_rows: List[List[str]] = []
    current_row: Optional[List[str]] = None

    for cells in raw_rows:
        if cells and cells[0]:
            # Начинаем новую запись при непустой 1-й ячейке
            if current_row is not None:
                merged_rows.append(current_row)
            current_row = list(cells)
        else:
            # 1-я ячейка пустая — дописываем все непустые столбцы к текущей записи
            if current_row is not None:
                # Выравниваем длину списка, если дочерняя строка длиннее
                if len(cells) > len(current_row):
                    current_row.extend([""] * (len(cells) - len(current_row)))

                for col_idx, val in enumerate(cells):
                    if val:
                        if current_row[col_idx]:
                            current_row[col_idx] = (
                                f"{current_row[col_idx]} {val}"
                            )
                        else:
                            current_row[col_idx] = val
            else:
                current_row = list(cells)

    if current_row is not None:
        merged_rows.append(current_row)

    return merged_rows


def is_merged_row(row) -> bool:
    """Проверяет, объединена ли строка горизонтально во всю ширину таблицы."""
    if len(row.cells) <= 1:
        return False
    unique_tcs = {cell._tc for cell in row.cells}
    return len(unique_tcs) == 1


def extract_clean_row_cells(row, seen_tcs: set) -> List[str]:
    """Извлекает текст ячеек строки, убирая дубликаты от объединенных ячеек Word."""
    result = []
    row_seen_tcs = set()
    for cell in row.cells:
        tc = cell._tc
        if tc in seen_tcs or tc in row_seen_tcs:
            result.append("")
        else:
            seen_tcs.add(tc)
            row_seen_tcs.add(tc)
            result.append(cell.text.strip().replace("\n", " "))
    return result


def process_vk_doc(doc: Document, file_label: str) -> List[List[List[str]]]:
    """Ветка для файлов ВК: берет 3-ю таблицу, склеивает по непустой 1-й ячейке все непустые столбцы."""
    if not doc.tables:
        return []

    first_table = doc.tables[2]
    seen_tcs = set()
    raw_rows: List[List[str]] = []

    for row in first_table.rows:
        cells = extract_clean_row_cells(row, seen_tcs)
        if not any(cells):
            continue
        raw_rows.append(cells)

    if not raw_rows:
        return []

    merged = merge_vk_rows(raw_rows)
    # Оставляем только записи с непустой первой ячейкой и добавляем имя файла
    extracted_rows = [
        [file_label] + row for row in merged if row and row[0]
    ]

    return [extracted_rows] if extracted_rows else []


def process_main_doc(
    doc: Document, file_label: str, markers: Tuple[str, ...]
) -> List[List[List[str]]]:
    """Основная ветка: пропускает первые 3 таблицы и разбирает разделы по объединенным строкам."""
    tables_to_process = doc.tables[3:]
    if not tables_to_process:
        return []

    valid_tables = []
    markers_lower = tuple(m.lower() for m in markers)

    for table in tables_to_process:
        processed_rows: List[List[str]] = []
        current_section_rows: List[List[str]] = []
        in_marker_section = False
        seen_tcs = set()

        def flush_section() -> None:
            if not current_section_rows:
                return
            processed_rows.extend(
                merge_multiline_rows(
                    current_section_rows,
                    key_col_indices=(0,),
                    text_col_idx=1,
                    require_codes=not in_marker_section,
                )
            )
            current_section_rows.clear()

        for row in table.rows:
            merged = is_merged_row(row)
            raw_text_cells = [
                re.sub(r"\s+", " ", cell.text).strip() for cell in row.cells
            ]
            row_lower = " ".join(c.lower() for c in raw_text_cells)

            cells = extract_clean_row_cells(row, seen_tcs)

            if merged:
                flush_section()
                in_marker_section = any(m in row_lower for m in markers_lower)
                continue

            if not any(cells):
                continue

            current_section_rows.append(cells)

        flush_section()

        if processed_rows:
            rows_with_filename = [
                [file_label] + row for row in processed_rows
            ]
            valid_tables.append(rows_with_filename)

    return valid_tables


def word_tables_to_excel(
    docx_path: Path,
    excel_path: Path,
    markers: Tuple[str, ...] = TARGET_MARKERS,
) -> bool:
    doc = Document(docx_path)
    if not doc.tables:
        return False

    file_label = docx_path.stem

    if FILENAME_VK_PATTERN.match(file_label):
        valid_tables = process_vk_doc(doc, file_label)
    else:
        valid_tables = process_main_doc(doc, file_label, markers)

    if not valid_tables:
        return False

    exported_count = 0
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
    markers: Tuple[str, ...] = TARGET_MARKERS,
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
    docx_files = [
        f
        for f in all_docx
        if FILENAME_MAIN_PATTERN.match(f.stem)
        or FILENAME_VK_PATTERN.match(f.stem)
    ]

    if not docx_files:
        logger.warning(
            f"В папке '{in_dir}' не найдено файлов .docx, подходящих под шаблон XXXXX.362676.XXXXY."
        )
        return

    processed = 0

    for docx_file in docx_files:
        excel_file = out_dir / docx_file.with_suffix(".xlsx").name
        try:
            if word_tables_to_excel(docx_file, excel_file, markers=markers):
                logger.info(f"[OK] {docx_file.name} -> {excel_file.name}")
                processed += 1
            else:
                logger.warning(
                    f"[Пропущен] {docx_file.name} (подходящих данных не найдено)"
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

    log_path = os.path.join(current_dir, "A3elsp_log.txt")
    setup_logging(log_path)

    logger.info("=== Запуск обработки папки ===")
    process_folder(input_folder=str(current_dir), markers=TARGET_MARKERS)
    logger.info("=== Обработка завершена ===")
