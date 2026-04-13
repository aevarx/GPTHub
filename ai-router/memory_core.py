"""
memory_core.py — Модуль долгосрочной памяти для GPTHub.

Отвечает за:
  - Инициализацию персистентной векторной БД (ChromaDB).
  - Сохранение и нарезку документов на чанки (RAG pipeline).
  - Семантический поиск по пользовательской коллекции.
  - Локальную транскрибацию аудио через openai-whisper (модель 'small').
"""

import hashlib
import logging
import os
import tempfile
import httpx
import json
import io
from typing import Optional

# File reading imports
try:
    from pypdf import PdfReader
    import pandas as pd
except ImportError:
    PdfReader = None
    pd = None

# import whisper (removed)

import chromadb
from chromadb.config import Settings
from langchain_text_splitters import RecursiveCharacterTextSplitter

# ---------------------------------------------------------------------------
# Настройка логирования
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("memory_core")

# ---------------------------------------------------------------------------
# Константы
# ---------------------------------------------------------------------------
CHROMA_PERSIST_DIR: str = "./chroma_db"
COLLECTION_NAME: str = "hub_memory"
CHUNK_SIZE: int = 1000
CHUNK_OVERLAP: int = 200
TOP_K_RESULTS: int = 3

BUSINESS_GLOSSARY = """
MWS GPT, RAG (Retrieval-Augmented Generation), VLM (Vision Language Model),
ChromaDB, OpenWebUI, SSE (Server-Sent Events), Intent Classification,
Smart Selection, AI Router, Docker Compose, Deep Research.
"""

# ---------------------------------------------------------------------------
# Глобальная инициализация ChromaDB
# Клиент и коллекция создаются один раз при импорте модуля,
# чтобы не пересоздавать соединение при каждом вызове функции.
# ---------------------------------------------------------------------------
try:
    _chroma_client: chromadb.PersistentClient = chromadb.PersistentClient(
        path=CHROMA_PERSIST_DIR,
        settings=Settings(anonymized_telemetry=False),
    )
    _collection: chromadb.Collection = _chroma_client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},  # косинусная мера схожести
    )
    logger.info(
        "ChromaDB инициализирован. Коллекция '%s' готова. "
        "Всего документов: %d",
        COLLECTION_NAME,
        _collection.count(),
    )
except Exception as _init_exc:
    # Если БД недоступна — присваиваем None и обрабатываем в функциях.
    # Сервер не должен упасть при старте.
    _chroma_client = None  # type: ignore[assignment]
    _collection = None  # type: ignore[assignment]
    logger.critical(
        "Не удалось инициализировать ChromaDB: %s", _init_exc, exc_info=True
    )

# Whisper model initialization removed for CPU-only API-based ASR
_whisper_model = "MWS_API_REMOTE" 

# ---------------------------------------------------------------------------
# Инициализация сплиттера текста
# ---------------------------------------------------------------------------
_text_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    length_function=len,
    add_start_index=True,  # полезно для отладки позиции чанка
)


# ---------------------------------------------------------------------------
# Вспомогательные функции для чтения файлов
# ---------------------------------------------------------------------------
def _extract_text_from_pdf(file_bytes: bytes) -> str:
    if PdfReader is None: return "[Ошибка: pypdf не установлен]"
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        text = ""
        for page in reader.pages:
            content = page.extract_text()
            if content: text += content + "\n"
        return text
    except Exception as e:
        return f"[Ошибка чтения PDF: {str(e)}]"

def _extract_text_from_csv(file_bytes: bytes) -> str:
    if pd is None: return "[Ошибка: pandas не установлен]"
    try:
        # Пытаемся определить разделитель и кодировку автоматически (через pandas)
        df = pd.read_csv(io.BytesIO(file_bytes))
        return df.to_string()
    except Exception as e:
        return f"[Ошибка чтения CSV: {str(e)}]"

def _make_chunk_id(source_name: str, user_id: str, chunk_index: int, chunk_text: str) -> str:
    """
    Генерирует детерминированный SHA-256 хэш для чанка.

    Детерминированность позволяет ChromaDB корректно обновлять (upsert)
    уже существующие чанки при повторной загрузке документа.

    Args:
        source_name: Имя источника документа.
        user_id:     Идентификатор пользователя.
        chunk_index: Порядковый номер чанка внутри документа.
        chunk_text:  Текстовое содержимое чанка.

    Returns:
        Строка-хэш (64 hex-символа).
    """
    payload = f"{user_id}::{source_name}::{chunk_index}::{chunk_text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Публичные функции (API-контракт)
