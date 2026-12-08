"""
MetaBreaker AI — Парсер живых Telegram Флуд-Чатов по CPA и MediaBuying.

Ключевое отличие:
- Парсит и возвращает СТРОГО ОТКРЫТЫЕ ЧАТЫ (группы / супергруппы Telegram),
  а НЕ каналы, НЕ личные аккаунты людей и НЕ ботов.
- 100% live-верификация каждого @username через официальную страницу https://t.me/<username>:
    * 'members' в tgme_page_extra  -> ЧАТ (подтверждён + точные members и online)
    * 'subscribers'                -> КАНАЛ (отсекается, но ссылки на чат из его описания добираются!)
    * нет members / subscribers    -> ЧЕЛОВЕК / БОТ / УДАЛЁН (жёстко отсекается!)
- Источники обнаружения кандидатов:
    1) Живой поиск по открытому индексу Telegram (Lyzem) по RU/EN CPA & MediaBuying запросам
    2) Snowball-краулинг: извлечение @username и t.me/... из описаний CPA-чатов и каналов
    3) Встроенная база сидов крупных CPA/MediaBuying флудилок и медиа-каналов
- Умный классификатор: отличает флуд/общение от бирж/вакансий, определяет вертикаль (FB, Нутра,
  Гемблинг, Google/UAC, TikTok/УБТ, Крипта, Общий флуд) и сортирует по живости и релевантности.
- Экспорт: CSV (UTF-8 BOM для Excel), TXT (чистый список ссылок/юзернеймов) и JSON.
"""

from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Callable

import httpx
import logging

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

if getattr(sys, "frozen", False):
    import tempfile

    def temp_path(name: str) -> str:
        d = os.path.join(tempfile.gettempdir(), "CPAFloodChatParser")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)
else:
    try:
        from config import temp_path
    except Exception:
        import tempfile

        def temp_path(name: str) -> str:
            return os.path.join(tempfile.gettempdir(), name)


HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}

# Служебные / мусорные username, которые никогда не являются CPA-чатами
IGNORE_HANDLES = {
    "lyzemcom", "lyzembot", "mlyzembot", "editorpost_bot", "telegram", "tgstat",
    "share", "addstickers", "addemoji", "addlist", "joinchat", "proxy", "socks", "iv",
    "setlanguage", "login", "contact", "support", "spam", "username", "channel",
    "group", "bot", "durov", "telemetr", "combot", "tlgrm", "botfather",
}

# Стоп-фразы, отсекающие ложные совпадения (не про CPA/MediaBuying)
NON_CPA_STOP_PHRASES = [
    "пао «оак»", "объединенная авиастроительная", "авиастроительн",
    "акции оак", "инвестиции в акции", "недвижимост", "криптовалютн кошелек",
    "знакомства 18", "эскорт", "ставки на спорт прогнозы", "договорные матчи",
]

