import logging
import sys
from pathlib import Path
from typing import Any, Callable, List, Set

import openpyxl
from openpyxl.workbook import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from Rename_convert_version import Rename_and_doc_to_docx
from A4sp import A4sp
from A3sp import A3sp
from ElectricalSp import A3elsp


MARKER_SUMMARY: str = "сводные данные"
MARKER_COMMON: str = "общие сводные данные"
DEFAULT_MARKERS: tuple = (MARKER_SUMMARY, MARKER_COMMON)

TARGET_MARKERS: tuple = (
    "сводные данные по креплению изделий",
    "сводные данные по заземлению изделий",
    "доизоляционные изделия",
)


def get_existing_excel_files(work_dir: Path) -> Set[Path]:
    """Возвращает множество всех текущих .xlsx файлов в рабочей папке."""
    return {
        f.resolve()
        for f in work_dir.glob("*.xlsx")
        if not f.name.startswith("~$")
    }


def create_step_summary(
    excel_files: List[Path],
    output_path: Path,
    skip_header: bool = False,
) -> None:
    """
    Собирает сводную книгу Excel из переданного списка .xlsx файлов:
    - Лист 1 ('Список файлов'): перечень имен файлов без расширения, данные которых попали в сводную.
    - Лист 2 ('Сводные данные'): содержимое всех листов исходных файлов друг за другом.
    """
    logging.info("Формирование сводной книги '%s'...", output_path.name)

    if not excel_files:
        logging.info("Новых файлов для сводной '%s' не найдено. Книга не создана.\n", output_path.name)
        return

    summary_wb: Workbook = openpyxl.Workbook()

    ws_files: Worksheet = summary_wb.active
    ws_files.title = "Список файлов"

    ws_data: Worksheet = summary_wb.create_sheet(title="Сводные данные")

    included_files: List[str] = []
    total_rows_copied: int = 0

    for excel_file in sorted(excel_files, key=lambda p: p.name):
        file_has_data: bool = False
        try:
            src_wb: Workbook = openpyxl.load_workbook(excel_file, data_only=True)
            for sheet_name in src_wb.sheetnames:
                src_ws: Worksheet = src_wb[sheet_name]
                min_row: int = 2 if skip_header else 1

                for row in src_ws.iter_rows(min_row=min_row, values_only=True):
                    if any(cell is not None for cell in row):
                        ws_data.append(list(row))
                        total_rows_copied += 1
                        file_has_data = True
            src_wb.close()

            if file_has_data:
                included_files.append(excel_file.stem)

        except Exception as exc:
            logging.error("Не удалось прочитать Excel-файл '%s': %s", excel_file.name, exc)

    for idx, file_stem in enumerate(included_files, start=1):
        ws_files.append([idx, file_stem])

    logging.info(
        "В '%s' добавлено файлов: %d, перенесено строк: %d",
        output_path.name,
        len(included_files),
        total_rows_copied,
    )

    try:
        summary_wb.save(output_path)
        logging.info("Сводная книга успешно сохранена: %s\n", output_path)
    except PermissionError:
        logging.error(
            "Ошибка доступа: закройте файл '%s', если он открыт в Excel, и повторите попытку.\n",
            output_path.name,
        )
    except Exception:
        logging.exception("Критическая ошибка при сохранении файла '%s':\n", output_path.name)


def run_step(step_name: str, func: Callable[..., Any], *args: Any, **kwargs: Any) -> bool:
    """Обертка для безопасного выполнения этапов с логированием ошибок."""
    logging.info("Запуск этапа: %s...", step_name)
    try:
        func(*args, **kwargs)
        logging.info("Этап '%s' успешно завершен.\n", step_name)
        return True
    except Exception:
        logging.exception(
            "Ошибка при выполнении этапа '%s'. Переход к следующему шагу.\n",
            step_name,
        )
        return False


def run_processing_with_summary(
    step_name: str,
    work_dir: Path,
    summary_name: str,
    skip_header: bool,
    func: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> None:
    """Выполняет этап обработки и собирает сводную книгу только по новым .xlsx файлам."""
    files_before: Set[Path] = get_existing_excel_files(work_dir)

    if not run_step(step_name, func, *args, **kwargs):
        return

    files_after: Set[Path] = get_existing_excel_files(work_dir)
    summary_path: Path = (work_dir / f"{summary_name}.xlsx").resolve()

    # Отбираем только файлы, появившиеся на текущем шаге (исключая саму сводную)
    new_files: List[Path] = [
        f for f in (files_after - files_before) if f != summary_path
    ]

    create_step_summary(
        excel_files=new_files,
        output_path=summary_path,
        skip_header=skip_header,
    )


def main() -> None:
    if getattr(sys, "frozen", False):
        current_dir: Path = Path(sys.executable).parent
    else:
        current_dir = Path(__file__).resolve().parent

    log_path: Path = current_dir / "Лог процесса.txt"

    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.FileHandler(log_path, mode="w", encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )

    logging.info("=== Начало обработки ===")
    logging.info("Рабочая папка: %s\n", current_dir)

    run_step(
        "Перемещение неучтенных файлов",
        Rename_and_doc_to_docx.move_unaccounted_files,
        current_dir,
    )
    run_step(
        "Конвертация .doc в .docx",
        Rename_and_doc_to_docx.convert_doc_to_docx,
        current_dir,
    )
    run_step(
        "Переименование .docx файлов",
        Rename_and_doc_to_docx.rename_docx_files,
        current_dir,
    )

    run_processing_with_summary(
        step_name="Обработка спецификаций А4",
        work_dir=current_dir,
        summary_name="Сводная_A4sp",
        skip_header=True,
        func=A4sp.process_folder,
        input_folder=str(current_dir),
    )

    run_processing_with_summary(
        step_name="Обработка спецификаций А3",
        work_dir=current_dir,
        summary_name="Сводная_A3sp",
        skip_header=False,
        func=A3sp.process_folder,
        input_folder=str(current_dir),
        markers=DEFAULT_MARKERS,
    )

    run_processing_with_summary(
        step_name="Обработка электротехнических спецификаций А3",
        work_dir=current_dir,
        summary_name="Сводная_A3elsp",
        skip_header=False,
        func=A3elsp.process_folder,
        input_folder=str(current_dir),
        markers=TARGET_MARKERS,
    )

    logging.info("=== Конец обработки ===")


if __name__ == "__main__":
    main()

