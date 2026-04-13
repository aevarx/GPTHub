"""
title: AURA Canvas Filter
author: AURA
version: 1.4
description: Извлекает теги <aura-canvas> из ответа LLM, рендерит их в боковой панели OpenWebUI и предоставляет Fallback кнопки.
"""

import re
import time
from pydantic import BaseModel, Field
from typing import Callable

class Filter:
    class Valves(BaseModel):
        enable_styling: bool = Field(
            default=True, 
            description="Добавлять встроенные премиальные CSS-стили (слайды, неоновые акценты) в Canvas"
        )

    def __init__(self):
        self.valves = self.Valves()

    async def outlet(self, body: dict, __event_emitter__: Callable = None) -> dict:
        """Перехват сообщения перед отрисовкой в UI (после генерации LLM)"""

        messages = body.get("messages", [])
        if not messages:
            return body

        # Ловим последний месседж ассистента
        last_message = messages[-1]
        
        if last_message.get("role") != "assistant":
            return body

        content = last_message.get("content", "")
        
        # Ищем блок <aura-canvas> ... </aura-canvas>
        match = re.search(r'<aura-canvas>(.*?)</aura-canvas>', content, flags=re.DOTALL | re.IGNORECASE)
        
        if match:
            print("ARTIFACT SENT (FALLBACK MODE)")
            
            canvas_raw_content = match.group(1).strip()
            
            # 1. Извлекаем ссылку на скачивание для fallback-кнопки
            download_url = "#"
            url_match = re.search(r'href="([^"]+)"\s+class="aura-download-btn"', canvas_raw_content)
            if url_match:
                download_url = url_match.group(1)

            # 2. Оборачиваем в стильную CSS-обертку, если включено
            final_html = canvas_raw_content
            if self.valves.enable_styling:
                final_html = f"""
                <div style="font-family: 'Inter', system-ui, sans-serif; background: #0f172a; color: #f8fafc; padding: 25px; border-radius: 16px; min-height: 100vh;">
                    <style>
                        .aura-slide-card {{ background: rgba(30, 41, 59, 0.7); backdrop-filter: blur(10px); border-radius: 16px; padding: 25px; margin-bottom: 25px; border: 1px solid rgba(51, 65, 85, 0.5); transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1); box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.1); }}
                        .aura-slide-card:hover {{ transform: translateY(-4px); border-color: #3b82f6; box-shadow: 0 10px 25px -5px rgba(59, 130, 246, 0.25); }}
                        .aura-slide-title {{ font-size: 1.5rem; font-weight: 700; color: #60a5fa; border-bottom: 2px solid rgba(51, 65, 85, 0.5); padding-bottom: 12px; margin-top: 0; margin-bottom: 15px; text-transform: uppercase; letter-spacing: 0.05em; }}
                        .aura-slide-content {{ line-height: 1.7; font-size: 1.05rem; color: #e2e8f0; }}
                        .aura-slide-content ul {{ padding-left: 20px; }}
                        .aura-slide-content li {{ margin-bottom: 8px; }}
                        .aura-download-btn {{ display: none; }} /* Скрываем кнопку скачивания внутри canvas, так как она вынесена наружу */
                    </style>
                    <div class="aura-canvas">
                        {final_html}
                    </div>
                </div>
                """

            artifact_id = f"aura-slides-{int(time.time())}"

            if __event_emitter__:
                # Эмиттер статуса
                await __event_emitter__({
                    "type": "status", 
                    "data": {
                        "description": "Сборка AURA Canvas...", 
                        "done": True
                    }
                })

                # Финальный эмиттер с message event и экшеном
                await __event_emitter__({
                    "type": "message",
                    "data": {
                        "action": "canvas",
                        "id": artifact_id,
                        "title": "AURA Presentation",
                        "content": final_html
                    }
                })

            # 3. Интерактивная зачистка
            # Генерируем кнопки для ручного вызова, если слушатель не перехватил action: canvas.
            js_event = f"document.dispatchEvent(new CustomEvent('ShowArtifact', {{ detail: {{ id: '{artifact_id}', title: 'AURA Presentation', content: `{final_html}` }} }}))"
            
            replacement_text = f"""
🎨 **AURA Canvas**: Презентация сформирована.

<div style="display: flex; gap: 15px; margin-top: 15px; flex-wrap: wrap;">
  <button style="background: linear-gradient(135deg, #3b82f6, #2563eb); color: white; font-weight: bold; border: none; padding: 12px 20px; border-radius: 8px; cursor: pointer; box-shadow: 0 4px 6px -1px rgba(59, 130, 246, 0.3);" onclick="{js_event}">
    👀 Открыть презентацию вручную
  </button>

  <a href="{download_url}" target="_blank" style="background: linear-gradient(135deg, #10b981, #059669); color: white; font-weight: bold; padding: 12px 20px; border-radius: 8px; text-decoration: none; box-shadow: 0 4px 6px -1px rgba(16, 185, 129, 0.3); display: inline-flex; align-items: center;">
    📥 Скачать PPTX
  </a>
</div>
"""
            # Удаляем оригинальный блок и вставляем интерактивный ответ
            clean_content = content.replace(match.group(0), replacement_text)
            
            body["messages"][-1]["content"] = clean_content

        return body