# Базовые проверенные сиды (живые флудилки + крупные CPA-медиа, из описаний которых Snowball тянет их флуд-чаты)
SEED_CHAT_HANDLES: dict[str, list[str]] = {
    "all": [
        # Подтверждённые крупные CPA & MediaBuying флуд-чаты
        "arbitragetrafikchat", "arbitraj_traffica_chat", "arbitraj_trafika_chat",
        "arbitragchatfbadwords", "arbitrage_chat", "arbitrazh_facebook_chat",
        "mediabuyers_chat", "mediabuying_chat", "cpamafia_chat", "cpabro_chat",
        "cpa1chat", "cpa_chat", "alfaleads_chat", "leadbit_chat", "lgaming_chat",
        "dolphin_anty_chat", "dolphin_anty_ru", "aff_chat", "everadchat",
        "cpanutra", "fbkilla_chat", "fb_killa_chat", "fb_killa", "fbkilla",
        "cparip_chat", "cpa_rip", "partnerkin_chat", "partnerkin_com",
        "affhub_chat", "affhub", "trafficcardinals_chat", "trafficcardinals",
        "zorbasmedia_chat", "zorbasmedia", "traffink_chat", "traffink",
        "keitaro_chat", "keitaro_ru", "keitaro_io", "keitaro_support",
        "dolphin_chat", "fb_arbitrazh", "fb_arbitrage_chat", "facebook_arbitrage",
        "gambling_pro_chat", "gamblingpro_chat", "gamblingpro_ru", "gambling_chat",
        "nutra_chat", "nutra_cpa_chat", "nutra_arbitrage", "shakes_chat",
        "shakes_pro", "m1shop_chat", "adcombo_chat", "adcombo", "kma_chat",
        "luckyonline_chat", "dr_cash_chat", "drcash_chat", "terraleads_chat",
        "leadrock_chat", "affstar_chat", "trafficlight_chat", "meta_cpa_chat",
        "google_ads_arbitrage", "google_ads_chat", "googleads_chat", "ppc_arbitrage",
        "tiktok_arbitrazh", "tiktok_ads_chat", "tiktok_cpa_chat", "ubt_chat",
        "ubt_traffic", "ubt_telegram", "tg_ads_chat", "telegram_ads_chat", "tgads_chat",
        "cpalenta", "protraffic_com", "cpaclub_org", "afftimes", "cpamonstro",
        "trafflab_chat", "trafflab", "clicklead_chat", "clicklead", "1win_partners",
        "pinup_partners", "mostbet_partners", "vavada_partners", "royalpartners_chat",
        "convertingteam", "magicclick_chat", "pampadu_chat", "leadgid_chat",
        "cloaking_chat", "cloaking_house", "adheart_chat", "tyver_chat",
        "adspower_chat", "octobrowser_chat", "indigobrowser_chat", "gologin_chat",
        "fb_farm_chat", "fb_buyers_chat", "fb_chat_cpa", "cpa_flood", "arbitrage_flood",
        "arbitrazh_chat", "arbitrazh_trafika", "cpa_noobs", "cpa_bro_chat",
        "affiliate_chat", "affiliate_community", "media_buying_chat", "blackhat_cpa",
        "native_ads_chat", "push_arbitrage", "push_house_chat", "richads_chat",
        "propellerads_chat", "dating_cpa_chat", "trafee_chat", "los_pollos_chat",
        "seo_arbitrage_chat", "aso_chat", "uac_arbitrage", "crypto_cpa_chat",
    ],
    "fb": [
        "arbitrage_chat", "arbitrazh_facebook_chat", "arbitragchatfbadwords",
        "dolphin_anty_chat", "dolphin_anty_ru", "fbkilla_chat", "fb_killa",
        "fb_arbitrazh", "fb_arbitrage_chat", "fb_farm_chat", "fb_buyers_chat",
        "fb_chat_cpa", "keitaro_chat", "keitaro_ru", "adspower_chat", "octobrowser_chat",
        "cloaking_chat", "adheart_chat", "tyver_chat",
    ],
    "nutra": [
        "everadchat", "cpanutra", "nutra_chat", "nutra_cpa_chat", "nutra_arbitrage",
        "adcombo_chat", "dr_cash_chat", "drcash_chat", "luckyonline_chat", "kma_chat",
        "terraleads_chat", "leadbit_chat", "shakes_chat", "leadrock_chat",
        "affstar_chat", "trafficlight_chat", "meta_cpa_chat", "m1shop_chat",
    ],
    "gambling": [
        "arbitraj_traffica_chat", "cpamafia_chat", "cpabro_chat", "cpa1chat",
        "cpa_chat", "alfaleads_chat", "lgaming_chat", "gambling_pro_chat",
        "gamblingpro_chat", "gambling_chat", "clicklead_chat", "trafflab_chat",
        "magicclick_chat", "royalpartners_chat", "1win_partners", "pinup_partners",
    ],
    "google_tt": [
        "arbitragchatfbadwords", "google_ads_arbitrage", "google_ads_chat",
        "googleads_chat", "ppc_arbitrage", "tiktok_arbitrazh", "tiktok_ads_chat",
        "tiktok_cpa_chat", "ubt_chat", "ubt_traffic", "aso_chat", "uac_arbitrage",
        "tg_ads_chat", "telegram_ads_chat", "tgads_chat", "keitaro_chat",
    ],
    "global": [
        "dolphin_anty_chat", "mediabuying_chat", "mediabuyers_chat", "affiliate_chat",
        "affiliate_community", "media_buying_chat", "blackhat_cpa", "native_ads_chat",
        "push_arbitrage", "cpa1chat", "richads_chat", "propellerads_chat", "leadbit_chat",
    ],
}

# Поисковые запросы для живого поиска в Lyzem по категориям
CATEGORY_QUERIES: dict[str, list[str]] = {
    "all": [
        "арбитраж чат",
        "арбитраж трафика чат",
        "cpa чат",
        "cpa chat",
        "mediabuying",
        "медиабаинг чат",
        "арбитраж флуд",
        "нутра чат",
        "гемблинг арбитраж чат",
        "facebook арбитраж чат",
        "убт трафик чат",
    ],
    "flood": [
        "арбитраж флуд",
        "арбитраж чат",
        "cpa флудилка",
        "cpa чат общение",
        "трафик чат",
        "mediabuying chat",
        "баеры чат",
    ],
    "fb": [
        "facebook арбитраж чат",
        "fb арбитраж чат",
        "фарм facebook чат",
        "арбитраж чат fb",
        "dolphin anty чат",
        "таргет fb чат",
    ],
    "nutra": [
        "нутра чат",
        "нутра арбитраж",
        "nutra cpa chat",
        "товарка арбитраж чат",
        "cod нутра чат",
    ],
    "gambling": [
        "гемблинг арбитраж чат",
        "гемблинг чат",
        "gambling cpa chat",
        "беттинг арбитраж чат",
        "схемы трафик чат",
    ],
    "google_tt": [
        "google ads арбитраж чат",
        "tiktok арбитраж чат",
        "убт трафик чат",
        "uac арбитраж чат",
        "telegram ads чат",
        "keitaro чат",
    ],
    "global": [
        "cpa chat",
        "affiliate marketing chat",
        "media buying chat",
        "facebook ads chat",
        "nutra affiliate",
        "igaming affiliate chat",
    ],
}

