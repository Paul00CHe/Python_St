from pathlib import Path
import re
import sys
from typing import List, Optional, Tuple
from docx import Document
import pandas as pd

# Строгий шаблон: ровно 3 цифры . ровно 4 цифры . ровно 3 цифры
CODE_PATTERN = re.compile(r"(?<!\d)\d{3}\.\d{4}\.\d{3}(?!\d)")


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


def merge_multiline_rows(raw_rows: List[List[str]]) -> List[List[str]]:
  """Объединяет строки с пустой первой ячейкой с предыдущей основной строкой."""
  merged_rows: List[List[str]] = []
  current_row: Optional[List[str]] = None
  current_codes: List[str] = []

  for cells in raw_rows:
    cleaned_cells, found_codes = clean_and_extract(cells)

    # Проверяем, заполнена ли первая ячейка
    if cleaned_cells[0]:
      # Сохраняем предыдущую накопленную строку, если она была
      if current_row is not None:
        current_row.append(", ".join(current_codes))
        merged_rows.append(current_row)

      # Начинаем новую основную строку
      current_row = list(cleaned_cells)
      current_codes = list(found_codes)
    else:
      # Первая ячейка пустая — склеиваем со строкой выше
      if current_row is not None:
        # Добавляем текст из 2-й ячейки (индекс 1), если она есть и не пустая
        if (
            len(cleaned_cells) > 1
            and len(current_row) > 1
            and cleaned_cells[1]
        ):
          if current_row[1]:
            current_row[1] = f"{current_row[1]} {cleaned_cells[1]}"
          else:
            current_row[1] = cleaned_cells[1]

        # Коды из дочерней строки тоже добавляем в общую копилку основной строки
        current_codes.extend(found_codes)
      else:
        # Если таблица сразу началась со строки без 1-й ячейки
        current_row = list(cleaned_cells)
        current_codes = list(found_codes)

  # Не забываем сохранить самую последнюю накопленную строку таблицы
  if current_row is not None:
    current_row.append(", ".join(current_codes))
    merged_rows.append(current_row)

  return merged_rows


def word_tables_to_excel(
    docx_path: Path, excel_path: Path, marker: str = "сводные"
) -> bool:
  doc = Document(docx_path)

  if not doc.tables:
    return False

  exported_count = 0
  valid_tables = []
  file_label = docx_path.stem  # Имя файла без расширения (для имени с .docx замените на docx_path.name)

  for table in doc.tables:
    raw_rows = []
    marker_found = False

    for row in table.rows:
      cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]

      if not marker_found:
        if any(marker.lower() in cell.lower() for cell in cells):
          marker_found = True
        else:
          continue

      if not any(cells):
        continue

      raw_rows.append(cells)

    if raw_rows:
      processed_rows = merge_multiline_rows(raw_rows)
      # Добавляем имя файла первым столбцом в каждую строку
      rows_with_filename = [[file_label] + row for row in processed_rows]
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
    marker: str = "сводные",
) -> None:
  in_dir = Path(input_folder)
  out_dir = Path(output_folder) if output_folder else in_dir
  out_dir.mkdir(parents=True, exist_ok=True)

  docx_files = [f for f in in_dir.glob("*.docx") if not f.name.startswith("~$")]

  if not docx_files:
    print(f"В папке '{in_dir}' не найдено файлов .docx.")
    return

  processed = 0
  for docx_file in docx_files:
    excel_file = out_dir / docx_file.with_suffix(".xlsx").name

    try:
      if word_tables_to_excel(docx_file, excel_file, marker=marker):
        print(f"[OK] {docx_file.name} -> {excel_file.name}")
        processed += 1
      else:
        print(f"[Пропущен] {docx_file.name} (маркер '{marker}' не найден)")
    except Exception as e:
      print(f"[Ошибка] {docx_file.name}: {e}")

  print(f"\nГотово! Обработано файлов: {processed} из {len(docx_files)}")


if __name__ == "__main__":
  # Определяем папку, в которой лежит сам .exe (или .py при обычном запуске)
  if getattr(sys, "frozen", False):
    current_dir = Path(sys.executable).parent
  else:
    current_dir = Path(__file__).parent

  print(f"Рабочая папка: {current_dir}\n")
  process_folder(input_folder=str(current_dir), marker="сводные")

  input("\nНажмите Enter, чтобы закрыть окно...")