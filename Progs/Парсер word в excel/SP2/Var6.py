from pathlib import Path
import re
import sys
from typing import List, Optional, Tuple
from docx import Document
import pandas as pd

# Строгий шаблон: ровно 3 цифры . ровно 4 цифры . ровно 3 цифры
CODE_PATTERN = re.compile(r"(?<!\d)\d{3}\.\d{4}\.\d{3}(?!\d)")

# Заголовки разделов спецификации (удаляется только сама строка с этим словом)
SKIP_HEADERS = {
    "документация",
    "стандартные изделия",
    "детали",
    "материалы",
}


def should_skip_row(cells: List[str]) -> bool:
  """Пропускает только саму строку, если в ней ячейка целиком является заголовком раздела."""
  for cell in cells:
    cleaned = cell.lower().strip(" :._-–—")
    if cleaned in SKIP_HEADERS:
      return True
  return False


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
  """Объединяет строки с пустой 1-й ячейкой со строкой выше (только для 4-го и 5-го столбцов исходной таблицы)."""
  merged_rows: List[List[str]] = []
  current_row: Optional[List[str]] = None
  current_codes: List[str] = []

  for cells in raw_rows:
    cleaned_cells, found_codes = clean_and_extract(cells)

    # Проверяем первую ячейку (после удаления первых двух столбцов исходной таблицы)
    if cleaned_cells and cleaned_cells[0]:
      if current_row is not None:
        current_row.append(", ".join(current_codes))
        merged_rows.append(current_row)

      current_row = list(cleaned_cells)
      current_codes = list(found_codes)
    else:
      # Первая ячейка пустая — склеиваем со строкой выше
      if current_row is not None:
        if len(cleaned_cells) > len(current_row):
          current_row.extend([""] * (len(cleaned_cells) - len(current_row)))

        # Исходные 4-й и 5-й столбцы после удаления первых двух имеют индексы 1 и 2
        for col_idx in (1, 2):
          if col_idx < len(cleaned_cells):
            val = cleaned_cells[col_idx]
            if val:
              if current_row[col_idx]:
                current_row[col_idx] = f"{current_row[col_idx]} {val}"
              else:
                current_row[col_idx] = val

        current_codes.extend(found_codes)
      else:
        current_row = list(cleaned_cells)
        current_codes = list(found_codes)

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

  all_combined_rows: List[List[str]] = []
  file_label = docx_path.stem  # Имя файла без расширения

  for table_idx, table in enumerate(target_tables):
    raw_rows = []

    for row in table.rows:
      cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]

      # Удаляем первые 2 столбца таблицы
      trimmed_cells = cells[2:]

      if not any(trimmed_cells):
        continue

      raw_rows.append(trimmed_cells)

    # У всех таблиц, кроме первой (table_idx > 0), удаляем первую строку
    if table_idx > 0 and raw_rows:
      raw_rows = raw_rows[1:]

    # Удаляем только сами строки-заголовки разделов, оставляя все позиции внутри разделов
    filtered_rows = [row for row in raw_rows if not should_skip_row(row)]

    if filtered_rows:
      processed_rows = merge_multiline_rows(filtered_rows)
      for row in processed_rows:
        all_combined_rows.append([file_label] + row)

  if not all_combined_rows:
    return False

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

  docx_files = [f for f in in_dir.glob("*.docx") if not f.name.startswith("~$")]

  if not docx_files:
    print(f"В папке '{in_dir}' не найдено файлов .docx.")
    return

  processed = 0
  for docx_file in docx_files:
    excel_file = out_dir / docx_file.with_suffix(".xlsx").name

    try:
      if word_tables_to_excel(docx_file, excel_file):
        print(f"[OK] {docx_file.name} -> {excel_file.name}")
        processed += 1
      else:
        print(f"[Пропущен] {docx_file.name} (таблицы не найдены или пусты)")
    except Exception as e:
      print(f"[Ошибка] {docx_file.name}: {e}")

  print(f"\nГотово! Обработано файлов: {processed} из {len(docx_files)}")


if __name__ == "__main__":
  target_dir = sys.argv[1] if len(sys.argv) > 1 else "."
  process_folder(input_folder=target_dir)

input("\nНажмите Enter, чтобы закрыть окно...")