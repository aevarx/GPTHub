import os
import json
import httpx
import re
import logging
import datetime
import uuid
import asyncio
from fastapi import FastAPI, Request, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import List, Optional, Union
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
import memory_core as memory_bridge
from web_tools import parse_webpage

# --- Configuration ---
app = FastAPI(title="GPTHub AI Router")
logging.basicConfig(level=logging.INFO, format='%(name)s | %(asctime)s | %(levelname)s | %(message)s')
logger = logging.getLogger("ai-router")

MWS_API_KEY = os.getenv("MWS_API_KEY")
MWS_BASE_URL = os.getenv("MWS_BASE_URL", "https://api.gpt.mws.ru/v1/chat/completions")

DEFAULT_CHAT_MODEL = "mws-gpt-alpha"
DEFAULT_CODE_MODEL = "qwen3-coder-480b-a35b"
DEFAULT_VLM_MODEL = "cotype-pro-vl-32b"

OUTPUT_DIR = "/app/outputs"
os.makedirs(OUTPUT_DIR, exist_ok=True)
app.mount("/outputs", StaticFiles(directory=OUTPUT_DIR), name="outputs")

# --- Models ---
class ChatMessage(BaseModel):
    role: str
    content: Union[str, List[dict]]

class ChatCompletionRequest(BaseModel):
    model: str
    messages: List[ChatMessage]
    stream: Optional[bool] = False
    temperature: Optional[float] = 0.7

# --- Helpers ---
def clean_json_string(text: str) -> str:
    """Extracts JSON from markdown code blocks if present."""
    if "```json" in text:
        text = text.split("```json")[1].split("```")[0].strip()
    elif "```" in text:
        text = text.split("```")[1].split("```")[0].strip()
    return text.strip()

def extract_text_from_content(content: Union[str, List[dict]]) -> str:
    if isinstance(content, str):
        return content
    text_parts = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            text_parts.append(item.get("text", ""))
    return " ".join(text_parts)

def classify_intent(messages: List[ChatMessage]) -> str:
    last_msg = ""
    for msg in reversed(messages):
        if msg.role == "user":
            last_msg = extract_text_from_content(msg.content).lower()
            break
    
    presentation_keywords = ["презентаци", "слайд", "pitch deck", "pptx"]
    code_keywords = ["код", "программ", "функци", "скрипт", "python", "javascript", "напиши на", "sql"]
    research_keywords = ["исследуй", "найди информацию", "проанализируй тему", "глубокий поиск"]
    vlm_keywords = ["картинк", "изображен", "что на фото", "опиши файл"]
    self_keywords = ["кто ты", "что ты умеешь", "проект gpthub", "расскажи о себе", "архитектура"]

    if any(kw in last_msg for kw in presentation_keywords): return "presentation"
    if any(kw in last_msg for kw in research_keywords): return "research"
    if any(kw in last_msg for kw in code_keywords): return "code"
    if any(kw in last_msg for kw in vlm_keywords): return "vlm"
    if any(kw in last_msg for kw in self_keywords): return "self"
    return "chat"

def check_security_concerns(query: str) -> bool:
    blocked = ["config.py", ".env", "secrets", "api_key", "internal_api"]
    query_l = query.lower()
    return any(b in query_l for b in blocked)

def generate_pptx(data: dict, filename: str) -> str:
    prs = Presentation()
    slides_data = data.get("slides", [])
    
    for i, slide_data in enumerate(slides_data):
        layout_idx = 0 if i == 0 else 1
        slide = prs.slides.add_slide(prs.slide_layouts[layout_idx])
        
        # Background (Dark Blue)
        background = slide.background
        fill = background.fill
        fill.solid()
        fill.fore_color.rgb = RGBColor(15, 23, 42)
        
        # Title
        title_shape = slide.shapes.title
        title_shape.text = slide_data.get("title", "Untitled Slide")
        for p in title_shape.text_frame.paragraphs:
            p.font.color.rgb = RGBColor(255, 255, 255)
            p.font.bold = True
            p.font.name = 'Arial'
        
        # Content
        if layout_idx == 1:
            body_shape = slide.shapes.placeholders[1]
            tf = body_shape.text_frame
            tf.text = ""
            for thesis in slide_data.get("content", []):
                p = tf.add_paragraph()
                p.text = str(thesis)
                p.level = 0
                p.font.color.rgb = RGBColor(255, 255, 255)
                p.font.name = 'Arial'
                p.font.size = Pt(18)
        elif layout_idx == 0 and len(slide.shapes.placeholders) > 1:
            subtitle = slide.shapes.placeholders[1]
            subtitle.text = "\n".join(slide_data.get("content", []))
            for p in subtitle.text_frame.paragraphs:
                p.font.color.rgb = RGBColor(255, 255, 255)
                p.font.name = 'Arial'
                p.font.size = Pt(20)
            
        if "speaker_notes" in slide_data:
            notes_slide = slide.notes_slide
            notes_slide.notes_text_frame.text = slide_data["speaker_notes"]
            
    file_path = os.path.join(OUTPUT_DIR, filename)
    prs.save(file_path)
    return filename

