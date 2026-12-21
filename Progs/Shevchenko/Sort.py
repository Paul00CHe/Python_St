import os
from pathlib import Path
import re
import shutil
import sys
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Callable, List, Optional, Tuple

try:
    from openpyxl import Workbook, load_workbook
except ImportError:
    Workbook = None
    load_workbook = None

# === ЗНАЧЕНИЯ ПО УМОЛЧАНИЮ ===
DEFAULT_MARKERS: str = "схема, чертеж, спецификация"
DEFAULT_OUTPUT_FOLDER_NAME: str = "Собранные_PDF"
DEFAULT_FIRST_PREFIX: str = "001_"
REPORT_FILENAME: str = "Список обработанных файлов.xlsx"


def get_base_dir() -> Path:
    """Возвращает папку расположения скрипта или скомпилированного exe."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def build_prefix_generator(sample_prefix: str) -> Callable[[int], str]:
    """Создает генератор префиксов на основе примера первого номера (например, '001_')."""
    matches = list(re.finditer(r"\d+", sample_prefix))
    if not matches:
        return lambda step: f"{sample_prefix}{step + 1:03d}"

    last_match = matches[-1]
    start_num = int(last_match.group())
    width = len(last_match.group())
    before = sample_prefix[: last_match.start()]
    after = sample_prefix[last_match.end() :]

    return lambda step: f"{before}{start_num + step:0{width}d}{after}"


def _truncate_by_markers(name: str, markers: Tuple[str, ...]) -> str:
    """Обрезает имя по первому вхождению любого маркера (включительно).

    Пример: name='Чертеж 1.2.3_финал', markers=('чертеж','схема')
            -> 'Чертеж 1.2.3'
    Если маркер не найден — возвращает name без изменений.
    Регистр не важен, но возвращается исходный фрагмент (с сохранением регистра).
    """
    if not markers:
        return name
    lower = name.lower()
    earliest_idx = None
    earliest_len = 0
    for m in markers:
        m_low = m.lower()
        idx = lower.find(m_low)
        if idx == -1:
            continue
        end = idx + len(m_low)
        if earliest_idx is None or end < earliest_idx:
            earliest_idx = end
            earliest_len = len(m_low)
    if earliest_idx is None:
        return name
    return name[:earliest_idx]


def read_excel_list(xlsx_path: Path) -> Tuple[List[str], Optional[str]]:
    """Читает список имён файлов из первой колонки первого листа Excel.

    Возвращает (список имён, текст ошибки или None).
    Пустые строки пропускаются, порядок сохраняется.
    """
    if load_workbook is None:
        return [], (
            "Библиотека openpyxl не установлена.\n"
            "Установите её командой: pip install openpyxl"
        )
    try:
        wb = load_workbook(filename=str(xlsx_path), read_only=True, data_only=True)
    except Exception as exc:
        return [], f"Не удалось открыть файл Excel:\n{exc}"

    try:
        ws = wb.worksheets[0]
        names: List[str] = []
        for row in ws.iter_rows(min_col=1, max_col=1, values_only=True):
            value = row[0]
            if value is None:
                continue
            name = str(value).strip()
            if name:
                names.append(name)
        return names, None
    finally:
        try:
            wb.close()
        except Exception:
            pass


def _walk_pdf_files(
    base_dir: Path, output_folder_name: str
) -> List[Path]:
    """Обходит все вложенные папки (кроме выходной) и возвращает список PDF.

    Файлы в корневой рабочей папке не берутся (как в исходном скрипте).
    Порядок — естественный порядок обхода файловой системы.
    """
    matched_files: List[Path] = []

    def walk_dir(current_dir: Path) -> None:
        try:
            entries = list(os.scandir(current_dir))
        except OSError:
            return

        for entry in entries:
            if entry.is_file() and entry.name.lower().endswith(".pdf"):
                matched_files.append(Path(entry.path))

        for entry in entries:
            if entry.is_dir():
                if current_dir == base_dir and entry.name == output_folder_name:
                    continue
                walk_dir(Path(entry.path))

    try:
        root_entries = list(os.scandir(base_dir))
    except OSError:
        return matched_files

    for entry in root_entries:
        if entry.is_dir():
            if entry.name == output_folder_name:
                continue
            walk_dir(Path(entry.path))

    return matched_files


def _normalize_name(name: str) -> str:
    """Нормализация имени для сравнения: без .pdf, нижний регистр, обрезка пробелов."""
    n = name.strip()
    if n.lower().endswith(".pdf"):
        n = n[:-4]
    return n.lower()


def _copy_in_order(
    matched_files: List[Path],
    output_dir: Path,
    first_prefix: str,
) -> Tuple[List[Path], Optional[str]]:
    """Копирует файлы в выходную папку с префиксами по порядку.

    Возвращает (список исходных путей в порядке обработки, текст ошибки или None).
    """
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        get_prefix = build_prefix_generator(first_prefix)
        processed: List[Path] = []

        for step, src_path in enumerate(matched_files):
            prefix = get_prefix(step)
            new_filename = f"{prefix}{src_path.stem}{src_path.suffix}"
            dest_path = output_dir / new_filename
            shutil.copy2(src_path, dest_path)
            processed.append(src_path)

        return processed, None
    except Exception as exc:
        return [], str(exc)


def _write_report(processed: List[Path], output_dir: Path) -> Optional[str]:
    """Создаёт Excel-отчёт со списком обработанных файлов (stem без префикса).

    Возвращает текст ошибки или None.
    """
    if Workbook is None:
        return (
            "Библиотека openpyxl не установлена — отчёт не создан.\n"
            "Установите её командой: pip install openpyxl"
        )
    try:
        wb = Workbook()
        ws = wb.active
        ws.title = "Обработанные файлы"
        ws.append(["Имя файла"])
        for src in processed:
            ws.append([src.stem])  # без префикса и без расширения
        # ширина колонки для удобства
        ws.column_dimensions["A"].width = 60
        wb.save(str(output_dir / REPORT_FILENAME))
        return None
    except Exception as exc:
        return f"Не удалось создать отчёт:\n{exc}"


def collect_pdfs_by_markers(
    base_dir: Path,
    output_folder_name: str,
    markers: Tuple[str, ...],
    first_prefix: str,
) -> Tuple[int, Optional[str]]:
    """Прежняя логика: сбор по маркерам имени.

    Возвращает (кол-во файлов, текст ошибки или None).
    """
    markers_lower = tuple(m.lower() for m in markers)
    all_pdfs = _walk_pdf_files(base_dir, output_folder_name)

    matched: List[Path] = []
    for p in all_pdfs:
        stem_lower = p.stem.lower()
        if not markers_lower or any(m in stem_lower for m in markers_lower):
            matched.append(p)

    if not matched:
        return 0, None

    output_dir = base_dir / output_folder_name
    processed, error = _copy_in_order(matched, output_dir, first_prefix)
    if error:
        return 0, error

    # Дополнительно: отчёт по обработанным файлам (только для режима "по маркерам")
    report_error = _write_report(processed, output_dir)
    if report_error:
        return len(processed), report_error

    return len(processed), None


def collect_pdfs_by_list(
    base_dir: Path,
    output_folder_name: str,
    list_path: Path,
    first_prefix: str,
    markers: Tuple[str, ...],
) -> Tuple[int, Optional[str]]:
    """Сбор по внешнему списку Excel (первая колонка, первый лист).

    Имя из списка обрезается по первому вхождению любого маркера (включительно),
    хвост после маркера игнорируется. Затем по обрезанному имени ищется
    совпадение среди PDF во вложенных папках. Имена файлов на диске тоже
    сравниваются по обрезанной по маркеру части.
    """
    names_raw, err = read_excel_list(list_path)
    if err:
        return 0, err
    if not names_raw:
        return 0, None

    # 1) Обрезаем имена из списка по маркерам и нормализуем
    names_norm: List[str] = []
    for raw in names_raw:
        truncated = _truncate_by_markers(raw, markers)
        key = _normalize_name(truncated)
        if key:
            names_norm.append(key)

    if not names_norm:
        return 0, None

    # 2) Индексируем файлы на диске, тоже обрезая по маркерам
    all_pdfs = _walk_pdf_files(base_dir, output_folder_name)
    index: dict = {}
    for p in all_pdfs:
        truncated = _truncate_by_markers(p.stem, markers)
        key = _normalize_name(truncated)
        index.setdefault(key, []).append(p)

    # 3) Собираем в порядке списка
    ordered: List[Path] = []
    for key in names_norm:
        candidates = index.get(key)
        if not candidates:
            continue
        ordered.append(candidates[0])

    if not ordered:
        return 0, None

    output_dir = base_dir / output_folder_name
    processed, error = _copy_in_order(ordered, output_dir, first_prefix)
    if error:
        return 0, error

    return len(processed), None


class App:

    def __init__(self, root: tk.Tk, base_dir: Path) -> None:
        self.root = root
        self.base_dir = base_dir

        self.root.title("Сбор PDF по маркерам")
        self.root.resizable(False, False)

        # Центрирование окна
        window_width = 520
        window_height = 360
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        x = (screen_w - window_width) // 2
        y = (screen_h - window_height) // 2
        self.root.geometry(f"{window_width}x{window_height}+{x}+{y}")

        pad_opts = {"padx": 15, "pady": (8, 2), "sticky": "w"}
        entry_opts = {"padx": 15, "pady": (0, 5), "sticky": "ew"}

        self.root.columnconfigure(0, weight=1)

        # Поле 1: Маркеры
        tk.Label(
            root, text="Введите маркеры имени (через запятую):", anchor="w"
        ).grid(row=0, column=0, **pad_opts)
        self.markers_var = tk.StringVar(value=DEFAULT_MARKERS)
        tk.Entry(root, textvariable=self.markers_var).grid(
            row=1, column=0, **entry_opts
        )

        # Поле 2: Папка сохранения
        tk.Label(
            root, text="Введите имя папки для сохранения:", anchor="w"
        ).grid(row=2, column=0, **pad_opts)
        self.folder_var = tk.StringVar(value=DEFAULT_OUTPUT_FOLDER_NAME)
        tk.Entry(root, textvariable=self.folder_var).grid(
            row=3, column=0, **entry_opts
        )

        # Поле 3: Пример первого номера
        tk.Label(
            root,
            text="Введите формат порядкового номера (пример первого, напр. 001_):",
            anchor="w",
        ).grid(row=4, column=0, **pad_opts)
        self.template_var = tk.StringVar(value=DEFAULT_FIRST_PREFIX)
        tk.Entry(root, textvariable=self.template_var).grid(
            row=5, column=0, **entry_opts
        )

        # Поле 4: Внешний список Excel
        tk.Label(
            root,
            text="Список файлов (Excel .xlsx) — необязательно:",
            anchor="w",
        ).grid(row=6, column=0, **pad_opts)

        list_frame = tk.Frame(root)
        list_frame.grid(row=7, column=0, padx=15, pady=(0, 5), sticky="ew")
        list_frame.columnconfigure(0, weight=1)

        self.list_var = tk.StringVar(value="")
        tk.Entry(list_frame, textvariable=self.list_var).grid(
            row=0, column=0, sticky="ew"
        )
        tk.Button(
            list_frame,
            text="Обзор…",
            command=self.on_browse_list,
            cursor="hand2",
            width=8,
        ).grid(row=0, column=1, padx=(8, 0))

        # Кнопка запуска
        self.run_btn = tk.Button(
            root,
            text="Запустить",
            command=self.on_run,
            bg="#0078D7",
            fg="white",
            font=("Segoe UI", 10, "bold"),
            height=1,
            cursor="hand2",
        )
        self.run_btn.grid(row=8, column=0, padx=15, pady=15, sticky="ew")

    def on_browse_list(self) -> None:
        path = filedialog.askopenfilename(
            title="Выберите Excel-файл со списком",
            filetypes=[("Excel", "*.xlsx"), ("Все файлы", "*.*")],
        )
        if path:
            self.list_var.set(path)

    def on_run(self) -> None:
        raw_markers = self.markers_var.get().strip()
        markers = tuple(m.strip() for m in raw_markers.split(",") if m.strip())

        output_folder = self.folder_var.get().strip()
        if not output_folder:
            messagebox.showwarning(
                "Внимание", "Укажите имя папки для сохранения."
            )
            return

        first_prefix = self.template_var.get()
        if not first_prefix:
            first_prefix = DEFAULT_FIRST_PREFIX

        list_path_raw = self.list_var.get().strip()
        list_path: Optional[Path] = None
        if list_path_raw:
            p = Path(list_path_raw)
            if not p.exists():
                messagebox.showerror(
                    "Ошибка",
                    f"Файл списка не найден:\n{p}",
                )
                return
            list_path = p

        self.run_btn.config(state="disabled", text="Обработка...")
        self.root.update_idletasks()

        try:
            if list_path is not None:
                # Режим: по внешнему списку
                count, error = collect_pdfs_by_list(
                    base_dir=self.base_dir,
                    output_folder_name=output_folder,
                    list_path=list_path,
                    first_prefix=first_prefix,
                    markers=markers,  # <-- передаём маркеры из GUI
                )
                mode_msg = "по внешнему списку"
            else:
                count, error = collect_pdfs_by_markers(
                    base_dir=self.base_dir,
                    output_folder_name=output_folder,
                    markers=markers,
                    first_prefix=first_prefix,
                )
                mode_msg = "по маркерам"
        finally:
            self.run_btn.config(state="normal", text="Запустить")

        if error:
            messagebox.showerror("Ошибка", f"Произошла ошибка:\n{error}")
        elif count == 0:
            messagebox.showinfo(
                "Результат",
                f"Подходящие PDF-файлы не найдены ({mode_msg}).",
            )
        else:
            extra = ""
            if list_path is None:
                extra = f"\nОтчёт: {output_folder}/{REPORT_FILENAME}"
            messagebox.showinfo(
                "Готово",
                f"Успешно скопировано файлов: {count} ({mode_msg})"
                f"\nПапка сохранения: {output_folder}{extra}",
            )


if __name__ == "__main__":
    work_dir = get_base_dir()
    root = tk.Tk()
    app = App(root, work_dir)
    root.mainloop()
