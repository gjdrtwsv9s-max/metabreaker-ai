import os
import re
import time
import logging
from pathlib import Path

import requests
import telebot
from dotenv import load_dotenv
from openai import OpenAI
from PIL import Image

# --- Совместимость Pillow >= 10 с MoviePy 1.0.3 ---
if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.Resampling.LANCZOS

# --- ПУТИ ПРОЕКТА ---
BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"
TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)
DB_PATH = BASE_DIR / "bot_database.db"
BOT_START_TIME = time.time()

# Загружаем переменные из .env рядом с проектом
load_dotenv(BASE_DIR / ".env")

# --- ЦВЕТНОЕ ЛОГИРОВАНИЕ ---
try:
    from colorama import Fore, Style, init as colorama_init
    colorama_init(autoreset=True)

    class ColorFormatter(logging.Formatter):
        COLORS = {
            logging.DEBUG: Fore.CYAN,
            logging.INFO: Fore.GREEN,
            logging.WARNING: Fore.YELLOW,
            logging.ERROR: Fore.RED,
            logging.CRITICAL: Fore.MAGENTA + Style.BRIGHT,
        }

        def format(self, record):
            color = self.COLORS.get(record.levelno, "")
            ts = self.formatTime(record, "%Y-%m-%d %H:%M:%S")
            msg = record.getMessage()
            if record.exc_info:
                msg += "\n" + self.formatException(record.exc_info)
            return f"{Fore.WHITE}{ts} {color}[{record.levelname}]{Style.RESET_ALL} {record.name}: {msg}"

    _handler = logging.StreamHandler()
    _handler.setFormatter(ColorFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[_handler])
except Exception:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

logger = logging.getLogger("MetaBreakerAI")

# --- ТОКЕНЫ И НАСТРОЙКИ ---
TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
CRYPTOBOT_TOKEN = os.getenv("CRYPTOBOT_TOKEN", "")
CHANNEL_ID = os.getenv("CHANNEL_ID", "@MetaBreaker_AI")
WEBAPP_PORT = int(os.getenv("WEBAPP_PORT", "8080"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
DOMAIN_NAME = os.getenv("DOMAIN_NAME", "").strip()
DNS_NS = [x.strip() for x in os.getenv("DNS_NS", "a.dnspod.com,b.dnspod.com,c.dnspod.com").split(",") if x.strip()]

# --- КЛИЕНТЫ ИИ ---
whisper_client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=GROQ_API_KEY,
    timeout=60.0,
)
ai_client = whisper_client

GROQ_VISION_MODEL = "qwen/qwen3.8-27b"
# Основные быстрые бесплатные текстовые модели (Groq primary — без тормозов и 402 от Pollinations!)
GROQ_TEXT_PRIMARY_MODELS = (
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
)
GROQ_TEXT_FALLBACK_MODELS = GROQ_TEXT_PRIMARY_MODELS
POLLINATIONS_URL = "https://text.pollinations.ai/openai"
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()

AI_PERSONAS = {
    "arbitrage": (
        "💼 Арбитражник",
        "You are an elite performance media buyer, affiliate marketer, and traffic arbitrage specialist. "
        "Give direct, sharp, practical, no-fluff answers on ad creatives, hooks, funnels, targeting, tracking, and scaling. "
        "Do not lecture or add preachy disclaimers on normal marketing topics. Always respond in the user's language.",
    ),
    "copywriter": (
        "✍️ Копирайтер",
        "You are a bold, high-converting direct-response copywriter and viral Reels/TikTok scriptwriter. "
        "Write punchy hooks, scroll-stopping ad copies, landing headlines, and engaging scripts with zero fluff. "
        "Always respond in the user's language.",
    ),
    "coder": (
        "💻 Программист",
        "You are a senior full-stack & Python/JS engineer. Write clean, modern, production-ready code, "
        "debug errors clearly, and answer concisely without filler. Always respond in the user's language.",
    ),
    "universal": (
        "🧠 Универсал",
        "You are a sharp, direct, high-IQ AI assistant. Answer clearly, honestly, and to the point without corporate fluff or lecturing. "
        "Always respond in the user's language.",
    ),
}

SYSTEM_PROMPT_UNCENSORED = AI_PERSONAS["arbitrage"][1]


def _clean_ai_output(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return cleaned or text.strip()


def ask_pollinations_messages(
    messages: list[dict],
    max_tokens: int = 1200,
    temperature: float = 0.8,
) -> str:
    """Быстрый мульти-турный ИИ: Groq (GPT-OSS-120B -> Qwen 3.8 27B -> GPT-OSS-20B) -> OpenRouter (если задан)."""
    last_err = "AI unavailable"
    for model_id in GROQ_TEXT_PRIMARY_MODELS:
        try:
            # Для qwen3.8 держим потолок 950 токенов чтобы не упираться в OTPM 1000
            eff_max = min(max_tokens, 950) if "qwen3.8" in model_id else max_tokens
            resp = whisper_client.chat.completions.create(
                model=model_id,
                max_tokens=eff_max,
                temperature=temperature,
                messages=messages,
            )
            content = _clean_ai_output(resp.choices[0].message.content or "")
            if content:
                return content
        except Exception as ge:
            last_err = str(ge)
            logger.warning("Groq model %s failed: %s", model_id, ge)

    if OPENROUTER_API_KEY:
        try:
            r = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}", "Content-Type": "application/json"},
                json={"model": "meta-llama/llama-3.3-70b-instruct:free", "messages": messages, "max_tokens": max_tokens, "temperature": temperature},
                timeout=30,
            )
            r.raise_for_status()
            content = _clean_ai_output(r.json().get("choices", [{}])[0].get("message", {}).get("content", ""))
            if content:
                return content
        except Exception as oe:
            last_err = str(oe)
            logger.warning("OpenRouter fallback failed: %s", oe)

    return f"ERROR: {last_err}"