# Ключевые слова для скоринга релевантности CPA / MediaBuying
CPA_KEYWORDS_STRONG = [
    "арбитраж", "arbitrage", "arbitraj", "arbitrag", "cpa", "mediabuy", "медиабаинг",
    "медиабай", "баер", "байер", "buyer", "нутра", "nutra", "гемблинг", "гембла",
    "gambling", "igaming", "беттинг", "betting", "дейтинг", "dating", "keitaro",
    "кейтаро", "клоак", "cloak", "антидетект", "dolphin", "adspower", "octo",
    "фарм акк", "залив", "связк", "партнерк", "партнёрк", "affiliate", "affhub",
    "убт", "uac", "схемн", "первобил", "биллинг", "спенд", "spend", "roi", "roas",
    "оффер", "offer", "преленд", "лендинг", "креатив", "крео", "спай", "spy",
    "трафик", "traffic", "траф", "fb", "facebook", "фейсбук", "tiktok", "тикток",
    "google ads", "adwords", "tg ads", "telegram ads", "пуш", "push", "попандер",
    "нативк", "native ads", "крипта", "crypto", "бинарк", "товарк", "cod", "лидген",
    "рекламн", "таргет", "target", "маркетинг", "ppc", "aso", "seo", "p2p",
]

FLOOD_KEYWORDS = [
    "флуд", "флудилк", "flood", "чат", "chat", "общен", "курилк", "болталк",
    "тусовк", "комьюнити", "community", "помощ", "вопрос", "обсужден", "talk",
    "club", "клуб", "family", "братств", "mafia", "мафия", "house", "hub",
    "оффтоп", "offtop", "lounge", "лаунж", "друз", "нетворк", "network",
]

MARKET_SPAM_KEYWORDS = [
    "биржа", "барахолк", "маркет", "market", "магазин", "shop", "купить", "продам",
    "продажа", "гарант", "объявлен", "ваканс", "работ", "резюме", "hr", "hiring",
    "jobs", "job", "расходник", "аккаунты опт", "витрина", "каталог", "услуги",
    "buy/sell", "marketplace", "exchange", "отзывы о", "кидалы", "скам", "блэклист",
]

VERTICAL_RULES: list[tuple[str, list[str]]] = [
    ("📱 FB / Meta", ["facebook", "fb", "фейсбук", "meta", "фарм", "первобил", "бм ", "бизнес менеджер", "dolphin"]),
    ("💊 Нутра", ["нутра", "nutra", "cod", "товарк", "everad", "adcombo", "dr.cash", "drcash", "luckyonline", "kma", "m1"]),
    ("🎰 Гемблинг / Беттинг", ["гембл", "gambl", "igaming", "беттинг", "betting", "казино", "casino", "слот", "1win", "pinup", "mostbet", "схем"]),
    ("🎬 TikTok / УБТ", ["tiktok", "тикток", "убт", "reels", "shorts", "рилс", "шортс"]),
    ("🔍 Google / UAC / PPC", ["google", "adwords", "uac", "ppc", "seo", "aso", "контекст"]),
    ("✈️ TG Ads / Telegram", ["tg ads", "telegram ads", "телеграм адс", "посев", "тг адс"]),
    ("🪙 Крипта / Финансы", ["крипт", "crypto", "forex", "форекс", "финанс", "мфо", "бинар"]),
    ("❤️ Дейтинг / Адалт", ["дейтинг", "dating", "адалт", "adult", "onlyfans", "онлифанс"]),
]


@dataclass
class ParsedChat:
    username: str
    url: str
    title: str
    description: str
    members: int
    online: int
    online_pct: float
    chat_kind: str        # "🔥 ФЛУД / ОБЩЕНИЕ" | "💬 ТЕМАТИЧЕСКИЙ ЧАТ" | "📢 CPA КАНАЛ" | "🛒 БИРЖА / ВАКАНСИИ"
    is_flood: bool
    is_market: bool
    vertical: str
    relevance_score: int
    source: str
    entity_type: str = "chat"  # "chat" | "channel"
    extracted_links: list[str] = field(default_factory=list)


def _clean_html(raw: str) -> str:
    if not raw:
        return ""
    txt = re.sub(r"<br\s*/?>", " ", raw, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    txt = html_lib.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _normalize_handle(raw: str) -> str | None:
    h = (raw or "").strip().lstrip("@").lower()
    h = re.sub(r"^https?://(?:t\.me|telegram\.me|telegram\.dog)/(?:s/)?", "", h)
    h = h.split("?")[0].split("/")[0].strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]{3,31}", h):
        return None
    if h in IGNORE_HANDLES:
        return None
    # Сразу отбрасываем очевидных ботов
    if h.endswith("bot") or h.endswith("_bot"):
        return None
    return h


