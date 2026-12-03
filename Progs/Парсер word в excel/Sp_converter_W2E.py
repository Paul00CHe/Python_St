import sys
from Rename_convert_version import Rename_and_doc_to_docx
from A4sp import A4sp
from A3sp import A3sp
from ElectricalSp import A3elsp
from pathlib import Path


MARKER_SUMMARY = "сводные данные"
MARKER_COMMON = "общие сводные данные"
DEFAULT_MARKERS = (MARKER_SUMMARY, MARKER_COMMON)
TARGET_MARKERS = (
    "сводные данные по креплению изделий",
    "сводные данные по заземлению изделий",
    "доизоляционные изделия",
)


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        current_dir = Path(sys.executable).parent
    else:
        current_dir = Path(__file__).parent

    print(f"Рабочая папка: {current_dir}\n")
    Rename_and_doc_to_docx.move_unaccounted_files(current_dir)
    Rename_and_doc_to_docx.convert_doc_to_docx(current_dir)
    Rename_and_doc_to_docx.rename_docx_files(current_dir)
    A4sp.process_folder(input_folder=str(current_dir))
    A3sp.process_folder(input_folder=str(current_dir), markers=DEFAULT_MARKERS)
    A3elsp.process_folder(input_folder=str(current_dir), markers=TARGET_MARKERS)
    input("\nНажмите Enter, чтобы закрыть окно...")