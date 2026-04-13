import httpx
from bs4 import BeautifulSoup
import logging

logger = logging.getLogger("web_tools")

async def parse_webpage(url: str) -> str:
    """
    Асинхронно загружает страницу и возвращает ее чистый текст.
    """
    try:
        async with httpx.AsyncClient(follow_redirects=True) as client:
            response = await client.get(url, timeout=10.0)
            response.raise_for_status()

        soup = BeautifulSoup(response.text, "html.parser")

        # Удаляем скрипты и стили
        for element in soup(["script", "style"]):
            element.decompose()

        # Получаем текст
        text = soup.get_text(separator="\n", strip=True)
        return text

    except Exception as exc:
        logger.error("Ошибка при парсинге URL %s: %s", url, exc, exc_info=True)
        return ""