# ---------------------------------------------------------------------------

def process_and_save_document(
    file_bytes: bytes,
    source_name: str,
    user_id: str = "default",
) -> dict:
    """
    Автоматически определяет тип файла, извлекает текст, нарезает его на чанки 
    и сохраняет в ChromaDB.
    """
    if _collection is None:
        return {"status": "error", "message": "ChromaDB недоступен."}

    source_lower = source_name.lower()
    _, ext = os.path.splitext(source_lower)
    
    # 1. Извлечение текста в зависимости от расширения
    text_content = ""
    if ext == ".pdf":
        text_content = _extract_text_from_pdf(file_bytes)
    elif ext == ".csv":
        text_content = _extract_text_from_csv(file_bytes)
    else:
        # По умолчанию считаем текстовым файлом
        try:
            text_content = file_bytes.decode("utf-8")
        except:
            try:
                text_content = file_bytes.decode("cp1251") # Для Windows-файлов
            except Exception as e:
                return {"status": "error", "message": f"Не удалось декодировать текстовый файл: {str(e)}"}

    if not text_content or not text_content.strip():
        return {"status": "error", "message": f"Не удалось извлечь текст из файла {source_name}"}

    # Security check: Block projects files from indexing (Source Code Sandbox)
    forbidden_extensions = {".py", ".env", ".yml", ".yaml", "dockerfile"}
    source_lower = source_name.lower()
    _, ext = os.path.splitext(source_lower)
    
    # Exception for info.md
    if source_lower == "info.md":
        pass
    elif ext in forbidden_extensions or "dockerfile" in source_lower:
        logger.warning(f"Security: Blocked attempt to index forbidden source: {source_name}")
        return {
            "status": "error", 
            "message": f"Доступ к индексации файлов реализации ({source_name}) ограничен политикой безопасности."
        }
    
    try:
        chunks = _text_splitter.split_text(text_content)

        if not chunks:
            return {
                "status": "error",
                "message": "Текст не удалось разбить на чанки (результат пуст).",
            }

        ids: list[str] = []
        documents: list[str] = []
        metadatas: list[dict] = []

        for idx, chunk in enumerate(chunks):
            chunk_id = _make_chunk_id(source_name, user_id, idx, chunk)
            ids.append(chunk_id)
            documents.append(chunk)
            metadatas.append({"source": source_name, "user": user_id})

        # upsert — идемпотентная операция: обновит существующие чанки
        _collection.upsert(
            ids=ids,
            documents=documents,
            metadatas=metadatas,
        )

        logger.info(
            "Документ '%s' (user='%s') сохранён: %d чанков.",
            source_name,
            user_id,
            len(chunks),
        )
        return {
            "status": "success",
            "message": (
                f"Документ '{source_name}' успешно обработан и сохранён. "
                f"Загружено чанков: {len(chunks)}."
            ),
        }

    except Exception as exc:
        logger.error(
            "Ошибка при сохранении документа '%s': %s", source_name, exc, exc_info=True
        )
        return {"status": "error", "message": str(exc)}


def get_relevant_context(
    user_query: str,
    user_id: str = "default",
) -> str:
    """
    Выполняет семантический поиск по векторной базе и возвращает контекст.

    Ищет топ-3 чанка, наиболее схожих с user_query.
    Если задан user_id, поиск ограничивается только документами этого пользователя.
    Результаты оборачиваются в XML-подобные теги <context>...</context>
    для удобного использования в промптах.

    Args:
        user_query: Пользовательский запрос на естественном языке.
        user_id:    Идентификатор пользователя для фильтрации.

    Returns:
        Строка с контекстом в формате "<context>\\n...\\n</context>"
        или пустая строка "", если ничего не найдено / произошла ошибка.
    """
    if _collection is None:
        logger.warning("get_relevant_context: ChromaDB недоступен.")
        return ""

    if not user_query or not user_query.strip():
        return ""

    try:
        total_docs = _collection.count()
        if total_docs == 0:
            logger.info("get_relevant_context: коллекция пуста.")
            return ""

        # Определяем фильтр по пользователю
        where_filter: Optional[dict] = None
        if user_id and user_id != "":
            where_filter = {"user": {"$eq": user_id}}

        # n_results не может превышать количество документов в коллекции
        n_results = min(TOP_K_RESULTS, total_docs)

        query_kwargs: dict = {
            "query_texts": [user_query],
            "n_results": n_results,
            "include": ["documents"],
        }
        if where_filter is not None:
            query_kwargs["where"] = where_filter

        results = _collection.query(**query_kwargs)

        # results["documents"] — список списков (один per запрос)
        docs: list[str] = results.get("documents", [[]])[0]

        if not docs:
            logger.info(
                "get_relevant_context: по запросу '%s' (user='%s') ничего не найдено.",
                user_query,
                user_id,
            )
            return ""

        combined = "\n\n".join(docs)
        logger.info(
            "get_relevant_context: найдено %d чанков для user='%s'.",
            len(docs),
            user_id,
        )
        return f"<context>\n{combined}\n</context>"

    except Exception as exc:
        logger.error(
            "Ошибка при поиске контекста (query='%s'): %s",
            user_query,
            exc,
            exc_info=True,
        )
        return ""


