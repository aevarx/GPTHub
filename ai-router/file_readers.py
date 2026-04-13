"""
file_readers.py — Модуль извлечения текста из различных форматов файлов.

Поддерживает:
  - PDF (через pypdf)
  - CSV (через pandas с конвертацией строк в предложения)
  - Текстовые файлы (txt, py, md, json, ts и др.)
"""

import io
import os
import logging
from typing import List

import pandas as pd
from pypdf import PdfReader

# ---------------------------------------------------------------------------
# Настройка логирования
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("file_readers")


# ---------------------------------------------------------------------------
# Приватные функции-ридеры
# ---------------------------------------------------------------------------

def _read_pdf_file(file_bytes: bytes) -> str:
    """
    Извлекает текст из PDF-файла.

    Args:
        file_bytes: Бинарное содержимое PDF.

    Returns:
        Склеенный текст всех страниц или пустая строка при ошибке.
    """
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        pages_text: List[str] = []
        
        for page in reader.pages:
            text = page.extract_text()
            if text:
                pages_text.append(text.strip())
        
        return "\n\n".join(pages_text)
    except Exception as exc:
        logger.error("Ошибка при чтении PDF: %s", exc, exc_info=True)
        return ""


def _read_csv_file(file_bytes: bytes) -> str:
    """
    Читает CSV и превращает каждую строку в связное текстовое описание.

    Пример: "Строка 1: Название: Товар, Цена: 100"

    Args:
        file_bytes: Бинарное содержимое CSV.

    Returns:
        Текстовое представление таблицы.
    """
    # Список кодировок для перебора
    encodings = ["utf-8", "cp1251", "latin1"]
    
    df = None
    for enc in encodings:
        try:
            df = pd.read_csv(io.BytesIO(file_bytes), encoding=enc)
            break
        except (UnicodeDecodeError, Exception):
            continue

    if df is None:
        logger.error("Не удалось прочитать CSV: формат или кодировка не поддерживаются.")
        return ""

    try:
        lines = []
        for i, row in df.iterrows():
            # Формируем строку: "Колонка1: значение, Колонка2: значение..."
            row_data = ", ".join([f"{col}: {val}" for col, val in row.items()])
            lines.append(f"Строка {i+1}: {row_data}")
        
        return "\n".join(lines)
    except Exception as exc:
        logger.error("Ошибка при обработке строк CSV: %s", exc, exc_info=True)
        return ""


def _read_text_file(file_bytes: bytes) -> str:
    """
    Декодирует текстовые файлы (txt, py, md и т.д.) в строку.

    Args:
        file_bytes: Бинарное содержимое файла.

    Returns:
        Текст в формате UTF-8.
    """
    try:
        return file_bytes.decode("utf-8")
    except UnicodeDecodeError:
        # Если UTF-8 не подошел, пробуем cp1251 (актуально для РФ)
        try:
            return file_bytes.decode("cp1251")
        except Exception:
            logger.error("Не удалось декодировать текстовый файл (UTF-8/CP1251).")
            return ""
    except Exception as exc:
        logger.error("Ошибка при чтении текстового файла: %s", exc, exc_info=True)
        return ""


# ---------------------------------------------------------------------------
# Публичный интерфейс (Оркестратор)
# ---------------------------------------------------------------------------

def extract_text_from_file(file_bytes: bytes, filename: str) -> str:
    """
    Главная функция-оркестратор для извлечения текста.
    Определяет тип файла по расширению и вызывает нужный парсер.

    Args:
        file_bytes: Бинарные данные файла.
        filename:   Имя файла (для определения расширения).

    Returns:
        Извлеченный текст или сообщение об ошибке формата.
    """
    if not file_bytes:
        logger.warning("Получены пустые байты для файла: %s", filename)
        return ""

    # Извлекаем расширение
    _, ext = os.path.splitext(filename)
    ext = ext.lower()

    try:
        # PDF
        if ext == ".pdf":
            return _read_pdf_file(file_bytes)

        # CSV
        elif ext == ".csv":
            return _read_csv_file(file_bytes)

        # Текстовые и программные форматы
        elif ext in [".txt", ".md", ".py", ".ts", ".js", ".json", ".html", ".css", ".yaml", ".yml"]:
            return _read_text_file(file_bytes)

        # Неподдерживаемые форматы
        else:
            msg = f"[Ошибка: формат файлов {ext} пока не поддерживается]"
            logger.warning("Запрос на чтение неподдерживаемого формата: %s", ext)
            return msg

    except Exception as exc:
        logger.error("Критическая ошибка оркестратора для файла %s: %s", filename, exc, exc_info=True)
        return ""
