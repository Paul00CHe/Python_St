import logging
import os
from pathlib import Path
import re
import shutil
import sys
from typing import List, Optional, Tuple
from docx import Document
import pandas as pd

logger = logging.getLogger(__name__)


def setup_logging(log_path):
    """Настраивает логгер модуля: файл + консоль."""
    if logger.handlers:  # уже настроен — ничего не делаем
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
    logger.propagate = False  # чтобы не дублировалось через root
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


def _normalize_for_marker(text: str) -> str:
    """Нормализует текст для сравнения с маркером:
    нижний регистр, ё → е, удаление служебных/нечитаемых символов,
    схлопывание пробелов.
    """
    lowered = text.lower().replace("ё", "е")
    cleaned = "".join(
        ch if (ch.isalnum() or ch.isspace()) else " "
        for ch in lowered
    )
    return " ".join(cleaned.split())


def _row_matches_marker(cells: List[str], marker: str) -> Optional[str]:
    """Проверяет строку на соответствие маркеру.

    Возвращает:
      'exact'   — вся строка (склеенные непустые ячейки) равна маркеру;
      'partial' — маркер содержится в строке;
      None      — совпадения нет.
    """
    marker_norm = _normalize_for_marker(marker)
    if not marker_norm:
        return None
    joined = _normalize_for_marker(
        " ".join(c for c in cells if not is_empty_cell(c))
    )
    if not joined:
        return None
    if joined == marker_norm:
        return "exact"
    if marker_norm in joined:
        return "partial"
    return None


def _find_marker_in_tables(
    tables,
    markers: Tuple[str, ...] = DEFAULT_MARKERS,
) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    """Ищет маркер в таблицах документа.
    Сначала — жёсткое совпадение (строка = маркер) по всем таблицам.
    Если не нашли — неполное (маркер содержится в строке).

    Возвращает (table_idx, row_idx, kind) или (None, None, None).
    """
    # Длинные маркеры проверяем первыми, чтобы "общие сводные данные"
    # не терялись на фоне "сводные данные".
    ordered_markers = sorted(markers, key=len, reverse=True)

    # Проход 1: жёсткое совпадение
    for t_idx, table in enumerate(tables):
        for r_idx, row in enumerate(table.rows):
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            for m in ordered_markers:
                if _row_matches_marker(cells, m) == "exact":
                    return t_idx, r_idx, "exact"

    # Проход 2: неполное совпадение
    for t_idx, table in enumerate(tables):
        for r_idx, row in enumerate(table.rows):
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            for m in ordered_markers:
                if _row_matches_marker(cells, m) == "partial":
                    return t_idx, r_idx, "partial"

    return None, None, None


SKIPPED_FOLDER_NAME = "Пропущено в A3sp"
# Ключевые слова, характерные для шапки таблицы (в нижнем регистре)
HEADER_KEYWORDS = (
    "позиция",
    "единицы",
    "общая",
    "наименование",
    "код материала",
    "масса, кг",
    "общая толщина",
    "расход материала",
    "этап, вид работ",
    "примечание",
    "констр. группа",
    "консрукторская группа",
    "строит. р-н",
    "строит. район",
    "блок",
    "секция",
    "технологический комплект",
    "код ед. изм.",
    "кол. ед. изм.",
    "код установки",
    "изготовление",
    "монтаж",
    "отм. шп.",
)
# Строка считается шапкой, если содержит >= HEADER_MIN_HITS таких слов
HEADER_MIN_HITS = 2
SECTION_MARKERS = ("изделия", "материалы")

def is_section_marker_row(cells: List[str]) -> bool:
    """Строка — заголовок раздела «Изделия» или «Материалы» (одна непустая ячейка)."""
    non_empty = [c.strip() for c in cells if not is_empty_cell(c)]
    if len(non_empty) != 1:
        return False
    text = non_empty[0].lower()
    return any(m in text for m in SECTION_MARKERS)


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


def is_empty_cell(cell: str) -> bool:
    """Ячейка пустая, если в ней нет ни одной буквы и ни одной цифры."""
    if not cell:
        return True
    return not any(ch.isalnum() for ch in cell)