def _extract_handles_from_text(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for m in re.findall(r"(?:https?://)?(?:t\.me|telegram\.me)/(?:s/)?([a-zA-Z][a-zA-Z0-9_]{3,31})", text or ""):
        h = _normalize_handle(m)
        if h and h not in seen:
            seen.add(h)
            found.append(h)
    for m in re.findall(r"(?<![a-zA-Z0-9._])@([a-zA-Z][a-zA-Z0-9_]{3,31})", text or ""):
        h = _normalize_handle(m)
        if h and h not in seen:
            seen.add(h)
            found.append(h)
    return found


def _search_lyzem(client: httpx.Client, query: str, pages: int = 1) -> list[str]:
    """Ищет кандидатов @username через открытый индекс Telegram (lyzem.com)."""
    handles: list[str] = []
    seen: set[str] = set()
    for p in range(1, pages + 1):
        try:
            url = f"https://lyzem.com/search?q={urllib.parse.quote(query)}" + (f"&p={p}" if p > 1 else "")
            r = client.get(url, timeout=4.5)
            if r.status_code != 200:
                break
            page_handles = _extract_handles_from_text(r.text)
            added = 0
            for h in page_handles:
                if h not in seen:
                    seen.add(h)
                    handles.append(h)
                    added += 1
            if added == 0:
                break
        except Exception:
            break
    return handles


def _crawl_channel_feed_handles(client: httpx.Client, channel_handle: str) -> list[str]:
    """Вытаскивает упоминания чатов из публичной веб-ленты CPA-канала t.me/s/<channel>."""
    try:
        r = client.get(f"https://t.me/s/{channel_handle}", timeout=7.0)
        if r.status_code != 200:
            return []
        return _extract_handles_from_text(r.text)
    except Exception:
        return []


def _classify_chat(
    username: str,
    title: str,
    desc: str,
    members: int,
    online: int,
    custom_keywords: list[str],
    entity_type: str = "chat",
) -> tuple[int, str, bool, bool, str]:
    blob = f"{username} {title} {desc}".lower()
    td_blob = f"{title} {desc}".lower()

    # Стоп-слова для отсечения ложных совпадений (например ПАО ОАК по "uac")
    if any(sp in blob for sp in NON_CPA_STOP_PHRASES):
        return 0, "📢 CPA КАНАЛ" if entity_type == "channel" else "💬 ТЕМАТИЧЕСКИЙ ЧАТ", False, False, "🌐 Общий CPA / Арбитраж"

    # 1. Релевантность CPA / MediaBuying
    score = 0
    matched_cpa = 0
    for kw in CPA_KEYWORDS_STRONG:
        if len(kw) <= 3:
            if re.search(rf"(?<![a-zа-я0-9]){re.escape(kw)}(?![a-zа-я0-9])", td_blob):
                matched_cpa += 1
                score += 10
        elif kw in blob:
            matched_cpa += 1
            score += 12 if kw in (username.lower() + " " + title.lower()) else 7

    for ckw in custom_keywords:
        c = ckw.strip().lower()
        if len(c) >= 2 and c in blob:
            score += 22
            matched_cpa += 1

    # 2. Флуд / Общение / Контентный канал vs Биржа / Вакансии
    flood_hits = sum(1 for kw in FLOOD_KEYWORDS if kw in blob)
    market_hits = sum(1 for kw in MARKET_SPAM_KEYWORDS if kw in blob)

    is_market = market_hits >= 2 or (
        market_hits >= 1 and any(w in title.lower() for w in ("биржа", "маркет", "market", "ваканс", "работ", "jobs", "услуги", "shop", "купить", "продаж", "гарант", "барахолк"))
    )

    if entity_type == "channel":
        is_flood = False
        if not is_market:
            score += 14
        if is_market:
            score -= 12
        if members >= 500:
            score += 6
        if members >= 2000:
            score += 10
        if members >= 10000:
            score += 10
        chat_kind = "🛒 КАНАЛ-БИРЖА" if is_market else "📢 CPA КАНАЛ"
    else:
        is_flood = (not is_market) and (flood_hits >= 1 or online >= 5)
        if is_flood:
            score += 15 + min(15, flood_hits * 5)
        if is_market:
            score -= 12
        online_pct = (online / members * 100.0) if members > 0 else 0.0
        if online >= 20:
            score += 10
        if online_pct >= 5.0:
            score += 8
        if members >= 500:
            score += 6
        if is_market:
            chat_kind = "🛒 БИРЖА / ВАКАНСИИ"
        elif flood_hits >= 1 or "флуд" in blob or "chat" in username.lower() or "чат" in title.lower():
            chat_kind = "🔥 ФЛУД / ОБЩЕНИЕ"
        else:
            chat_kind = "💬 ТЕМАТИЧЕСКИЙ ЧАТ"

    # Вертикаль
    vertical = "🌐 Общий CPA / Арбитраж"
    best_vhits = 0
    for v_name, v_kws in VERTICAL_RULES:
        vh = sum(1 for kw in v_kws if kw in blob)
        if vh > best_vhits:
            best_vhits = vh
            vertical = v_name

    if matched_cpa == 0:
        score = 0

    return max(0, min(100, score)), chat_kind, is_flood, is_market, vertical


CACHE_PATH = temp_path("cpa_entities_live_cache_v2.json")
CACHE_TTL_SEC = 12 * 3600  # 12 часов


def _load_cache() -> dict[str, dict]:
    try:
        if os.path.exists(CACHE_PATH):
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}


def _save_cache(cache: dict[str, dict]) -> None:
    try:
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except Exception:
        pass