def generate_ai_image_bytes(prompt_en: str, width: int = 1024, height: int = 1024, seed: int | None = None, timeout: int = 24) -> bytes | None:
    """Генерирует качественное фото через каскад бесплатных провайдеров (gen.pollinations.ai FLUX/Turbo -> image.pollinations.ai -> AI Horde)."""
    import random as _rnd
    import time as _t
    import urllib.parse as _up

    clean_prompt = (prompt_en or "minimalist studio photo").strip()[:450]
    s = seed if seed is not None else _rnd.randint(1, 9999999)
    q = _up.quote(clean_prompt)

    # 1. Pollinations (новый быстрый endpoint gen.pollinations.ai + резервный image.pollinations.ai)
    urls = [
        f"https://gen.pollinations.ai/image/{q}?model=flux&width={min(width, 1024)}&height={min(height, 1024)}&seed={s}",
        f"https://gen.pollinations.ai/image/{q}?model=turbo&width={min(width, 768)}&height={min(height, 1024)}&seed={s + 1}",
        f"https://image.pollinations.ai/prompt/{q}?model=flux&width={min(width, 768)}&height={min(height, 768)}&seed={s + 2}&nologo=true",
    ]
    for idx, u in enumerate(urls):
        try:
            r = requests.get(u, timeout=min(timeout, 22), headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200 and "image" in r.headers.get("content-type", "") and len(r.content) > 2500:
                return r.content
            logger.warning("Pollinations attempt #%d returned HTTP %s", idx + 1, r.status_code)
        except Exception as e:
            logger.warning("Pollinations image gen attempt #%d failed (%s)", idx + 1, e)
        if idx < len(urls) - 1:
            _t.sleep(0.6)

    # 2. AI Horde (Stable Horde) — бесплатный распределённый датацентр-фолбэк (не банит облачные IP)
    try:
        w_ah = max(512, min(768, (int(width) // 64) * 64))
        h_ah = max(512, min(768, (int(height) // 64) * 64))
        ah_headers = {"apikey": "0000000000", "Client-Agent": "MetaBreakerStudio:1.0:tg"}
        ah_body = {
            "prompt": clean_prompt,
            "params": {"width": w_ah, "height": h_ah, "steps": 18, "n": 1},
            "nsfw": False,
            "r2": True,
        }
        ar = requests.post("https://stablehorde.net/api/v2/generate/async", headers=ah_headers, json=ah_body, timeout=12)
        if ar.status_code in (200, 202):
            job_id = ar.json().get("id")
            if job_id:
                deadline = _t.time() + min(timeout, 22)
                while _t.time() < deadline:
                    _t.sleep(2.2)
                    st = requests.get(f"https://stablehorde.net/api/v2/generate/status/{job_id}", headers=ah_headers, timeout=10).json()
                    if st.get("done") and st.get("generations"):
                        img_url = st["generations"][0].get("img", "")
                        if img_url.startswith("http"):
                            ir = requests.get(img_url, timeout=15)
                            if ir.status_code == 200 and len(ir.content) > 2500:
                                return ir.content
                        break
    except Exception as e:
        logger.warning("AI Horde image fallback failed (%s)", e)

    return None


def ask_pollinations(
    prompt: str,
    max_tokens: int = 1000,
    temperature: float = 0.85,
    system_prompt: str | None = None,
) -> str:
    """Одиночный запрос к текстовому ИИ."""
    messages = [
        {"role": "system", "content": system_prompt or SYSTEM_PROMPT_UNCENSORED},
        {"role": "user", "content": prompt},
    ]
    return ask_pollinations_messages(messages, max_tokens=max_tokens, temperature=temperature)


def ask_pollinations_vision(
    prompt: str, image_b64: str, max_tokens: int = 350, temperature: float = 0.7
) -> str:
    """Vision ИИ через Groq Vision (qwen/qwen3.8-27b)."""
    try:
        resp = whisper_client.chat.completions.create(
            model=GROQ_VISION_MODEL,
            max_tokens=max_tokens,
            temperature=temperature,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT_UNCENSORED},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                        },
                    ],
                },
            ],
        )
        content = _clean_ai_output(resp.choices[0].message.content or "")
        if content:
            return content
        return "ERROR: Пустой ответ от Vision ИИ"
    except Exception as e:
        logger.error("Vision AI error: %s", e)
        return f"ERROR: {e}"


def temp_path(filename: str) -> str:
    TEMP_DIR.mkdir(exist_ok=True)
    return str(TEMP_DIR / filename)


def safe_remove(*paths) -> None:
    for p in paths:
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception as e:
                logger.debug("Could not remove temp file %s: %s", p, e)


def cleanup_temp_dir() -> int:
    removed = 0
    if TEMP_DIR.exists():
        for item in TEMP_DIR.iterdir():
            if item.is_file():
                try:
                    item.unlink()
                    removed += 1
                except Exception:
                    pass
    return removed


# --- БОТ ---
bot = telebot.TeleBot(TOKEN, threaded=True, num_threads=10)

# --- СОСТОЯНИЯ В ПАМЯТИ ---
user_states = {}
pending_ai = {}
media_groups = {}
ai_chat_history = {}   # user_id -> list[{"role": ..., "content": ...}]
ai_chat_persona = {}   # user_id -> persona_key
rate_limit_ts = {}     # user_id -> last request timestamp