def _is_empty_row(cells: List[str]) -> bool:
    """Пустая (ключевая) строка по п.2; последняя ячейка не учитывается.

    Пустой считается строка, если среди cells[:-1]:
      - все ячейки пусты; или
      - первая учитываемая ячейка непустая;
      - либо строка содержит SECTION_MARKERS.
    """
    if is_section_marker_row(cells):
        return True

    eval_cells = cells[:-1] if cells else []
    if not eval_cells:
        return True

    filled = [i for i, c in enumerate(eval_cells) if not is_empty_cell(c)]
    if not filled:
        return True

    if filled[0] == 0:
        return True

    return False


def merge_multiline_rows(
    raw_rows: List[List[str]],
    is_3623: bool = False,
    markers: Tuple[str, ...] = DEFAULT_MARKERS,
) -> List[List[str]]:
    merged_rows: List[List[str]] = []
    current_row: Optional[List[str]] = None
    current_codes: List[str] = []

    def flush():
        nonlocal current_row, current_codes
        if current_row is not None:
            current_row.append(", ".join(current_codes))
            merged_rows.append(current_row)
            current_row = None
            current_codes = []

    def is_marker_row(cells: List[str]) -> bool:
        for m in markers:
            if _row_matches_marker(cells, m) is not None:
                return True
        return False

    for cells in raw_rows:
        cleaned_cells, found_codes = clean_and_extract(cells)

        # DEFAULT_MARKERS — ключевая строка, но её содержимое не берём:
        # закрываем предыдущую сборку и открываем новую пустую.
        if is_marker_row(cleaned_cells):
            flush()
            current_row = [""] * len(cleaned_cells)
            current_codes = []
            continue

        # «Кодовая» строка (п.3) — только среди cells[:-1]
        had_codes_eval = (
            any(cleaned_cells[i] != cells[i] for i in range(len(cells) - 1))
            if len(cells) > 1 else False
        )

        # SECTION_MARKERS — структурная пустая ключевая строка
        if is_section_marker_row(cleaned_cells):
            flush()
            current_row = [""] * len(cleaned_cells)
            current_codes = []
            continue

        if is_3623:
            # П.4 + «игнорировать последнюю»: 2+ заполненных среди cells[:-1]
            eval_raw = cells[:-1] if cells else []
            filled_raw = sum(1 for c in eval_raw if not is_empty_cell(c))
            is_key = filled_raw >= 2
        else:
            # П.1–3 + «игнорировать последнюю»
            is_key = (not had_codes_eval) and _is_empty_row(cleaned_cells)

        if is_key:
            flush()
            current_row = list(cleaned_cells)
            current_codes = list(found_codes)
            continue

        # Дочерняя строка — сливаем в текущую ключевую
        if current_row is None:
            current_row = [""] * len(cleaned_cells)
            current_codes = []

        max_len = max(len(cleaned_cells), len(current_row))
        if len(current_row) < max_len:
            current_row.extend([""] * (max_len - len(current_row)))

        for i, cell_text in enumerate(cleaned_cells):
            if is_empty_cell(cell_text):
                continue
            if i < len(current_row) and not is_empty_cell(current_row[i]):
                current_row[i] = f"{current_row[i].strip()} {cell_text.strip()}"
            else:
                current_row[i] = cell_text.strip()

        current_codes.extend(found_codes)

    flush()
    return merged_rows


def remove_empty_rows(rows: List[List[str]]) -> List[List[str]]:
    """Удаляет полностью пустые строки из результата склейки."""
    return [row for row in rows if any(c and c.strip() for c in row)]


def extract_clean_row_cells(row, seen_tcs: set) -> List[str]:
    result = []
    row_seen_tcs = set()
    for cell in row.cells:
        tc = cell._tc
        if tc in seen_tcs or tc in row_seen_tcs:
            result.append("")
        else:
            seen_tcs.add(tc)
            row_seen_tcs.add(tc)
            text = cell.text.replace("\xa0", " ").replace("\t", " ").replace("\n", " ")
            text = " ".join(text.split())
            if is_empty_cell(text):
                text = ""
            result.append(text)
    return result


