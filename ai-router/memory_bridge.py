import memory_core
from file_readers import extract_text_from_file

def get_relevant_context(user_query: str, user_id: str = "default") -> str:
    """Ищет контекст в ChromaDB"""
    return memory_core.get_relevant_context(user_query, user_id)

def process_and_save_document(file_bytes: bytes, filename: str, user_id: str = "default") -> dict:
    """Парсит PDF/CSV/Код и сохраняет в БД"""
    text = extract_text_from_file(file_bytes, filename)
    if not text or text.startswith("[Ошибка"):
        return {"status": "error", "message": text}
    return memory_core.process_and_save_document(text, filename, user_id)

def transcribe_audio(audio_bytes: bytes) -> str:
    """Транскрибирует аудио через локальный Whisper"""
    return memory_core.transcribe_audio(audio_bytes)
