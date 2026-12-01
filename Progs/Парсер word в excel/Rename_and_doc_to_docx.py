import os
import win32com.client

current_folder = os.path.dirname(os.path.abspath(__file__))


def convert_doc_to_docx_word(folder_path):
    word = win32com.client.Dispatch("Word.Application")
    word.Visible = False

    try:
        for filename in os.listdir(folder_path):
            if filename.lower().endswith(".doc") and not filename.startswith(
                "~$"
            ):
                doc_path = os.path.join(folder_path, filename)
                docx_path = os.path.splitext(doc_path)[0] + ".docx"

                print(f"Конвертирую: {filename}...")
                doc = word.Documents.Open(doc_path)
                doc.SaveAs2(docx_path, FileFormat=16)
                doc.Close()

                # Проверяем, что новый файл создан, и удаляем старый
                if os.path.exists(docx_path):
                    os.remove(doc_path)
                    print(f"Удален оригинал: {filename}")
    finally:
        word.Quit()


if __name__ == "__main__":
    convert_doc_to_docx_word(current_folder)
    print("Готово!")