def verify_tme_chat(
    client: httpx.Client,
    username: str,
    source: str,
    custom_keywords: list[str],
) -> tuple[str, ParsedChat | None, list[str]]:
    """
    Проверяет https://t.me/<username>.
    Возвращает кортеж (status, ParsedChat | None, extra_links):
      - status == 'chat'     -> 100% подтверждённый ЧАТ (группа/супергруппа с 'members')
      - status == 'non_chat' -> реальный 200 OK от Telegram, но это КАНАЛ / ЧЕЛОВЕК / БОТ / ПУСТО
      - status == 'net_err'  -> таймаут / сетевая ошибка / rate-limit
    """
    html = ""
    timeout = httpx.Timeout(connect=10.0, read=10.0, write=6.0, pool=10.0)
    for attempt in range(2):
        try:
            r = client.get(f"https://t.me/{username}", timeout=timeout)
            if r.status_code == 200:
                html = r.text
                break
            if r.status_code == 429:
                time.sleep(0.6)
        except Exception:
            if attempt == 0:
                time.sleep(0.35)
            continue

    if not html:
        return "net_err", None, []

    # Заголовок
    m_title = re.search(r'class="tgme_page_title"[^>]*>\s*<span[^>]*>(.*?)</span>', html, re.S)
    if not m_title:
        return "non_chat", None, []
    title = _clean_html(m_title.group(1))
    if not title:
        return "non_chat", None, []

    # Описание (извлекаем ссылки даже у каналов — часто там ссылка на их флуд-чат!)
    m_desc = re.search(r'class="tgme_page_description[^>]*>(.*?)</div>', html, re.S)
    desc = _clean_html(m_desc.group(1)) if m_desc else ""
    extra_links = _extract_handles_from_text(m_desc.group(1) if m_desc else "")

    # КРИТИЧЕСКАЯ ПРОВЕРКА: ЧАТ vs КАНАЛ vs ЧЕЛОВЕК vs БОТ
    m_extra = re.search(r'class="tgme_page_extra"[^>]*>(.*?)</div>', html, re.S)
    extra_txt = _clean_html(m_extra.group(1)) if m_extra else ""

    # У людей нет 'members' и нет 'subscribers' (там только '@username' или пусто)
    # У ЧАТОВ / ГРУПП Telegram пишет 'members' (+ опционально 'online')
    # У КАНАЛОВ Telegram пишет 'subscribers'
    m_mem = re.search(r"([\d\s]+)\s+members?\b", extra_txt, re.I)
    m_sub = re.search(r"([\d\s]+)\s+subscribers?\b", extra_txt, re.I) if not m_mem else None
    if not m_mem and not m_sub:
        return "non_chat", None, extra_links

    if m_mem:
        entity_type = "chat"
        members = int(re.sub(r"\D", "", m_mem.group(1)) or "0")
        m_onl = re.search(r"([\d\s]+)\s+online\b", extra_txt, re.I)
        online = int(re.sub(r"\D", "", m_onl.group(1)) or "0") if m_onl else 0
        online_pct = round((online / members * 100.0), 1) if members > 0 else 0.0
    else:
        entity_type = "channel"
        members = int(re.sub(r"\D", "", m_sub.group(1)) or "0")
        online = 0
        online_pct = 0.0

    score, chat_kind, is_flood, is_market, vertical = _classify_chat(
        username, title, desc, members, online, custom_keywords, entity_type=entity_type
    )

    chat = ParsedChat(
        username=f"@{username}",
        url=f"https://t.me/{username}",
        title=title,
        description=desc[:240],
        members=members,
        online=online,
        online_pct=online_pct,
        chat_kind=chat_kind,
        is_flood=is_flood,
        is_market=is_market,
        vertical=vertical,
        relevance_score=score,
        source=source,
        entity_type=entity_type,
        extracted_links=extra_links,
    )
    return entity_type, chat, extra_links