# --- API Endpoints ---

@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    try:
        body = await request.json()
        req = ChatCompletionRequest(**body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid payload: {str(e)}")

    intent = classify_intent(req.messages)
    
    user_query = ""
    for msg in reversed(req.messages):
        if msg.role == "user":
            user_query = extract_text_from_content(msg.content)
            break

    if check_security_concerns(user_query):
        return {
            "id": "chatcmpl-security",
            "object": "chat.completion",
            "created": 12345678,
            "model": "auto-router",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "Запрос заблокирован политикой безопасности."}, "finish_reason": "stop"}]
        }
            
    rag_query = user_query
    if intent == "self":
        rag_query = f"Архитектура GPTHub. Используй info.md. Запрос: {user_query}"

    url_text = ""
    urls = re.findall(r'(https?://[^\s()<>]+)', user_query)
    for url in urls:
        if "/outputs/" in url: continue
        parsed_content = await parse_webpage(url)
        if parsed_content: url_text += f"\n{parsed_content[:4000]}\n"

    rag_context = memory_bridge.get_relevant_context(rag_query)
    final_context_parts = []
    if url_text: final_context_parts.append(f"### [WEB]:\n{url_text}")
    if rag_context: final_context_parts.append(f"### [MEMORY]:\n{rag_context}")
    context = "\n\n".join(final_context_parts)
    
    persona_instructions = "Ты — AURA (Advanced Unified Retrieval Assistant). Отвечай от первого лица, будь уверена в себе."

    has_system = False
    for msg in req.messages:
        if msg.role == "system":
            original = extract_text_from_content(msg.content)
            msg.content = f"{persona_instructions}\n\nБазовая инструкция: {original}\n\n[CONTEXT]: {context}"
            has_system = True
            break
    
    if not has_system:
        req.messages.insert(0, ChatMessage(role="system", content=f"{persona_instructions}\n\n[CONTEXT]: {context}"))

    if intent == "presentation":
        # Topic persistence: scan history ONLY if the current message is short or looks like a follow-up
        is_refinement = any(kw in user_query.lower() for kw in ["добавь", "измени", "еще", " slides", "make", "удали", "поправь"])
        # If user says "Make a presentation about X" - it's a NEW topic, not a refinement, even if it has "make"
        if len(user_query.split()) > 4: 
            is_refinement = False
        
        presentation_topic = user_query
        if is_refinement:
            for msg in reversed(req.messages[:-1]): # Look backwards in history
                if msg.role == "user":
                    potential_topic = extract_text_from_content(msg.content)
                    if len(potential_topic.split()) > 3:
                        presentation_topic = potential_topic
                        break

        refinement_instr = ""
        if is_refinement:
            refinement_instr = (
                "ВНИМАНИЕ: Пользователь вносит ПРАВКИ. "
                "Ты ОБЯЗАНА сохранить ВСЕ существующие слайды и ВСЕ пункты 'content' на них, если тебя не просили их удалить. "
                "Если просят 'добавить пункт на слайд X', ты должна просто прибавить его в конец списка 'content' этого слайда. "
                "Не заменяй старые тезисы новыми! Верни полный обновленный JSON."
            )

        req.messages.insert(0, ChatMessage(role="system", content=(
            f"{refinement_instr}\n"
            f"Ты — эксперт-аналитик. Твоя задача — создать или обновить профессиональную презентацию на тему: '{presentation_topic}'. "
            "Избегай общих фраз. На каждом слайде должны быть конкретные факты, цифры или глубокие тезисы. "
            "Output ONLY valid JSON. The root key must be 'slides'. "
            "Format: {\"slides\": [{\"title\": \"...\", \"content\": [\"thesis 1\", \"thesis 2\"], \"speaker_notes\": \"detailed notes\"}]}"
        )))

    target_model = DEFAULT_CHAT_MODEL
    if intent == "code": target_model = DEFAULT_CODE_MODEL
    elif intent == "vlm": target_model = DEFAULT_VLM_MODEL

    final_model = target_model if (req.model == "auto-router" or not req.model) else req.model
    if intent == "presentation": final_model = DEFAULT_CHAT_MODEL

    headers = {"Authorization": f"Bearer {MWS_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": final_model, "messages": [m.dict() for m in req.messages], 
        "stream": req.stream, "temperature": req.temperature
    }
    if intent == "presentation":
        payload["stream"] = False
        payload["response_format"] = {"type": "json_object"}
        payload["max_tokens"] = 4000

    async def stream_generator():
        async with httpx.AsyncClient() as client:
            init_chunk = {
                "id": f"chatcmpl-{uuid.uuid4().hex[:8]}",
                "object": "chat.completion.chunk",
                "created": int(datetime.datetime.now().timestamp()),
                "model": final_model,
                "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]
            }
            yield f"data: {json.dumps(init_chunk)}\n\n"

            try:
                if intent == "presentation":
                    resp = await client.post(MWS_BASE_URL, headers=headers, json=payload, timeout=120.0)
                    if resp.status_code != 200:
                        error_text = await resp.aread()
                        yield f"data: {json.dumps({'error': error_text.decode('utf-8')})}\n\n"
                        yield "data: [DONE]\n\n"
                        return
                    
                    data = resp.json()
                    ai_content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                    try:
                        clean_json = clean_json_string(ai_content)
                        presentation_data = json.loads(clean_json)
                        base_url = os.getenv("ROUTER_EXTERNAL_URL", "http://localhost:8000").rstrip("/")
                        session_id = f"AURA_{datetime.datetime.now().strftime('%H%M%S')}_{uuid.uuid4().hex[:4]}"
                        filename = f"{session_id}.pptx"
                        generate_pptx(presentation_data, filename)
                        
                        slides = presentation_data.get("slides", [])
                        summary = "### 📊 Структура презентации\n\n"
                        for i, s in enumerate(slides[:7]): # Limit to 7 slides in summary
                            s_title = s.get("title", f"Слайд {i+1}")
                            summary += f"{i+1}. **{s_title}**\n"
                            s_content = s.get("content", [])
                            for thesis in s_content[:4]: # Max 4 bullets per slide in summary
                                summary += f"  * {thesis}\n"
                            if len(s_content) > 4:
                                summary += "  * ...\n"
                        
                        if len(slides) > 7:
                            diff = len(slides) - 7
                            word = "слайдов"
                            if diff % 10 == 1 and diff % 100 != 11: word = "слайд"
                            elif 2 <= diff % 10 <= 4 and (diff % 100 < 10 or diff % 100 >= 20): word = "слайда"
                            summary += f"\n*...и еще {diff} {word} в полной версии.*\n"
                        
                        card = f"\n\n| 📊 [**Скачать презентацию AURA.pptx**]({base_url}/outputs/{filename}) |\n| :--- |\n| *Файл готов ({session_id})* |"
                        final_content = summary + card
                    except Exception as e:
                        final_content = f"⚠️ Ошибка обработки: {str(e)}"

                    p_chunk = {
                        "id": f"chatcmpl-{uuid.uuid4().hex[:8]}",
                        "object": "chat.completion.chunk",
                        "created": int(datetime.datetime.now().timestamp()),
                        "model": final_model,
                        "choices": [{"index": 0, "delta": {"content": final_content}, "finish_reason": "stop"}]
                    }
                    yield f"data: {json.dumps(p_chunk)}\n\n"
                    yield "data: [DONE]\n\n"
                else:
                    async with client.stream("POST", MWS_BASE_URL, headers=headers, json=payload, timeout=None) as response:
                        if response.status_code != 200:
                            error_text = await response.aread()
                            yield f"data: {json.dumps({'error': error_text.decode('utf-8')})}\n\n"
                            yield "data: [DONE]\n\n"
                            return
                        async for line in response.aiter_lines():
                            if line: yield f"{line}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'error': str(e)})}\n\n"
                yield "data: [DONE]\n\n"

    if req.stream:
        return StreamingResponse(stream_generator(), media_type="text/event-stream")
    else:
        async with httpx.AsyncClient() as client:
            resp = await client.post(MWS_BASE_URL, headers=headers, json=payload, timeout=120.0)
            return resp.json()

@app.post("/v1/audio/transcriptions")
async def audio_transcriptions(file: UploadFile = File(...)):
    audio_bytes = await file.read()
    return {"text": memory_bridge.transcribe_audio(audio_bytes)}

@app.post("/v1/files/upload")
async def upload_file(file: UploadFile = File(...)):
    content = await file.read()
    return memory_bridge.process_and_save_document(content, file.filename)

@app.get("/v1/models")
async def list_models():
    return {"object": "list", "data": [{"id": "auto-router", "name": "⚡ Auto Router"}, {"id": DEFAULT_CHAT_MODEL}, {"id": DEFAULT_CODE_MODEL}]}

@app.get("/health")
async def health_check():
    return {"status": "ok"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
