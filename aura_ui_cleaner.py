"""
title: AURA UI Cleaner
author: AURA
version: 1.0
description: Извлекает HTML-превью презентации из тега <aura_presentation>, передает его в системные Артефакты и полностью скрывает внутренний код из чата.
"""

import re
from typing import Callable

class Filter:
    def __init__(self):
        pass

    async def outlet(self, body: dict, __event_emitter__: Callable = None) -> dict:
        """Перехватывает сообщение ассистента до отрисовки в браузере"""

        messages = body.get("messages", [])
        if not messages:
            return body

        # Ловим последний месседж ассистента
        last_message = messages[-1]
        if last_message.get("role") != "assistant":
            return body

        content = last_message.get("content", "")
        
        # Ищем блок <aura_presentation> ... </aura_presentation>
        match = re.search(r'<aura_presentation>(.*?)</aura_presentation>', content, flags=re.DOTALL | re.IGNORECASE)
        
        if match:
            print("AURA UI CLEANER TRIGGERED - Extracting Artifact")  # Лог для терминала Docker
            
            # 1. Извлекаем сырой HTML-код презентации
            presentation_html = match.group(1).strip()
            
            if __event_emitter__:
                # 2. Вызываем боковую панель Артефактов через системный эмиттер
                await __event_emitter__({
                    "type": "artifact",
                    "data": {
                        "id": "aura-slides",
                        "type": "html",
                        "title": "AURA Presentation",
                        "content": presentation_html
                    }
                })

            # 3. Полностью удаляем технический код из чата
            # Оставляем только ту часть сообщения, которая находилась ВНЕ тега (наша UI-карточка)
            clean_content = content.replace(match.group(0), "").strip()
            
            # Присваиваем обратно в объект рендеринга
            body["messages"][-1]["content"] = clean_content

        return body