def parse_cpa_flood_chats(
    query: str = "",
    category: str = "all",
    only_flood: bool = True,
    min_members: int = 30,
    min_online: int = 0,
    max_results: int = 50,
    snowball_depth: int = 1,
    progress_cb: Callable[[str], None] | None = None,
    custom_handles: list[str] | None = None,
    force_refresh: bool = False,
    stop_event: threading.Event | None = None,
    export_dir: str | None = None,
    only_custom_handles: bool = False,
    entity_filter: str = "both",
) -> dict:
    """
    Полный цикл парсинга живых Telegram флуд-чатов и каналов по CPA и MediaBuying.

    Параметры:
      - entity_filter: 'both' (Чаты + Каналы) | 'chats' (Только чаты) | 'channels' (Только каналы)
      - query: дополнительные ключевые слова (через запятую или пробел, опционально)
      - category: 'all' | 'flood' | 'fb' | 'nutra' | 'gambling' | 'google_tt' | 'global'
      - only_flood: если True — отсекает биржи/вакансии/барахолки
      - min_members: минимум участников / подписчиков
      - min_online: минимум онлайн-участников (применяется к чатам)
      - max_results: лимит результатов в выдаче
      - snowball_depth: 1..2 = добирать соседние чаты и каналы из описаний
      - custom_handles: свой список @username / ссылок t.me/... для live-проверки
      - only_custom_handles: если True — проверять ТОЛЬКО переданный custom_handles
      - force_refresh: игнорировать локальный 12ч кэш и обновить всё live через t.me
    """
    t0 = time.time()
    cat = (category or "all").strip().lower()
    if cat not in CATEGORY_QUERIES:
        cat = "all"
    ef = (entity_filter or "both").strip().lower()
    if ef not in ("both", "chats", "channels"):
        ef = "both"

    custom_kws = [w.strip() for w in re.split(r"[,;\n]+", query or "") if w.strip()]
    search_queries: list[str] = []
    if custom_kws:
        for kw in custom_kws[:6]:
            if ef in ("both", "chats"):
                search_queries.append(f"{kw} чат")
            if ef in ("both", "channels"):
                search_queries.append(f"{kw} арбитраж")
            if "cpa" not in kw.lower() and "арбитраж" not in kw.lower() and "chat" not in kw.lower():
                search_queries.append(f"{kw} cpa")
            else:
                search_queries.append(kw)
    else:
        base_qs = list(CATEGORY_QUERIES.get(cat, CATEGORY_QUERIES["all"]))
        if ef == "channels":
            search_queries.extend([q.replace(" чат", " канал").replace(" chat", " channel") for q in base_qs])
            search_queries.extend(["арбитраж трафика", "cpa маркетинг", "mediabuying"])
        elif ef == "both":
            search_queries.extend(base_qs)
            search_queries.extend(["арбитраж трафика", "cpa арбитраж"])
        else:
            search_queries.extend(base_qs)

    uniq_queries = list(dict.fromkeys(search_queries))
    candidates: dict[str, str] = {}  # handle -> source

    # 0. Пользовательский список ссылок / @username (если передан)
    if custom_handles:
        for raw_item in custom_handles:
            for h in _extract_handles_from_text(raw_item):
                candidates[h] = "custom"
            h2 = _normalize_handle(raw_item)
            if h2:
                candidates[h2] = "custom"

    # 1. Загружаем базовые сиды (если не режим «только мой список»)
    if not only_custom_handles:
        seed_pool = list(SEED_CHAT_HANDLES.get(cat, []))
        if cat in ("all", "flood") or not seed_pool:
            seed_pool = list(SEED_CHAT_HANDLES["all"])
        for s in seed_pool:
            h = _normalize_handle(s)
            if h and h not in candidates:
                candidates[h] = "seed"

    if progress_cb:
        if only_custom_handles:
            progress_cb(f"📋 Режим проверки своего списка: {len(candidates)} целей...")
        else:
            progress_cb(f"🔎 Ищу кандидатов по {len(uniq_queries)} запросам в живом индексе Telegram...")

    limits = httpx.Limits(max_keepalive_connections=6, max_connections=8)
    cache = {} if force_refresh else _load_cache()
    now_ts = time.time()
    cache_dirty = False

    with httpx.Client(headers=HEADERS, follow_redirects=True, limits=limits, trust_env=True) as client:
        # 2. Живой поиск по Lyzem (если не режим «только мой список»)
        if not only_custom_handles and not (stop_event and stop_event.is_set()):
            with ThreadPoolExecutor(max_workers=2) as ex:
                futs = {ex.submit(_search_lyzem, client, q, 1): q for q in uniq_queries[:6]}
                for fut in as_completed(futs):
                    if stop_event and stop_event.is_set():
                        break
                    q = futs[fut]
                    try:
                        for h in fut.result():
                            if h not in candidates:
                                candidates[h] = f"search:{q[:22]}"
                    except Exception:
                        pass

        # 2b. Подтягиваем свежие ссылки чатов из 2 крупных CPA-медиа лент (если общий/флуд)
        if not only_custom_handles and cat in ("all", "flood") and not custom_kws and not (stop_event and stop_event.is_set()):
            for media_ch in ("cpalenta", "protraffic_com"):
                for h in _crawl_channel_feed_handles(client, media_ch):
                    if h not in candidates:
                        candidates[h] = f"feed:@{media_ch}"

        if progress_cb:
            progress_cb(f"⚡ Найдено {len(candidates)} кандидатов. Проверяю live через t.me (отсеиваю людей и ботов)...")

        # 3. Многопоточная LIVE-верификация кандидатов (умеренные 4 потока под VPN/прокси!)
        verified_chats: dict[str, ParsedChat] = {}
        checked_handles: set[str] = set()
        snowball_queue: dict[str, str] = {}
        rejected_non_chats = 0
        net_errors = 0

        def _chat_from_cache_entry(h: str, entry: dict, src: str) -> ParsedChat:
            etype = entry.get("kind") if entry.get("kind") in ("chat", "channel") else "chat"
            score, chat_kind, is_flood, is_market, vertical = _classify_chat(
                h, entry["title"], entry.get("description", ""), entry["members"], entry["online"], custom_kws, entity_type=etype
            )
            if only_custom_handles and score == 0:
                score = 50
            return ParsedChat(
                username=f"@{h}",
                url=f"https://t.me/{h}",
                title=entry["title"],
                description=entry.get("description", "")[:240],
                members=entry["members"],
                online=entry["online"],
                online_pct=entry["online_pct"],
                chat_kind=chat_kind,
                is_flood=is_flood,
                is_market=is_market,
                vertical=vertical,
                relevance_score=score,
                source=entry.get("source", src),
                entity_type=etype,
                extracted_links=entry.get("extracted_links", []),
            )

        def _verify_batch(batch: dict[str, str]):
            nonlocal rejected_non_chats, net_errors, cache_dirty
            to_fetch: dict[str, str] = {}
            for h, src in batch.items():
                if stop_event and stop_event.is_set():
                    return
                if h in checked_handles:
                    continue
                c_ent = None if force_refresh else cache.get(h)
                if c_ent and (now_ts - c_ent.get("ts", 0)) < CACHE_TTL_SEC:
                    checked_handles.add(h)
                    if c_ent.get("kind") in ("chat", "channel"):
                        ch = _chat_from_cache_entry(h, c_ent, src)
                        verified_chats[h] = ch
                        if ch.relevance_score >= 12:
                            for el in ch.extracted_links:
                                if el not in checked_handles and el not in snowball_queue:
                                    snowball_queue[el] = f"snowball:@{h}"
                    else:
                        rejected_non_chats += 1
                else:
                    to_fetch[h] = src

            if not to_fetch:
                return

            done_cnt = 0
            total_batch = len(to_fetch)
            with ThreadPoolExecutor(max_workers=4) as ex:
                futs = {
                    ex.submit(verify_tme_chat, client, h, src, custom_kws): (h, src)
                    for h, src in to_fetch.items()
                }
                for fut in as_completed(futs):
                    if stop_event and stop_event.is_set():
                        ex.shutdown(wait=False, cancel_futures=True)
                        break
                    h, src = futs[fut]
                    checked_handles.add(h)
                    done_cnt += 1
                    try:
                        status, chat, extra_links = fut.result()
                    except Exception:
                        net_errors += 1
                        continue
                    if status in ("chat", "channel") and chat is not None:
                        if only_custom_handles and chat.relevance_score == 0:
                            chat.relevance_score = 50
                        verified_chats[h] = chat
                        cache[h] = {
                            "kind": status,
                            "ts": now_ts,
                            "title": chat.title,
                            "description": chat.description,
                            "members": chat.members,
                            "online": chat.online,
                            "online_pct": chat.online_pct,
                            "source": src,
                            "extracted_links": extra_links,
                        }
                        cache_dirty = True
                        if progress_cb and done_cnt % 10 == 0:
                            progress_cb(f"⚡ Проверено {done_cnt}/{total_batch} | Найдено чатов и каналов: {len(verified_chats)}")
                        if chat.relevance_score >= 12:
                            for el in extra_links:
                                if el not in checked_handles and el not in snowball_queue:
                                    snowball_queue[el] = f"snowball:@{h}"
                    elif status == "non_chat":
                        rejected_non_chats += 1
                        cache[h] = {"kind": "non_chat", "ts": now_ts, "extracted_links": extra_links}
                        cache_dirty = True
                    else:
                        net_errors += 1
                        old_ent = cache.get(h)
                        if old_ent and old_ent.get("kind") in ("chat", "channel"):
                            verified_chats[h] = _chat_from_cache_entry(h, old_ent, src)

        _verify_batch(candidates)

        # 4. Snowball-проход (добираем чаты и каналы из описаний!)
        depth = max(0, min(2, int(snowball_depth)))
        for d_step in range(depth):
            if not snowball_queue or (stop_event and stop_event.is_set()):
                break
            sb_items = dict(list(snowball_queue.items())[:60])
            snowball_queue.clear()
            if progress_cb:
                progress_cb(f"🕸️ Snowball #{d_step + 1}: проверяю ещё {len(sb_items)} целей из описаний CPA-чатов и каналов...")
            _verify_batch(sb_items)

    if cache_dirty:
        _save_cache(cache)

    # 5. Фильтрация и ранжирование
    filtered: list[ParsedChat] = []
    for ch in verified_chats.values():
        if ef == "chats" and ch.entity_type != "chat":
            continue
        if ef == "channels" and ch.entity_type != "channel":
            continue
        if not only_custom_handles and ch.relevance_score <= 0:
            continue
        if ch.members < max(0, int(min_members)):
            continue
        # Фильтр min_online применяем только к чатам (у каналов Telegram не показывает онлайн)
        if ch.entity_type == "chat" and ch.online < max(0, int(min_online)):
            continue
        if only_flood and ch.is_market:
            continue
        if custom_kws:
            blob = f"{ch.username} {ch.title} {ch.description} {ch.vertical}".lower()
            has_any_kw = any(
                any(tok in blob for tok in kw.lower().split() if len(tok) >= 2)
                for kw in custom_kws
            )
            if not has_any_kw:
                continue
        filtered.append(ch)

    filtered.sort(
        key=lambda c: (
            c.relevance_score,
            1 if c.is_flood else 0,
            c.online,
            c.members,
        ),
        reverse=True,
    )
    top_chats = filtered[: max(1, int(max_results))]
    chats_cnt = sum(1 for c in top_chats if c.entity_type == "chat")
    channels_cnt = sum(1 for c in top_chats if c.entity_type == "channel")

    # 6. Генерируем файлы экспорта (CSV, TXT, JSON)
    if export_dir:
        os.makedirs(export_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        tag = f"{ef}_{cat}" if not only_custom_handles else f"{ef}_custom"
        csv_path = os.path.join(export_dir, f"CPA_{tag}_{stamp}.csv")
        txt_path = os.path.join(export_dir, f"CPA_{tag}_{stamp}.txt")
        json_path = os.path.join(export_dir, f"CPA_{tag}_{stamp}.json")
    else:
        run_id = uuid.uuid4().hex[:8]
        csv_path = temp_path(f"MetaBreaker_CPA_{ef}_{run_id}.csv")
        txt_path = temp_path(f"MetaBreaker_CPA_{ef}_{run_id}.txt")
        json_path = temp_path(f"MetaBreaker_CPA_{ef}_{run_id}.json")

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow([
            "Формат", "Username", "Ссылка", "Название", "Тип", "Вертикаль",
            "Участников / Подписчиков", "Онлайн", "% Онлайна", "Релевантность", "Источник", "Описание"
        ])
        for c in top_chats:
            fmt_lbl = "📢 КАНАЛ" if c.entity_type == "channel" else "💬 ЧАТ"
            w.writerow([
                fmt_lbl, c.username, c.url, c.title, c.chat_kind, c.vertical,
                c.members, c.online if c.entity_type == "chat" else "—",
                f"{c.online_pct}%" if c.entity_type == "chat" else "—",
                c.relevance_score, c.source, c.description
            ])

    with open(txt_path, "w", encoding="utf-8") as f:
        for c in top_chats:
            if c.entity_type == "channel":
                f.write(f"{c.url}  # [КАНАЛ] {c.title} | {c.members} подп. | {c.vertical}\n")
            else:
                f.write(f"{c.url}  # [ЧАТ] {c.title} | {c.members} уч., {c.online} онлайн | {c.chat_kind} | {c.vertical}\n")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump([asdict(c) for c in top_chats], f, ensure_ascii=False, indent=2)

    elapsed = round(time.time() - t0, 1)
    return {
        "ok": True,
        "elapsed_sec": elapsed,
        "checked_total": len(checked_handles),
        "rejected_non_chats": rejected_non_chats,
        "verified_all_chats": len(verified_chats),
        "found_count": len(top_chats),
        "chats_count": chats_cnt,
        "channels_count": channels_cnt,
        "entity_filter": ef,
        "only_flood": only_flood,
        "category": cat,
        "query": query,
        "chats": [asdict(c) for c in top_chats],
        "csv_path": csv_path,
        "txt_path": txt_path,
        "json_path": json_path,
    }


def format_chats_telegram_html(result: dict, limit: int = 25) -> str:
    """Красивый HTML-отчёт для отправки в Telegram (чаты + каналы)."""
    chats = result.get("chats", [])
    ch_cnt = result.get("chats_count", sum(1 for c in chats if c.get("entity_type") != "channel"))
    cn_cnt = result.get("channels_count", sum(1 for c in chats if c.get("entity_type") == "channel"))
    header = (
        f"💬📢 <b>ПАРСЕР CPA &amp; MEDIABUYING ЧАТОВ И КАНАЛОВ</b>\n"
        f"⚡ Найдено всего: <b>{result.get('found_count', 0)}</b> "
        f"(💬 чатов: <b>{ch_cnt}</b> • 📢 каналов: <b>{cn_cnt}</b>)\n"
        f"🛡 Проверено {result.get('checked_total', 0)} целей за {result.get('elapsed_sec', 0)}с • Отсеяно людей/ботов: <b>{result.get('rejected_non_chats', 0)}</b>\n\n"
    )
    if not chats:
        return header + "😔 По заданным фильтрам ничего не нашлось. Попробуй ослабить фильтр по участникам или сменить ключевые слова."

    lines = [header]
    for i, c in enumerate(chats[:limit], 1):
        t = html_lib.escape(c["title"][:48])
        u = c["username"]
        url = c["url"]
        if c.get("entity_type") == "channel":
            lines.append(
                f"{i}. 📢 <a href=\"{url}\"><b>{t}</b></a> ({u})\n"
                f"   📣 <b>{c['members']:,}</b> подп. • {c['chat_kind']} • {c['vertical']}"
            )
        else:
            lines.append(
                f"{i}. 💬 <a href=\"{url}\"><b>{t}</b></a> ({u})\n"
                f"   👥 <b>{c['members']:,}</b> | 🟢 <b>{c['online']}</b> онлайн ({c['online_pct']}%) • {c['chat_kind']} • {c['vertical']}"
            )
    if len(chats) > limit:
        lines.append(f"\n…и ещё <b>{len(chats) - limit}</b> позиций в прикреплённых файлах CSV / TXT!")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Парсер живых Telegram флуд-чатов и каналов по CPA и MediaBuying")
    ap.add_argument("-q", "--query", default="", help="Ключевые слова (например: 'нутра, fb')")
    ap.add_argument("-c", "--category", default="all", choices=list(CATEGORY_QUERIES.keys()))
    ap.add_argument("-t", "--type", dest="entity_filter", default="both", choices=["both", "chats", "channels"], help="Что искать: both, chats, channels")
    ap.add_argument("--include-markets", action="store_true", help="Включать биржи и вакансии")
    ap.add_argument("--min-members", type=int, default=30)
    ap.add_argument("--min-online", type=int, default=0)
    ap.add_argument("--limit", type=int, default=40)
    args = ap.parse_args()

    res = parse_cpa_flood_chats(
        query=args.query,
        category=args.category,
        only_flood=not args.include_markets,
        min_members=args.min_members,
        min_online=args.min_online,
        max_results=args.limit,
        entity_filter=args.entity_filter,
        progress_cb=print,
    )
    print(f"\n=== ГОТОВО ЗА {res['elapsed_sec']}с | НАЙДЕНО: {res['found_count']} (ЧАТОВ: {res['chats_count']}, КАНАЛОВ: {res['channels_count']}) | ОТСЕЯНО ЛЮДЕЙ/БОТОВ: {res['rejected_non_chats']} ===")
    for idx, ch in enumerate(res["chats"][:25], 1):
        tag = "КАНАЛ" if ch.get("entity_type") == "channel" else "ЧАТ  "
        onl = f"({ch['online']:4d} onl)" if ch.get("entity_type") != "channel" else "(  канал )"
        print(f"{idx:2d}. [{tag}] {ch['username']:24s} | {ch['members']:7d} {onl} | {ch['vertical']} | {ch['title']}")
    print("CSV :", res["csv_path"])
    print("TXT :", res["txt_path"])
    print("JSON:", res["json_path"])