def is_header_row(cells: List[str]) -> bool:
    joined = " ".join(c.lower() for c in cells if not is_empty_cell(c))
    hits = sum(1 for kw in HEADER_KEYWORDS if kw in joined)
    return hits >= HEADER_MIN_HITS

def is_column_number_row(cells: List[str]) -> bool:
    tokens = []
    for c in cells:
        if is_empty_cell(c):
            continue
        for part in c.replace("\xa0", " ").split():
            if is_empty_cell(part):
                continue
            tokens.append(part)
    if len(tokens) < 2:
        return False
    for t in tokens:
        s = t.rstrip(".")
        if not s.isdigit():
            return False
        if not (1 <= int(s) <= 50):
            return False
    return True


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

    # Файловый флаг: 3623 → первый столбец отбрасывается всегда
    drop_first_col = bool(PATTERN_3623.match(file_label))

    # Самая последняя таблица в документе всегда отбрасывается.
    tables = list(doc.tables)
    if len(tables) <= 1:
        return False
    tables = tables[:-1]

    # Ищем строку-маркер: сначала жёсткое совпадение по всему документу,
    # если не нашли — неполное.
    marker_t_idx, marker_r_idx, _marker_kind = _find_marker_in_tables(
        tables, markers
    )
    if marker_t_idx is None:
        return False

    for t_idx, table in enumerate(tables):
        # Для 3623 — всегда. Для остальных — если в первой строке
        # первого столбца стоит "Номер строки".
        table_drop_first_col = drop_first_col
        if not table_drop_first_col and table.rows:
            first_row_cells = [
                cell.text.strip().replace("\n", " ")
                for cell in table.rows[0].cells
            ]
            if first_row_cells and "номер строки" and "№ строки" in first_row_cells[0].lower():
                table_drop_first_col = True

        raw_rows = []
        seen_tcs = set()

        for r_idx, row in enumerate(table.rows):
            # Всё, что до строки-маркера (включительно — сам маркер обрабатываем),
            # пропускаем: накопление начинается со строки-маркера.
            if (t_idx, r_idx) < (marker_t_idx, marker_r_idx):
                continue

            is_marker_row_here = (
                t_idx == marker_t_idx and r_idx == marker_r_idx
            )

            cells = extract_clean_row_cells(row, seen_tcs)

            if table_drop_first_col:
                cells = cells[1:]

            if not is_marker_row_here and (
                is_header_row(cells) or is_column_number_row(cells)
            ):
                continue

            raw_rows.append(cells)

        if raw_rows:
            processed_rows = merge_multiline_rows(
                raw_rows, is_3623=drop_first_col, markers=markers
            )
            processed_rows = remove_empty_rows(processed_rows)

            if processed_rows:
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
    skipped_dir = out_dir / SKIPPED_FOLDER_NAME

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
    skipped = 0
    markers_str = "' или '".join(markers)

    for docx_file in docx_files:
        excel_file = out_dir / docx_file.with_suffix(".xlsx").name
        try:
            if word_tables_to_excel(docx_file, excel_file, markers=markers):
                logger.info(f"[OK] {docx_file.name} -> {excel_file.name}")
                processed += 1
            else:
                skipped_dir.mkdir(parents=True, exist_ok=True)
                dest_file = skipped_dir / docx_file.name
                shutil.move(str(docx_file), str(dest_file))
                skipped += 1
                logger.warning(
                    f"[Пропущен] {docx_file.name} (маркеры '{markers_str}' не найдены) -> перемещен в '{SKIPPED_FOLDER_NAME}'"
                )
        except Exception as e:
            logger.error(f"[Ошибка] {docx_file.name}: {e}")

    logger.info(
        f"Готово! Обработано файлов: {processed}, пропущено и перемещено: {skipped} из {len(docx_files)} (всего .docx в папке: {len(all_docx)})"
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