def transcribe_audio(audio_bytes: bytes) -> str:
    """
    Транскрибирует аудио в текст с помощью локальной модели Whisper 'small'.

    Сохраняет байты во временный .wav-файл, передаёт его в Whisper,
    затем гарантированно удаляет временный файл (через finally), даже
    если транскрибация завершилась с ошибкой.

    Args:
        audio_bytes: Бинарное содержимое аудиофайла (wav, mp3, ogg и т.д.).

    Returns:
        Расшифрованный текст. В случае ошибки — строка с описанием проблемы.
    """
    api_key = os.getenv("MWS_API_KEY")
    if not api_key:
        logger.error("transcribe_audio: MWS_API_KEY не найден.")
        return "[Ошибка: MWS_API_KEY не задан]"

    logger.info("transcribe_audio: начата транскрибация через MWS API (%d байт).", len(audio_bytes))

    try:
        url = "https://api.gpt.mws.ru/v1/audio/transcriptions"
        headers = {"Authorization": f"Bearer {api_key}"}
        
        # Отправляем аудио как файл через multipart/form-data
        files = {"file": ("blob", audio_bytes, "audio/wav")}
        data = {"model": "whisper-1"}

        with httpx.Client() as client:
            resp = client.post(url, headers=headers, files=files, data=data, timeout=60.0)
            if resp.status_code != 200:
                logger.error(f"MWS Audio API error {resp.status_code}: {resp.text}")
                return f"[Ошибка MWS API: {resp.status_code}]"
            
            result = resp.json()
            text = result.get("text", "").strip()

        if text:
            logger.info("transcribe_audio: распознавание завершено, запуск Semantic Correction.")
            text = _correct_phonetic_errors(text)

        logger.info("transcribe_audio: транскрибация завершена (%d символов).", len(text))
        return text

    except Exception as exc:
        logger.error("transcribe_audio: ошибка транскрибации: %s", exc, exc_info=True)
        return f"[Ошибка транскрибации: {exc}]"

    finally:
        # Гарантированно удаляем временный файл, чтобы не засорять диск
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
            logger.debug("transcribe_audio: временный файл '%s' удалён.", tmp_path)

def _correct_phonetic_errors(text: str) -> str:
    """
    Использует MWS GPT для исправления фонетических ошибок и опечаток
    в транскрибированном тексте на основе бизнес-глоссария.
    """
    api_key = os.getenv("MWS_API_KEY")
    base_url = "https://api.gpt.mws.ru/v1/chat/completions"
    
    if not api_key or not text:
        return text

    prompt = f"""Исправь фонетические ошибки и опечатки в тексте, полученном после распознавания речи.
Особое внимание удели бизнес-терминам из глоссария: {BUSINESS_GLOSSARY}.
Верни только исправленный текст без лишних пояснений.

Текст для исправления: "{text}"
Исправленный текст:"""

    try:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": "mws-gpt-alpha",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2
        }
        
        with httpx.Client() as client:
            resp = client.post(base_url, headers=headers, json=payload, timeout=20.0)
            if resp.status_code == 200:
                result = resp.json()
                corrected_text = result['choices'][0]['message']['content'].strip()
                # Убираем кавычки, если модель их добавила
                corrected_text = corrected_text.strip('"').strip("'")
                logger.info("Semantic Correction: текст успешно исправлен.")
                return corrected_text
            else:
                logger.warning(f"Semantic Correction failed with status {resp.status_code}: {resp.text}")
    except Exception as e:
        logger.error(f"Semantic Correction error: {str(e)}")
    
    return text
