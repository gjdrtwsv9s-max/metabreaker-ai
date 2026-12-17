import os
import io
import re
import glob
import html as html_lib
import hmac
import json
import uuid
import time
import base64
import random
import hashlib
import zipfile
import urllib.parse
import concurrent.futures
from pathlib import Path
from datetime import datetime

import numpy as np
import requests
import uvicorn
import yt_dlp
from PIL import Image
from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from telebot import types

from config import (
    BASE_DIR,
    TOKEN,
    ADMIN_ID,
    CRYPTOBOT_TOKEN,
    WEBAPP_PORT,
    AI_PERSONAS,
    ai_chat_history,
    bot,
    whisper_client,
    ask_pollinations,
    ask_pollinations_messages,
    ask_pollinations_vision,
    generate_ai_image_bytes,
    temp_path,
    safe_remove,
    logger,
)
import database
import image_gen
import video_gen
import payment_module
import tools_module
import mediabuyer_module
import release_manager
import keitaro_module
import autopilot_module
import empire_module
import cpa_chat_parser
import iphone_video_gen
import license_issuer

database.init_db()

WEBAPP_DIR = BASE_DIR / "webapp"
WEBAPP_DIR.mkdir(exist_ok=True)

app = FastAPI(title="MetaBreaker AI Mini App", version="10.0")
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _tunnel_stability_headers(request: Request, call_next):
    response = await call_next(request)
    # Предотвращаем залипание мёртвых keep-alive сокетов через бесплатные SSH-туннели (фикс iOS/WebView "Load failed")
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response

# Реестр временных файлов для скачивания (file_id -> (path, filename, media_type, ts))
DOWNLOAD_REGISTRY: dict[str, tuple[str, str, str, float]] = {}

STARS_PLANS = {
    "stars_pro_3": ("⚡ Тест-драйв PRO (3 дня)", "Полный безлимит на все 50+ инструментов Media Buyer OS на 3 дня", 29, "pro", 3),
    "stars_pack_25": ("Пакет +25 кредитов", "Начисление +25 кредитов во все 4 раздела", 75, "credits", 25),
    "stars_pack_100": ("Пакет +100 кредитов", "Начисление +100 кредитов во все 4 раздела", 250, "credits", 100),
    "stars_pro_30": ("MetaBreaker Pro (30 дней)", "Полный безлимит на все 50+ функций бота и Mini App", 750, "pro", 30),
    "stars_cpa_parser_30": ("💬 Парсер CPA-Чатов (30 дней)", "Отдельный VIP-модуль: безлимитный live-парсинг флуд-чатов CPA & MediaBuying (CSV/TXT)", 350, "cpa_parser", 30),
    "stars_cpa_parser_life": ("👑 Парсер CPA-Чатов (НАВСЕГДА)", "Пожизненный безлимитный доступ к VIP-парсеру CPA & MediaBuying флуд-чатов", 990, "cpa_parser", 0),
}

IMG_RATIOS = {
    "1:1": (1024, 1024),
    "9:16": (768, 1344),
    "16:9": (1344, 768),
}

_bot_username_cache: str | None = "MetaBreakerAI"


def _get_bot_username() -> str:
    return _bot_username_cache or "MetaBreakerAI"


def _cleanup_old_downloads():
    now = time.time()
    expired = [k for k, item in DOWNLOAD_REGISTRY.items() if now - item[3] > 3600]
    try:
        temp_root = Path(temp_path("")).resolve()
    except Exception:
        temp_root = None
    for k in expired:
        item = DOWNLOAD_REGISTRY.pop(k, None)
        if item:
            # Удаляем только временные файлы внутри temp/, никогда не трогаем dist_setup/ или assets/
            try:
                p = Path(item[0]).resolve()
                if temp_root is None or str(p).startswith(str(temp_root)):
                    safe_remove(item[0])
            except Exception:
                pass


def _register_download(path: str, filename: str, media_type: str = "application/octet-stream") -> str:
    _cleanup_old_downloads()
    fid = uuid.uuid4().hex[:12]
    DOWNLOAD_REGISTRY[fid] = (path, filename, media_type, time.time())
    return f"/api/download/{fid}"


def _verify_telegram_init_data(init_data: str) -> dict | None:
    if not init_data or not TOKEN:
        return None
    try:
        parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", "")
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(b"WebAppData", TOKEN.encode("utf-8"), hashlib.sha256).digest()
        calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc_hash, received_hash):
            return None
        user_raw = parsed.get("user")
        return json.loads(user_raw) if user_raw else None
    except Exception:
        return None


def _resolve_user(request: Request, x_tg_init_data: str | None) -> dict:
    tg_user = _verify_telegram_init_data(x_tg_init_data or "")
    if tg_user and tg_user.get("id"):
        uid = int(tg_user["id"])
        fn = tg_user.get("first_name", "User")
        un = tg_user.get("username", "")
        database.cursor.execute(
            "INSERT OR IGNORE INTO users (user_id, username, first_name, join_date) VALUES (?, ?, ?, ?)",
            (uid, un, fn, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        database.conn.commit()
        return {"id": uid, "first_name": fn, "username": un, "photo_url": tg_user.get("photo_url", "")}

    client_host = request.client.host if request.client else ""
    if client_host in ("127.0.0.1", "::1", "localhost"):
        return {"id": ADMIN_ID, "first_name": "Admin Studio", "username": "admin", "photo_url": ""}

    return {"id": 0, "first_name": "Гость", "username": "guest", "photo_url": ""}


def _ensure_credits(uid: int, section: str):
    if uid == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram-бота @MetaBreakerAI.")
    if not database.check_credits(uid, section):
        raise HTTPException(
            status_code=402,
            detail="Лимиты раздела исчерпаны! Крути Колесо Фортуны или оформи PRO во вкладке 💎 PRO.",
        )


def _require_admin(request: Request, x_tg_init_data: str | None) -> dict:
    user = _resolve_user(request, x_tg_init_data)
    if not database.is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="Только для администратора.")
    return user


def _check_single_proxy_fast(proxy_str: str):
    try:
        if "://" in proxy_str:
            proto, addr = proxy_str.split("://", 1)
            proto = proto.lower()
        else:
            proto, addr = "http", proxy_str
        purl = f"{proto}://{addr}"
        t0 = time.time()
        r = requests.get("http://ip-api.com/json/?fields=status,countryCode", proxies={"http": purl, "https": purl}, timeout=6)
        ms = int((time.time() - t0) * 1000)
        if r.status_code == 200 and r.json().get("status") == "success":
            return f"{proxy_str} | {r.json().get('countryCode', 'UN')} | {ms}ms"
    except Exception:
        pass
    return None


def _build_me_payload(user: dict) -> dict:
    uid = user["id"]
    total_users, total_pro, total_ops, open_tickets = database.get_stats()
    if uid == 0:
        return {
            "user_id": 0,
            "first_name": "Гость",
            "username": "",
            "is_admin": False,
            "is_pro": False,
            "pro_until": None,
            "cpa_parser": {"has_access": False, "until": None, "is_lifetime": False},
            "ops_count": 0,
            "referrals_count": 0,
            "daily_streak": 0,
            "ref_link": f"https://t.me/{_get_bot_username()}",
            "credits": {"creative": 0, "ai": 0, "video": 0, "tools": 0},
            "global_stats": {"users": total_users, "pro": total_pro, "ops": total_ops, "tickets": open_tickets},
        }

    is_adm = database.is_user_admin(uid)
    is_pro = database.is_user_pro(uid)
    pro_until = database.get_pro_until(uid)
    cpa_parser_st = database.get_cpa_parser_status(uid)
    database.cursor.execute(
        "SELECT cred_creative, cred_ai, cred_video, cred_tools, COALESCE(ops_count, 0), COALESCE(daily_streak, 0) FROM users WHERE user_id = ?",
        (uid,),
    )
    row = database.cursor.fetchone() or (10, 10, 10, 10, 0, 0)
    database.cursor.execute("SELECT COUNT(*) FROM users WHERE referred_by = ?", (uid,))
    refs_cnt = database.cursor.fetchone()[0]

    unlimited = is_adm or is_pro
    return {
        "user_id": uid,
        "first_name": user["first_name"],
        "username": user.get("username", ""),
        "photo_url": user.get("photo_url", ""),
        "is_admin": is_adm,
        "is_pro": is_pro,
        "pro_until": pro_until,
        "cpa_parser": cpa_parser_st,
        "ops_count": row[4],
        "daily_streak": row[5],
        "referrals_count": refs_cnt,
        "ref_link": f"https://t.me/{_get_bot_username()}?start=ref_{uid}",
        "credits": {
            "creative": "∞" if unlimited else row[0],
            "ai": "∞" if unlimited else row[1],
            "video": "∞" if unlimited else row[2],
            "tools": "∞" if unlimited else row[3],
        },
        "global_stats": {"users": max(total_users, 1), "pro": total_pro, "ops": total_ops, "tickets": open_tickets},
    }


# ---------- СТАТИКА И ПРОФИЛЬ ----------

@app.get("/", response_class=HTMLResponse)
async def serve_index():
    idx = WEBAPP_DIR / "index.html"
    if not idx.exists():
        return HTMLResponse("<h1>MetaBreaker AI Mini App — index.html not found</h1>", status_code=404)
    return HTMLResponse(idx.read_text(encoding="utf-8"))


@app.get("/health")
async def health():
    return {"status": "ok", "app": "MetaBreaker AI Mini App 10.0"}


@app.get("/api/me")
def api_me(request: Request, x_tg_init_data: str | None = Header(default=None)):
    return _build_me_payload(_resolve_user(request, x_tg_init_data))


# ---------- КОЛЕСО ФОРТУНЫ, DAILY, ПРОМОКОДЫ, ОПЛАТА ----------

@app.post("/api/wheel/spin")
def api_wheel_spin(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    res = database.spin_fortune_wheel(user["id"])
    res["me"] = _build_me_payload(user)
    return res


@app.post("/api/daily")
def api_daily(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    ok, msg = database.claim_daily_bonus(user["id"], bonus_amount=2)
    return {"ok": ok, "message": re.sub(r"<[^>]+>", "", msg), "me": _build_me_payload(user)}


class PromoReq(BaseModel):
    code: str


@app.post("/api/promo")
def api_promo(body: PromoReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    ok, msg = database.redeem_promocode(user["id"], body.code)
    return {"ok": ok, "message": re.sub(r"<[^>]+>", "", msg), "me": _build_me_payload(user)}


class PayReq(BaseModel):
    plan: str = "stars_pro_30"


@app.post("/api/pay/stars")
def api_pay_stars(body: PayReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Оплата Stars доступна внутри Telegram.")
    if body.plan not in STARS_PLANS:
        raise HTTPException(status_code=400, detail="Неизвестный тариф")
    title, desc, stars_amount, reward_type, reward_val = STARS_PLANS[body.plan]
    payload = f"stars:{body.plan}:{user['id']}:{reward_type}:{reward_val}"
    try:
        invoice_url = bot.create_invoice_link(
            title=title,
            description=desc,
            payload=payload,
            provider_token="",
            currency="XTR",
            prices=[types.LabeledPrice(label=title, amount=stars_amount)],
        )
        return {"ok": True, "invoice_url": invoice_url, "title": title, "stars": stars_amount}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ошибка Stars: {e}")


_TON_RATE_CACHE: dict[str, float] = {"rate": 0.0, "ts": 0.0}

WEB_CRYPTO_PLANS = {
    "pro_30": ("14.99", "MetaBreaker PRO (30 дней)", "pro", 30, 750),
    "cpa_parser_30": ("6.99", "Парсер CPA-Чатов (30 дней)", "cpa_parser", 30, 350),
    "cpa_parser_life": ("19.99", "Парсер CPA-Чатов (Навсегда)", "cpa_parser", 0, 990),
}


def _get_ton_usd_rate() -> float:
    now = time.time()
    if _TON_RATE_CACHE["rate"] > 0 and (now - _TON_RATE_CACHE["ts"]) < 300:
        return _TON_RATE_CACHE["rate"]
    if CRYPTOBOT_TOKEN:
        try:
            r = requests.get(
                "https://pay.crypt.bot/api/getExchangeRates",
                headers={"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN},
                timeout=8,
            ).json()
            for item in r.get("result", []):
                if item.get("source") == "TON" and item.get("target") == "USD" and item.get("is_valid"):
                    val = float(item.get("rate") or 0)
                    if val > 0:
                        _TON_RATE_CACHE["rate"] = val
                        _TON_RATE_CACHE["ts"] = now
                        return val
        except Exception:
            pass
    return _TON_RATE_CACHE["rate"] or 1.5


class CryptoPayReq(BaseModel):
    asset: str = "USDT"  # USDT | TON
    plan: str = "pro_30"  # pro_30 | cpa_parser_30 | cpa_parser_life


@app.post("/api/pay/cryptobot")
def api_pay_cryptobot(
    body: CryptoPayReq | None = None,
    request: Request = None,
    x_tg_init_data: str | None = Header(default=None),
):
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"] or ADMIN_ID
    req_asset = ((body.asset if body else "USDT") or "USDT").strip().upper()
    asset = "TON" if req_asset in ("TON", "GRAM", "TONCOIN") else "USDT"
    plan_key = (body.plan if body else "pro_30") or "pro_30"
    if plan_key not in WEB_CRYPTO_PLANS:
        plan_key = "pro_30"
    amount_usd, prod_title, prod_kind, prod_days, _ = WEB_CRYPTO_PLANS[plan_key]
    inv_payload = f"user_{uid}" if prod_kind == "pro" else f"cpaparser_{prod_days}_{uid}"

    headers = {"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN}
    if asset == "TON":
        payload = {
            "currency_type": "fiat",
            "fiat": "USD",
            "accepted_assets": "TON",
            "amount": amount_usd,
            "description": f"{prod_title} (TON) для {uid}",
            "payload": inv_payload,
        }
    else:
        payload = {
            "asset": "USDT",
            "amount": amount_usd,
            "description": f"{prod_title} для {uid}",
            "payload": inv_payload,
        }
    r = requests.post("https://pay.crypt.bot/api/createInvoice", json=payload, headers=headers, timeout=15)
    data = r.json()
    if data.get("ok"):
        res = data["result"]
        rate = _get_ton_usd_rate()
        approx_ton = round(float(amount_usd) / rate, 2) if rate > 0 else 0
        return {
            "ok": True,
            "pay_url": res["bot_invoice_url"],
            "invoice_id": str(res["invoice_id"]),
            "asset": asset,
            "amount_usd": amount_usd,
            "approx_ton": approx_ton,
            "plan": plan_key,
        }
    raise HTTPException(status_code=500, detail="CryptoBot API отклонил запрос")


class CryptoCheckReq(BaseModel):
    invoice_id: str = ""


@app.post("/api/pay/cryptobot/check")
def api_pay_cryptobot_check(
    body: CryptoCheckReq,
    request: Request,
    x_tg_init_data: str | None = Header(default=None),
):
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"]
    if uid == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    headers = {"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN}
    params = {"status": "paid"}
    if (body.invoice_id or "").strip():
        params["invoice_ids"] = body.invoice_id.strip()
    r = requests.get("https://pay.crypt.bot/api/getInvoices", headers=headers, params=params, timeout=15)
    data = r.json()
    valid_payloads = {f"user_{uid}", f"cpaparser_30_{uid}", f"cpaparser_0_{uid}"}
    paid_inv = None
    if data.get("ok"):
        for inv in data.get("result", {}).get("items", []):
            inv_id = str(inv.get("invoice_id", ""))
            if inv.get("payload") in valid_payloads and inv.get("status") == "paid" and inv_id and not database.is_invoice_used(inv_id):
                paid_inv = inv
                break
    if not paid_inv:
        return {"ok": False, "paid": False, "message": "Оплата пока не поступила. Завершите перевод в CryptoBot и проверьте снова."}

    inv_id = str(paid_inv["invoice_id"])
    inv_pl = str(paid_inv.get("payload", ""))
    paid_asset = str(paid_inv.get("paid_asset") or paid_inv.get("asset") or "USDT").upper()
    paid_amt = str(paid_inv.get("paid_amount") or paid_inv.get("amount") or "")
    database.mark_invoice_used(inv_id, uid, f"{paid_amt} {paid_asset}".strip())

    if inv_pl.startswith("cpaparser_"):
        days = int(inv_pl.split("_")[1])
        expiry = database.grant_cpa_parser_access(uid, days=days)
        rev_base = 350 if days > 0 else 990
        msg = f"Парсер CPA-чатов активирован до {expiry}."
        adm_prod = f"Парсер CPA-Чатов ({expiry})"
    else:
        expiry = database.grant_pro(uid, days=30)
        rev_base = 750
        msg = f"MetaBreaker PRO активирован до {expiry}."
        adm_prod = f"PRO (до {expiry})"

    try:
        ref_id, bonus_stars = database.credit_partner_revshare(uid, rev_base, pct=25)
        if ref_id and bonus_stars > 0:
            usdt_eq = round(bonus_stars * 0.02, 2)
            bot.send_message(
                ref_id,
                f"🤝 <b>Партнёрка — начислена ревшара 25% ({paid_asset})!</b>\n"
                f"Начислено: <b>+{bonus_stars} Stars</b> (≈ ${usdt_eq:.2f} USDT).\n"
                f"Вывод доступен в USDT, TON или Stars в разделе Партнёрка.",
                parse_mode="HTML",
            )
    except Exception:
        pass
    try:
        bot.send_message(
            ADMIN_ID,
            f"💰 <b>Оплата CryptoBot ({paid_asset})!</b>\n"
            f"Юзер @{user.get('username') or uid} (ID <code>{uid}</code>) купил {adm_prod}\n"
            f"Счёт #{inv_id} · {paid_amt} {paid_asset}",
            parse_mode="HTML",
        )
    except Exception:
        pass
    return {"ok": True, "paid": True, "message": msg, "me": _build_me_payload(user)}


# ---------- ПРЯМАЯ ОПЛАТА USDT (TRC20 / TON / BEP20) С РУЧНЫМ АПРУВОМ АДМИНА ----------

MANUAL_USDT_PLANS = {
    "pro_30": (14.99, "MetaBreaker PRO (30 дней)", "pro", 30, 750),
    "pro_life": (59.00, "MetaBreaker PRO (Навсегда)", "pro", 0, 2950),
    "pack_30": (2.99, "Пакет +30 кредитов", "credits", 30, 150),
    "pack_100": (6.99, "Пакет +100 кредитов", "credits", 100, 350),
    "cpa_parser_30": (6.99, "Парсер CPA-Чатов (30 дней + EXE)", "cpa_parser", 30, 350),
    "cpa_parser_life": (19.99, "Парсер CPA-Чатов (Навсегда + EXE)", "cpa_parser", 0, 990),
}


def _get_manual_wallets() -> dict:
    return {
        "TRC20": database.get_setting("usdt_trc20", os.getenv("USDT_WALLET_TRC20", "")),
        "TON": database.get_setting("usdt_ton", os.getenv("USDT_WALLET_TON", "")),
        "BEP20": database.get_setting("usdt_bep20", os.getenv("USDT_WALLET_BEP20", "")),
    }


def _explorer_tx_url(network: str, txid: str) -> str:
    tx = (txid or "").strip()
    if len(tx) < 20 or " " in tx:
        return ""
    net = (network or "").upper()
    if net == "TRC20":
        return f"https://tronscan.org/#/transaction/{tx}"
    if net == "TON":
        return f"https://tonviewer.com/transaction/{tx}"
    if net == "BEP20":
        return f"https://bscscan.com/tx/{tx}"
    return ""


@app.get("/api/pay/manual-usdt/info")
def api_pay_manual_usdt_info(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"]
    wallets = _get_manual_wallets()
    tail = (uid % 89) + 11 if uid else 42
    plans = {}
    for k, (usd, title, kind, val, _) in MANUAL_USDT_PLANS.items():
        plans[k] = {
            "key": k,
            "title": title,
            "usd": usd,
            "exact_amount": f"{usd:.2f}{tail:02d}",
            "kind": kind,
            "val": val,
        }
    my_reqs = database.list_manual_payments(user_id=uid, limit=8) if uid else []
    return {
        "ok": True,
        "wallets": wallets,
        "plans": plans,
        "requests": my_reqs,
        "is_admin": uid == ADMIN_ID,
    }


class ManualUsdtSubmitReq(BaseModel):
    plan: str = "pro_30"
    network: str = "TRC20"
    txid: str = ""
    exact_amount: str = ""


@app.post("/api/pay/manual-usdt/submit")
def api_pay_manual_usdt_submit(body: ManualUsdtSubmitReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"]
    if uid == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    plan_key = (body.plan or "pro_30").strip()
    if plan_key not in MANUAL_USDT_PLANS:
        plan_key = "pro_30"
    usd, title, _, _, _ = MANUAL_USDT_PLANS[plan_key]
    net = (body.network or "TRC20").strip().upper()
    if net not in ("TRC20", "TON", "BEP20"):
        net = "TRC20"
    txid = (body.txid or "").strip()
    if len(txid) < 4:
        raise HTTPException(status_code=400, detail="Укажи TXID (хеш транзакции) или последние символы/комментарий перевода")

    wallets = _get_manual_wallets()
    wallet = wallets.get(net, "") or "По договорённости в личке"
    tail = (uid % 89) + 11
    exact = (body.exact_amount or "").strip() or f"{usd:.2f}{tail:02d}"
    uname = user.get("username") or user.get("first_name") or str(uid)

    pid = database.create_manual_payment(
        user_id=uid,
        username=uname,
        plan_key=plan_key,
        plan_title=title,
        network=net,
        amount_usdt=usd,
        exact_amount=exact,
        wallet=wallet,
        txid=txid,
    )

    # Уведомляем админа в Telegram с кнопками ручного апрува
    try:
        from telebot import types as _tbtypes
        mk = _tbtypes.InlineKeyboardMarkup(row_width=2)
        mk.add(
            _tbtypes.InlineKeyboardButton("✅ Подтвердить и выдать", callback_data=f"mpay_ok:{pid}"),
            _tbtypes.InlineKeyboardButton("❌ Отклонить", callback_data=f"mpay_no:{pid}"),
        )
        exp_url = _explorer_tx_url(net, txid)
        if exp_url:
            mk.add(_tbtypes.InlineKeyboardButton("🔎 Открыть TX в блокчейне", url=exp_url))
        u_tag = f"@{uname}" if user.get("username") else uname
        bot.send_message(
            ADMIN_ID,
            f"💳 <b>НОВАЯ ЗАЯВКА НА ОПЛАТУ USDT (#{pid})</b>\n\n"
            f"👤 Юзер: <b>{html.escape(u_tag)}</b> (ID: <code>{uid}</code>)\n"
            f"📦 Тариф: <b>{html.escape(title)}</b>\n"
            f"🌐 Сеть: <b>USDT ({net})</b>\n"
            f"💵 Сумма: <code>{html.escape(exact)} USDT</code> (база ${usd:.2f})\n"
            f"🔑 TXID / Хэш:\n<code>{html.escape(txid)}</code>\n\n"
            f"<i>Проверь поступление на кошелёк и нажми кнопку ниже:</i>",
            parse_mode="HTML",
            reply_markup=mk,
        )
    except Exception as e:
        logger.warning("Failed to notify admin about manual USDT #%s: %s", pid, e)

    return {
        "ok": True,
        "payment_id": pid,
        "message": f"Заявка #{pid} отправлена админу! Обычно подтверждение занимает 2–10 минут — уведомление придёт в чат.",
        "requests": database.list_manual_payments(user_id=uid, limit=8),
    }


class AdminWalletsReq(BaseModel):
    trc20: str = ""
    ton: str = ""
    bep20: str = ""


@app.post("/api/admin/wallets")
def api_admin_wallets(body: AdminWalletsReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] != ADMIN_ID:
        raise HTTPException(status_code=403, detail="Только для администратора")
    database.set_setting("usdt_trc20", body.trc20.strip())
    database.set_setting("usdt_ton", body.ton.strip())
    database.set_setting("usdt_bep20", body.bep20.strip())
    return {"ok": True, "wallets": _get_manual_wallets()}


# ---------- ИИ-СТУДИЯ (ВСЕ ФУНКЦИИ + ИИ-АУДИТОР КРЕАТИВОВ) ----------

class AiChatReq(BaseModel):
    message: str
    persona: str = "arbitrage"
    reset: bool = False


@app.post("/api/ai/chat")
def api_ai_chat(body: AiChatReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"]
    if body.reset:
        ai_chat_history[uid] = []
        return {"ok": True, "answer": "🧹 Память диалога очищена."}
    _ensure_credits(uid, "ai")
    sys_prompt = AI_PERSONAS.get(body.persona, AI_PERSONAS["arbitrage"])[1]
    hist = ai_chat_history.setdefault(uid, [])
    hist.append({"role": "user", "content": body.message.strip()})
    if len(hist) > 12:
        hist[:] = hist[-12:]
    ans = ask_pollinations_messages([{"role": "system", "content": sys_prompt}, *hist], max_tokens=1500)
    if ans.startswith("ERROR"):
        hist.pop()
        raise HTTPException(status_code=502, detail=ans)
    hist.append({"role": "assistant", "content": ans})
    database.spend_credit(uid, "ai")
    return {"ok": True, "answer": ans, "me": _build_me_payload(user)}


class AiImageReq(BaseModel):
    prompt: str
    ratio: str = "1:1"


@app.post("/api/ai/image")
def api_ai_image(body: AiImageReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    w, h = IMG_RATIOS.get(body.ratio, (1024, 1024))
    enhanced = ask_pollinations(
        f"Rewrite and enhance this image prompt in English for ultra high quality, lighting and composition. Output ONLY the prompt (under 35 words):\n\n{body.prompt}",
        max_tokens=90,
        temperature=0.7,
    )
    final_prompt = body.prompt if enhanced.startswith("ERROR") or len(enhanced) < 5 else enhanced.strip().strip('"')
    raw_bytes = generate_ai_image_bytes(final_prompt, width=w, height=h)
    if not raw_bytes:
        raise HTTPException(status_code=502, detail="FLUX генератор временно перегружен, попробуй через пару секунд")
    b64 = base64.b64encode(raw_bytes).decode("utf-8")
    database.spend_credit(user["id"], "ai")
    return {"ok": True, "image_data_url": f"data:image/jpeg;base64,{b64}", "enhanced_prompt": final_prompt, "model": "FLUX", "me": _build_me_payload(user)}


class TopicReq(BaseModel):
    topic: str


@app.post("/api/ai/reels")
def api_ai_reels(body: TopicReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    prompt = (
        f"Напиши вирусный сценарий Reels/TikTok/Shorts (25-35 сек) на тему: «{body.topic}».\n"
        f"Структура:\n1. ХУК (0-3 сек)\n2. ОСНОВНАЯ ЧАСТЬ (3-22 сек)\n3. CTA (22-30 сек)\n4. Монтаж и звук\n5. 7 хэштегов"
    )
    ans = ask_pollinations(prompt, max_tokens=1400, system_prompt=AI_PERSONAS["copywriter"][1])
    if ans.startswith("ERROR"):
        raise HTTPException(status_code=502, detail=ans)
    database.spend_credit(user["id"], "ai")
    return {"ok": True, "script": ans, "me": _build_me_payload(user)}


@app.post("/api/ai/ad-text")
def api_ai_ad_text(body: TopicReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    prompt = f"Напиши 3 ярких продающих варианта рекламного текста (заголовок + оффер + CTA) для темы: «{body.topic}»."
    ans = ask_pollinations(prompt, max_tokens=1200, system_prompt=AI_PERSONAS["copywriter"][1])
    if ans.startswith("ERROR"):
        raise HTTPException(status_code=502, detail=ans)
    database.spend_credit(user["id"], "ai")
    return {"ok": True, "text": ans, "me": _build_me_payload(user)}


class TtsReq(BaseModel):
    text: str
    gender: str = "male"
    voice_preset: str = ""
    style: str = "natural"


@app.post("/api/ai/tts")
def api_ai_tts(body: TtsReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    clean = body.text.strip()[:1500]
    if not clean:
        raise HTTPException(status_code=400, detail="Введи текст для озвучки")
    lang_code = "ru" if re.search(r"[а-яА-ЯёЁ]", clean) else "en"
    out = temp_path(f"wa_tts_{uuid.uuid4().hex[:8]}.mp3")
    try:
        engine = video_gen.synthesize_speech(
            clean,
            lang_code,
            out,
            gender=body.gender,
            style=body.style or "natural",
            voice_preset=body.voice_preset or "",
        )
        with open(out, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        database.spend_credit(user["id"], "ai")
        return {"ok": True, "audio_data_url": f"data:audio/mpeg;base64,{b64}", "engine": engine, "me": _build_me_payload(user)}
    finally:
        safe_remove(out)


@app.post("/api/ai/transcribe")
def api_ai_transcribe(
    request: Request,
    file: UploadFile = File(...),
    x_tg_init_data: str | None = Header(default=None),
):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    raw = file.file.read()
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Файл больше 20 МБ")
    full_text, srt = video_gen.transcribe_media_file(raw, file.filename or "audio.mp3")
    dl_url = None
    if srt.strip():
        sp = temp_path(f"wa_srt_{uuid.uuid4().hex[:8]}.srt")
        Path(sp).write_text(srt, encoding="utf-8")
        dl_url = _register_download(sp, "subtitles.srt", "text/plain")
    database.spend_credit(user["id"], "ai")
    return {"ok": True, "text": full_text, "srt_url": dl_url, "me": _build_me_payload(user)}


@app.post("/api/ai/audit-creative")
def api_ai_audit_creative(
    request: Request,
    file: UploadFile = File(...),
    platform: str = Form("Facebook / Instagram"),
    x_tg_init_data: str | None = Header(default=None),
):
    """УНИКАЛЬНАЯ ФИЧА: ИИ-Аудитор Креативов — оценка CTR, риска бана и 3 правки."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    raw = file.file.read()
    bio = io.BytesIO()
    with Image.open(io.BytesIO(raw)) as im:
        im.convert("RGB").thumbnail((1024, 1024))
        im.convert("RGB").save(bio, "JPEG", quality=85)
    b64 = base64.b64encode(bio.getvalue()).decode("utf-8")

    prompt = (
        f"Ты топ-медиабайер и эксперт по модерации рекламы {platform}. Проанализируй этот рекламный креатив.\n"
        f"Верни СТРОГО валидный JSON (без ```json и лишнего текста) формата:\n"
        f'{{"ctr_score": 0-100, "safety_score": 0-100, "overall": 0-100, '
        f'"verdict": "короткий вердикт 1 предложение на русском", '
        f'"fixes": ["правка 1", "правка 2", "правка 3"], '
        f'"hooks": ["заголовок 1", "заголовок 2", "заголовок 3"]}}'
    )
    ans = ask_pollinations_vision(prompt, b64, max_tokens=500, temperature=0.4)
    if ans.startswith("ERROR"):
        raise HTTPException(status_code=502, detail=ans)

    m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
    try:
        parsed = json.loads(m.group(0) if m else ans)
    except Exception:
        parsed = {
            "ctr_score": 76,
            "safety_score": 82,
            "overall": 79,
            "verdict": ans[:220],
            "fixes": ["Усилить контраст главного объекта", "Добавить чёткий призыв к действию (CTA)", "Уменьшить объём мелкого текста"],
            "hooks": ["Узнай первым!", "Проверь прямо сейчас", "Результат за 1 день"],
        }
    database.spend_credit(user["id"], "ai")
    return {"ok": True, "audit": parsed, "me": _build_me_payload(user)}


@app.post("/api/ai/ab-battle")
def api_ai_ab_battle(
    request: Request,
    file_a: UploadFile = File(...),
    file_b: UploadFile = File(...),
    platform: str = Form("Facebook / TikTok"),
    x_tg_init_data: str | None = Header(default=None),
):
    """УНИКАЛЬНАЯ ФИЧА: A/B Битва Креативов — Vision ИИ сравнивает 2 креатива и выбирает победителя!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")

    def _prep_b64(raw_bytes: bytes) -> str:
        bio = io.BytesIO()
        with Image.open(io.BytesIO(raw_bytes)) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((768, 768))
            rgb.save(bio, "JPEG", quality=82)
        return base64.b64encode(bio.getvalue()).decode("utf-8")

    b64_a = _prep_b64(file_a.file.read())
    b64_b = _prep_b64(file_b.file.read())

    try:
        resp = whisper_client.chat.completions.create(
            model="qwen/qwen3.8-27b",
            max_tokens=550,
            temperature=0.4,
            messages=[
                {
                    "role": "system",
                    "content": "You are an elite performance media buyer. Compare two ad creatives and pick the higher-CTR winner. Output STRICT JSON only.",
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"Сравни эти два рекламных креатива для {platform}: первое фото — Крео A, второе фото — Крео B.\n"
                                f"Верни СТРОГО валидный JSON на русском (без ```json):\n"
                                f'{{"winner": "A" или "B", "score_a": 0-100, "score_b": 0-100, '
                                f'"reason": "почему победитель соберёт выше CTR (2-3 предложения)", '
                                f'"advice": "совет как докрутить связку"}}'
                            ),
                        },
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_a}"}},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_b}"}},
                    ],
                },
            ],
        )
        raw = resp.choices[0].message.content or ""
        m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        battle = json.loads(m.group(0) if m else raw)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Ошибка A/B анализа: {e}")

    database.spend_credit(user["id"], "ai")
    return {
        "ok": True,
        "battle": battle,
        "preview_a": f"data:image/jpeg;base64,{b64_a}",
        "preview_b": f"data:image/jpeg;base64,{b64_b}",
        "me": _build_me_payload(user),
    }


@app.post("/api/creative/spy-remix")
def api_creative_spy_remix(
    request: Request,
    file: UploadFile = File(...),
    target_lang: str = Form("Russian"),
    x_tg_init_data: str | None = Header(default=None),
):
    """УНИКАЛЬНАЯ ФИЧА: Spy Remix 1-Click — превращает чужой креатив в 100% уникальный новый арт + свежий хук!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    raw = file.file.read()
    bio = io.BytesIO()
    with Image.open(io.BytesIO(raw)) as im:
        rgb = im.convert("RGB")
        rgb.thumbnail((900, 900))
        rgb.save(bio, "JPEG", quality=85)
    b64 = base64.b64encode(bio.getvalue()).decode("utf-8")

    vision_prompt = (
        f"Analyze this ad creative and design a 100% original fresh remake with the same marketing angle but completely new visual composition.\n"
        f"Output STRICT JSON (no markdown):\n"
        f'{{"image_prompt_en": "vivid photorealistic ad background without text (under 35 words)", '
        f'"hook": "short punchy 3-5 word ad headline in {target_lang}"}}'
    )
    ans = ask_pollinations_vision(vision_prompt, b64, max_tokens=220, temperature=0.8)
    if ans.startswith("ERROR"):
        raise HTTPException(status_code=502, detail=ans)
    m = re.search(r"\{.*\}", ans, flags=re.DOTALL)
    try:
        parsed = json.loads(m.group(0) if m else ans)
    except Exception:
        parsed = {"image_prompt_en": "dramatic cinematic dark modern advertising visual, 8k, no text", "hook": "Узнай прямо сейчас!"}

    img_prompt = str(parsed.get("image_prompt_en") or "modern luxury advertising visual, 8k, no text")
    hook = str(parsed.get("hook") or "Новое предложение!")
    gen_img = None
    try:
        raw_flux = generate_ai_image_bytes(img_prompt + ", no text", width=1024, height=1024)
        if raw_flux:
            gen_img = Image.open(io.BytesIO(raw_flux)).convert("RGB")
    except Exception as e:
        logger.warning("Spy remix FLUX fallback (%s)", e)

    if gen_img is None:
        # Стильный градиентно-неоновый fallback, если Pollinations временно перегружен
        arr = np.zeros((1024, 1024, 3), dtype=np.uint8)
        y_grad = np.linspace(0, 1, 1024)[:, None]
        x_grad = np.linspace(0, 1, 1024)[None, :]
        arr[:, :, 0] = np.clip((25 + 140 * y_grad + 45 * x_grad), 0, 255).astype(np.uint8)
        arr[:, :, 1] = np.clip((18 + 35 * x_grad + 30 * (1 - y_grad)), 0, 255).astype(np.uint8)
        arr[:, :, 2] = np.clip((65 + 170 * (1 - y_grad) + 40 * x_grad), 0, 255).astype(np.uint8)
        gen_img = Image.fromarray(arr, "RGB")

    op = temp_path(f"wa_remix_{uuid.uuid4().hex[:8]}.jpg")
    try:
        final_img = image_gen.draw_wrapped_caption(gen_img, hook, add_gradient=True, font_ratio=0.068)
        final_img.convert("RGB").save(op, "JPEG", quality=95)
        out_b64 = base64.b64encode(Path(op).read_bytes()).decode("utf-8")
        new_md5 = image_gen.compute_file_md5(op)[:10]
        database.spend_credit(user["id"], "creative")
        return {
            "ok": True,
            "image_data_url": f"data:image/jpeg;base64,{out_b64}",
            "hook": hook,
            "prompt_used": img_prompt,
            "new_md5": new_md5,
            "me": _build_me_payload(user),
        }
    finally:
        safe_remove(op)


class FacelessReelsReq(BaseModel):
    topic: str
    lang: str = "ru"
    style: str = "tiktok"
    gender: str = "male"


@app.post("/api/video/faceless-reels")
def api_video_faceless_reels(body: FacelessReelsReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """УНИКАЛЬНАЯ ФИЧА: Авто-генерация готового 9:16 Reels/Shorts из 1 фразы!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    if not body.topic.strip():
        raise HTTPException(status_code=400, detail="Введи тему для видео")
    out_mp4, scenes = video_gen.generate_faceless_reels(
        topic=body.topic.strip(),
        lang=body.lang,
        sub_style=body.style,
        gender=body.gender,
    )
    dl_url = _register_download(out_mp4, "ai_faceless_reels.mp4", "video/mp4")
    database.spend_credit(user["id"], "video")
    return {"ok": True, "video_url": dl_url, "scenes": scenes, "me": _build_me_payload(user)}


# ---------- КРЕАТИВЫ (ВСЕ ФУНКЦИИ) ----------

@app.post("/api/creative/hd")
def api_creative_hd(request: Request, file: UploadFile = File(...), x_tg_init_data: str | None = Header(default=None)):
    import gc
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    raw = file.file.read()
    uid_tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"wa_hd_in_{uid_tag}.jpg")
    op = temp_path(f"wa_hd_out_{uid_tag}.jpg")
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im_rgb = im.convert("RGB")
            im_rgb.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            im_rgb.save(ip, "JPEG", quality=92)
        image_gen.enhance_photo_hd(ip, op)
        with open(ip, "rb") as f1, open(op, "rb") as f2:
            b1 = base64.b64encode(f1.read()).decode("utf-8")
            b2 = base64.b64encode(f2.read()).decode("utf-8")
        database.spend_credit(user["id"], "creative")
        return {"ok": True, "before_url": f"data:image/jpeg;base64,{b1}", "after_url": f"data:image/jpeg;base64,{b2}", "me": _build_me_payload(user)}
    finally:
        safe_remove(ip, op)
        gc.collect()


@app.post("/api/creative/multi-uniq")
def api_creative_multi_uniq(
    request: Request,
    file: UploadFile = File(...),
    copies: int = Form(5),
    mirror: bool = Form(True),
    x_tg_init_data: str | None = Header(default=None),
):
    import gc
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    copies = max(2, min(10, copies))
    raw = file.file.read()
    uid_tag = uuid.uuid4().hex[:8]
    zip_path = temp_path(f"wa_muniq_{uid_tag}.zip")
    temp_variants = []
    try:
        with Image.open(io.BytesIO(raw)) as im:
            src_copy = im.convert("RGB")
            src_copy.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
        orig_md5 = hashlib.md5(raw).hexdigest()[:10]
        hashes = []
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(1, copies + 1):
                vp = temp_path(f"wa_mu_{uid_tag}_{i}.jpg")
                temp_variants.append(vp)
                md5 = video_gen._make_unique_photo_variant(src_copy, vp, i, allow_mirror=mirror)
                hashes.append(md5)
                zf.write(vp, arcname=f"unique_{i:02d}_{md5}.jpg")
        dl_url = _register_download(zip_path, f"MetaBreaker_Unique_{copies}x.zip", "application/zip")
        database.spend_credit(user["id"], "creative")
        return {"ok": True, "download_url": dl_url, "orig_md5": orig_md5, "hashes": hashes, "me": _build_me_payload(user)}
    finally:
        safe_remove(*temp_variants)
        gc.collect()


@app.post("/api/creative/photo-ops")
def api_creative_photo_ops(
    request: Request,
    file: UploadFile = File(...),
    mode: str = Form("text"),
    param: str = Form(""),
    x_tg_init_data: str | None = Header(default=None),
):
    """Универсальный обработчик фото: text | localize | add_wm | remove_wm | noise."""
    import gc
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    raw = file.file.read()
    uid_tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"wa_pop_in_{uid_tag}.jpg")
    op = temp_path(f"wa_pop_out_{uid_tag}.jpg")
    note = ""
    try:
        with Image.open(io.BytesIO(raw)) as src:
            src_rgb = src.convert("RGB")
            src_rgb.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            src_rgb.save(ip, "JPEG", quality=93)

        if mode == "noise":
            image_gen.apply_ai_noise(ip, op)
            note = "Anti-AI шум наложен."
        elif mode == "remove_wm":
            with Image.open(ip) as src:
                image_gen.remove_watermark_blur(src).convert("RGB").save(op, "JPEG", quality=94)
            note = "Вотермарк удалён."
        elif mode == "add_wm":
            wm_text = param.strip() or "@MetaBreakerAI"
            with Image.open(ip) as src:
                image_gen.apply_custom_watermark(src, wm_text).convert("RGB").save(op, "JPEG", quality=94)
            note = f"Вотермарк «{wm_text}» добавлен."
        elif mode == "localize":
            target_lang = param.strip() or "English"
            b64 = base64.b64encode(Path(ip).read_bytes()).decode("utf-8")
            tr = ask_pollinations_vision(
                f"Прочитай весь текст на картинке и переведи на {target_lang}. Выведи ТОЛЬКО перевод.",
                b64,
                max_tokens=200,
            )
            if tr.startswith("ERROR"):
                raise HTTPException(status_code=502, detail=tr)
            with Image.open(ip) as src:
                image_gen.draw_wrapped_caption(src, tr.strip(), add_gradient=True).convert("RGB").save(op, "JPEG", quality=94)
            note = f"Перевод ({target_lang}): {tr.strip()}"
        else:
            caption = param.strip() or "MetaBreaker AI"
            with Image.open(ip) as src:
                image_gen.draw_wrapped_caption(src, caption, add_gradient=True).convert("RGB").save(op, "JPEG", quality=94)
            note = "Текст наложен."

        b64_out = base64.b64encode(Path(op).read_bytes()).decode("utf-8")
        database.spend_credit(user["id"], "creative")
        return {"ok": True, "image_data_url": f"data:image/jpeg;base64,{b64_out}", "note": note, "me": _build_me_payload(user)}
    finally:
        safe_remove(ip, op)
        gc.collect()


class WhitePageReq(BaseModel):
    niche: str
    lang: str = "EN"


@app.post("/api/creative/whitepage")
def api_whitepage(body: WhitePageReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    bio = tools_module.generate_whitepage_zip(body.niche, lang=body.lang)
    zip_path = temp_path(f"wa_wp_{uuid.uuid4().hex[:8]}.zip")
    Path(zip_path).write_bytes(bio.getvalue())
    dl_url = _register_download(zip_path, bio.name, "application/zip")
    database.spend_credit(user["id"], "creative")
    return {"ok": True, "download_url": dl_url, "filename": bio.name, "me": _build_me_payload(user)}


@app.post("/api/creative/presell")
def api_presell(body: TopicReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    res = empire_module.build_full_landing_html(body.topic.strip(), "2 990 ₽", "5 490 ₽", "RU", "https://your-offer-link.com")
    dl_url = _register_download(res["html_path"], "landing.html", "text/html")
    database.spend_credit(user["id"], "ai")
    return {"ok": True, "download_url": dl_url, "headline": res["h1"], "me": _build_me_payload(user)}


class MockupReq(BaseModel):
    kind: str  # push | chat | review | crypto | payment
    data: str


@app.post("/api/creative/mockup")
def api_mockup(body: MockupReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    mid = random.randint(100000, 999999)
    out = None
    try:
        parts = [x.strip() for x in (body.data or "").split("|") if x.strip()]
        if not parts:
            raise HTTPException(status_code=400, detail="Введи данные для макета")

        if body.kind == "push":
            if "|" in (body.data or ""):
                app_name, msg_text = [x.strip() for x in body.data.split("|", 1)]
            else:
                app_name, msg_text = "Telegram", parts[0]
            out = image_gen.generate_push(app_name or "Telegram", msg_text or parts[0], mid)
        elif body.kind == "chat":
            name = parts[0] if len(parts) >= 2 else "Менеджер"
            msgs = parts[1:] if len(parts) >= 2 else [parts[0]]
            out = image_gen.generate_chat(name, msgs, mid)
        elif body.kind == "review":
            if len(parts) >= 4:
                plat, rname, rstar_s, rtxt = parts[0], parts[1], parts[2], " | ".join(parts[3:])
            elif len(parts) == 3:
                plat, rname, rstar_s, rtxt = "trustpilot", parts[0], parts[1], parts[2]
            elif len(parts) == 2:
                plat, rname, rstar_s, rtxt = "trustpilot", parts[0], "5", parts[1]
            else:
                plat, rname, rstar_s, rtxt = "trustpilot", "Алексей", "5", parts[0]
            try:
                rstar = max(1, min(5, int(float(re.sub(r"[^0-9.]", "", rstar_s) or 5))))
            except Exception:
                rstar = 5
            out = image_gen.generate_review(plat, rname, rstar, rtxt, mid)
        elif body.kind == "crypto":
            if len(parts) >= 4:
                crypto_in = body.data
            else:
                amt = parts[0]
                coin = parts[1] if len(parts) > 1 else "USDT"
                addr = parts[2] if len(parts) > 2 else "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE"
                crypto_in = f"sent | {amt} | {coin} | {addr}"
            out = image_gen.create_crypto_receipt(crypto_in, mid)
            if str(out).startswith("ERROR"):
                raise HTTPException(status_code=400, detail=out)
        elif body.kind == "wallet":
            w_screen = parts[0] if len(parts) >= 3 and parts[0] in ("1", "2", "3") else "1"
            idx_off = 1 if len(parts) >= 3 and parts[0] in ("1", "2", "3") else 0
            w_amt = parts[idx_off] if len(parts) > idx_off else "12500"
            w_addr = parts[idx_off + 1] if len(parts) > idx_off + 1 else "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE"
            w_batt = parts[idx_off + 2] if len(parts) > idx_off + 2 else "87"
            out = image_gen.generate_wallet(w_screen, datetime.now(), w_addr, w_batt, w_amt, mid)
        elif body.kind == "payment":
            if len(parts) >= 3:
                psys, pamt, pname = parts[0], parts[1], " | ".join(parts[2:])
            elif len(parts) == 2:
                psys, pamt, pname = "stripe", parts[0], parts[1]
            else:
                psys, pamt, pname = "stripe", parts[0], "Client"
            out = payment_module.create_payment_receipt(psys, pamt, pname, mid)
        else:
            raise HTTPException(status_code=400, detail="Неизвестный тип макета")

        raw_bytes = Path(out).read_bytes()
        b64 = base64.b64encode(raw_bytes).decode("utf-8")
        dl_url = _register_download(out, f"MetaBreaker_{body.kind}_{mid}.jpg", "image/jpeg")
        database.spend_credit(user["id"], "creative")
        database.log_project(user["id"], "creative", f"📱 Макет ({body.kind})", body.data[:60], dl_url)
        return {"ok": True, "image_data_url": f"data:image/jpeg;base64,{b64}", "download_url": dl_url, "me": _build_me_payload(user)}
    except HTTPException:
        if out and not str(out).startswith("ERROR"):
            safe_remove(out)
        raise
    except Exception as e:
        if out and not str(out).startswith("ERROR"):
            safe_remove(out)
        logger.exception("api_mockup error (%s): %s", body.kind, e)
        raise HTTPException(status_code=400, detail=f"Ошибка генерации макета: {e}")


# ---------- ВИДЕО-СТУДИЯ (ВСЕ ФУНКЦИИ ВИДЕО!) ----------

def _ffmpeg_bin() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


@app.post("/api/video/reels916")
def api_video_reels916(request: Request, file: UploadFile = File(...), x_tg_init_data: str | None = Header(default=None)):
    import gc, subprocess
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Видео больше 25 МБ")
    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"wa_v916_in_{tag}.mp4")
    op = temp_path(f"wa_v916_out_{tag}.mp4")
    try:
        Path(ip).write_bytes(raw)
        # Быстрый Blur: размываем уменьшенный фон 180x320 и растягиваем до 720x1280 (в 5x быстрее!)
        cmd = [
            _ffmpeg_bin(), "-y", "-i", ip,
            "-filter_complex",
            "[0:v]split=2[bg][fg];[bg]scale=180:320:force_original_aspect_ratio=increase,crop=180:320,boxblur=6:2,scale=720:1280[b];[fg]scale=720:1280:force_original_aspect_ratio=decrease[f];[b][f]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]",
            "-map", "[v]", "-map", "0:a?",
            "-r", "24", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k",
            "-c:a", "aac", "-b:a", "128k", "-threads", "1", "-movflags", "+faststart",
            op,
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=80)
        if res.returncode != 0 or not os.path.exists(op) or os.path.getsize(op) < 1024:
            raise HTTPException(status_code=400, detail="Не удалось сконвертировать видео в 9:16")
        dl_url = _register_download(op, "reels_9x16.mp4", "video/mp4")
        database.spend_credit(user["id"], "video")
        return {"ok": True, "video_url": dl_url, "me": _build_me_payload(user)}
    finally:
        safe_remove(ip)
        gc.collect()


@app.post("/api/video/subtitles")
def api_video_subtitles(
    request: Request,
    file: UploadFile = File(...),
    style: str = Form("tiktok"),
    x_tg_init_data: str | None = Header(default=None),
):
    import gc, subprocess
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Видео больше 25 МБ")
    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"wa_vsub_in_{tag}.mp4")
    aud = temp_path(f"wa_vsub_aud_{tag}.mp3")
    op = temp_path(f"wa_vsub_out_{tag}.mp4")
    png_files = []
    ff = _ffmpeg_bin()
    try:
        Path(ip).write_bytes(raw)
        orig_w, orig_h, dur, has_audio = mediabuyer_module._ff_probe(ip)
        if not has_audio:
            raise HTTPException(status_code=400, detail="В видео нет звуковой дорожки")
        r_aud = subprocess.run(
            [ff, "-y", "-i", ip, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", "-threads", "1", aud],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30,
        )
        if r_aud.returncode != 0 or not os.path.exists(aud) or os.path.getsize(aud) < 512:
            raise HTTPException(status_code=400, detail="Не удалось извлечь аудио из видео")

        with open(aud, "rb") as af:
            tr = whisper_client.audio.transcriptions.create(model="whisper-large-v3", file=af, response_format="verbose_json")
        segments = getattr(tr, "segments", None) or []
        if not segments:
            raise HTTPException(status_code=400, detail="Речь не распознана (попробуйте видео с чётким голосом)")

        scale = min(1.0, 720.0 / max(1, orig_w))
        out_w = max(2, int(round(orig_w * scale)) // 2 * 2)
        out_h = max(2, int(round(orig_h * scale)) // 2 * 2)

        sub_items = []
        for idx, seg in enumerate(segments[:24]):
            st = max(0.0, float(video_gen._seg(seg, "start", 0)))
            en = min(float(dur), float(video_gen._seg(seg, "end", st + 1.0)))
            tx = (video_gen._seg(seg, "text", "") or "").strip()
            if not tx or en <= st:
                continue
            ovl = video_gen._render_caption_overlay(tx, out_w, out_h, add_pill=(style == "cinema"), font_ratio=0.056, style=style)
            p_png = temp_path(f"wa_vsub_p{idx}_{tag}.png")
            ovl.save(p_png, "PNG")
            png_files.append(p_png)
            sub_items.append((p_png, st, en))

        if not sub_items:
            raise HTTPException(status_code=400, detail="Речь не распознана")

        cmd = [ff, "-y", "-i", ip]
        for p_png, _, _ in sub_items:
            cmd += ["-i", p_png]
        fc_parts = [f"[0:v]scale={out_w}:{out_h}[v0]"]
        for i, (_, st, en) in enumerate(sub_items):
            inp_idx = i + 1
            fc_parts.append(f"[v{i}][{inp_idx}:v]overlay=0:0:enable='between(t,{st:.2f},{en:.2f})'[v{i+1}]")
        last_v = f"[v{len(sub_items)}]"
        fc_parts.append(f"{last_v}format=yuv420p[vout]")
        cmd += [
            "-filter_complex", ";".join(fc_parts),
            "-map", "[vout]", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k",
            "-c:a", "copy", "-threads", "1", "-movflags", "+faststart", op,
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=80)
        if res.returncode != 0 or not os.path.exists(op) or os.path.getsize(op) < 1024:
            cmd_fb = [x if x != "copy" else "aac" for x in cmd]
            res2 = subprocess.run(cmd_fb, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=80)
            if res2.returncode != 0 or not os.path.exists(op):
                raise HTTPException(status_code=400, detail="Не удалось наложить субтитры на видео")
        dl_url = _register_download(op, f"subtitles_{style}.mp4", "video/mp4")
        database.spend_credit(user["id"], "video")
        return {"ok": True, "video_url": dl_url, "phrases": len(sub_items), "me": _build_me_payload(user)}
    finally:
        safe_remove(ip, aud, *png_files)
        gc.collect()


@app.post("/api/video/dub")
def api_video_dub(
    request: Request,
    file: UploadFile = File(...),
    target_lang: str = Form("English"),
    x_tg_init_data: str | None = Header(default=None),
):
    import gc, subprocess
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"wa_vdub_in_{tag}.mp4")
    aud = temp_path(f"wa_vdub_aud_{tag}.mp3")
    voice = temp_path(f"wa_vdub_v_{tag}.mp3")
    op = temp_path(f"wa_vdub_out_{tag}.mp4")
    ff = _ffmpeg_bin()
    try:
        Path(ip).write_bytes(raw)
        _, _, _, has_audio = mediabuyer_module._ff_probe(ip)
        if not has_audio:
            raise HTTPException(status_code=400, detail="В видео нет звуковой дорожки")
        r_aud = subprocess.run(
            [ff, "-y", "-i", ip, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", "-threads", "1", aud],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30,
        )
        if r_aud.returncode != 0 or not os.path.exists(aud) or os.path.getsize(aud) < 512:
            raise HTTPException(status_code=400, detail="Не удалось извлечь звук из видео")
        with open(aud, "rb") as af:
            tr = whisper_client.audio.transcriptions.create(model="whisper-large-v3", file=af, response_format="verbose_json")
        orig = (getattr(tr, "text", "") or "").strip()
        if not orig or not re.search(r"[A-Za-zА-Яа-яЁё0-9]", orig):
            raise HTTPException(status_code=400, detail="Речь не распознана — загрузите видео с чётким голосом")
        translated = ask_pollinations(f"Переведи на {target_lang}, выведи ТОЛЬКО чистый текст перевода без пояснений:\n\n{orig}", max_tokens=1200)
        if translated.startswith("ERROR"):
            raise HTTPException(status_code=502, detail=translated)
        translated = translated.strip()
        if not re.search(r"[A-Za-zА-Яа-яЁё0-9]", translated):
            raise HTTPException(status_code=400, detail="Не удалось перевести речь — попробуйте видео с более чёткой озвучкой")
        try:
            video_gen.synthesize_speech(translated, video_gen._resolve_tts_lang(target_lang), voice)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Ошибка синтеза речи: {e}")

        # Мгновенная замена аудиодорожки без перекодирования видео (0.5с, ~15 МБ RAM!)
        cmd = [
            ff, "-y", "-i", ip, "-i", voice,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
            "-shortest", "-movflags", "+faststart", op,
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=45)
        if res.returncode != 0 or not os.path.exists(op) or os.path.getsize(op) < 1024:
            cmd_fb = [
                ff, "-y", "-i", ip, "-i", voice,
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                "-shortest", "-threads", "1", "-movflags", "+faststart", op,
            ]
            res2 = subprocess.run(cmd_fb, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
            if res2.returncode != 0 or not os.path.exists(op):
                raise HTTPException(status_code=400, detail="Не удалось собрать видео с новой озвучкой")
        dl_url = _register_download(op, f"dubbed_{target_lang}.mp4", "video/mp4")
        database.spend_credit(user["id"], "video")
        return {"ok": True, "video_url": dl_url, "translated": translated, "me": _build_me_payload(user)}
    finally:
        safe_remove(ip, aud, voice)
        gc.collect()


@app.post("/api/video/trim")
def api_video_trim(
    request: Request,
    file: UploadFile = File(...),
    start_sec: float = Form(0.0),
    end_sec: float = Form(5.0),
    x_tg_init_data: str | None = Header(default=None),
):
    import gc, subprocess
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    if start_sec < 0 or end_sec <= start_sec:
        raise HTTPException(status_code=400, detail="Конец должен быть больше начала")
    raw = file.file.read()
    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"wa_vtr_in_{tag}.mp4")
    op = temp_path(f"wa_vtr_out_{tag}.mp4")
    try:
        Path(ip).write_bytes(raw)
        dur = max(0.2, float(end_sec) - float(start_sec))
        cmd = [
            _ffmpeg_bin(), "-y", "-ss", f"{float(start_sec):.3f}", "-i", ip, "-t", f"{dur:.3f}",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-threads", "1", "-movflags", "+faststart",
            op,
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
        if res.returncode != 0 or not os.path.exists(op) or os.path.getsize(op) < 1024:
            raise HTTPException(status_code=400, detail="Не удалось обрезать видео (проверь таймкоды)")
        dl_url = _register_download(op, "trimmed.mp4", "video/mp4")
        database.spend_credit(user["id"], "video")
        return {"ok": True, "video_url": dl_url, "me": _build_me_payload(user)}
    finally:
        safe_remove(ip)
        gc.collect()


@app.post("/api/video/convert")
def api_video_convert(request: Request, file: UploadFile = File(...), x_tg_init_data: str | None = Header(default=None)):
    import gc, subprocess
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    tag = uuid.uuid4().hex[:8]
    ip = temp_path(f"wa_vcv_in_{tag}.mp4")
    mp3 = temp_path(f"wa_vcv_{tag}.mp3")
    gif = temp_path(f"wa_vcv_{tag}.gif")
    try:
        Path(ip).write_bytes(raw)
        ff = _ffmpeg_bin()
        mp3_url = None
        r_mp3 = subprocess.run([ff, "-y", "-i", ip, "-vn", "-acodec", "libmp3lame", "-q:a", "4", "-threads", "1", mp3], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=45)
        if r_mp3.returncode == 0 and os.path.exists(mp3) and os.path.getsize(mp3) > 512:
            mp3_url = _register_download(mp3, "audio.mp3", "audio/mpeg")
        r_gif = subprocess.run(
            [ff, "-y", "-i", ip, "-t", "5", "-vf", "fps=10,scale=480:-1:flags=lanczos", "-threads", "1", gif],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60,
        )
        if r_gif.returncode != 0 or not os.path.exists(gif) or os.path.getsize(gif) < 512:
            raise HTTPException(status_code=400, detail="Не удалось сконвертировать видео в GIF")
        gif_url = _register_download(gif, "preview.gif", "image/gif")
        database.spend_credit(user["id"], "video")
        return {"ok": True, "mp3_url": mp3_url, "gif_url": gif_url, "me": _build_me_payload(user)}
    finally:
        safe_remove(ip)
        gc.collect()


class UrlReq(BaseModel):
    url: str


@app.post("/api/video/download")
def api_video_download(body: UrlReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    base_out = temp_path(f"wa_dl_{uuid.uuid4().hex[:8]}")
    try:
        vid = mediabuyer_module.smart_download_video(body.url.strip(), base_out, audio_only=False)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)[:180])
    dl_url = _register_download(vid, "video.mp4", "video/mp4")
    database.spend_credit(user["id"], "video")
    return {"ok": True, "video_url": dl_url, "me": _build_me_payload(user)}


# ---------- ИНСТРУМЕНТЫ (+ ГЕНЕРАТОР СВЯЗКИ В 1 КЛИК!) ----------

class BundleReq(BaseModel):
    offer: str
    geo: str = "Россия / RU"
    site_url: str = "https://your-offer.com"


@app.post("/api/tools/bundle")
def api_tools_bundle(body: BundleReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """УНИКАЛЬНАЯ ФИЧА: Генератор полной арбитражной связки в 1 клик!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    prompt = (
        f"Собери ГОТОВУЮ рекламную связку для запуска трафика.\n"
        f"Оффер/Ниша: {body.offer}\nГЕО/Язык: {body.geo}\n\n"
        f"Оформи чётко по блокам:\n"
        f"1. 🔥 3 ЦЕПЛЯЮЩИХ ХУКА (на языке ГЕО + перевод)\n"
        f"2. 📝 2 ГОТОВЫХ ОБЪЯВЛЕНИЯ (Заголовок + Текст + CTA)\n"
        f"3. 🎬 СЦЕНАРИЙ 15-СЕК REELS/TIKTOK\n"
        f"4. 🎯 ТАРГЕТИНГ (возраст, интересы, боли ЦА)\n"
        f"5. 🔑 8 АНТИ-БАН КЛЮЧЕВЫХ СЛОВ\n"
        f"6. 🌐 ИДЕЯ ПРЕЛЕНДА"
    )
    ans = ask_pollinations(prompt, max_tokens=1800, system_prompt=AI_PERSONAS["arbitrage"][1])
    if ans.startswith("ERROR"):
        raise HTTPException(status_code=502, detail=ans)
    base_url = body.site_url.strip() or "https://your-offer.com"
    sep = "&" if "?" in base_url else "?"
    utm_link = f"{base_url}{sep}utm_source=fb&utm_medium=cpc&utm_campaign={urllib.parse.quote(body.offer[:20])}&sub_id={{subid}}"
    database.spend_credit(user["id"], "tools")
    return {"ok": True, "bundle": ans, "utm_link": utm_link, "me": _build_me_payload(user)}


class QrReq(BaseModel):
    data: str
    style: str = "neon"


@app.post("/api/tools/qr")
def api_tools_qr(body: QrReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    out = tools_module.generate_styled_qr(body.data, random.randint(10000, 99999), style=body.style)
    try:
        b64 = base64.b64encode(Path(out).read_bytes()).decode("utf-8")
        database.spend_credit(user["id"], "tools")
        return {"ok": True, "image_data_url": f"data:image/png;base64,{b64}", "me": _build_me_payload(user)}
    finally:
        safe_remove(out)


class DomainReq(BaseModel):
    domain: str


@app.post("/api/tools/domain")
def api_tools_domain(body: DomainReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    rep = re.sub(r"<[^>]+>", "", tools_module.check_domain_pro(body.domain))
    database.spend_credit(user["id"], "tools")
    return {"ok": True, "report": rep, "me": _build_me_payload(user)}


@app.post("/api/tools/shorten")
def api_tools_shorten(body: UrlReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    short = tools_module.shorten_url(body.url)
    database.spend_credit(user["id"], "tools")
    return {"ok": True, "short_url": short, "me": _build_me_payload(user)}


@app.post("/api/tools/landing")
def api_tools_landing(body: UrlReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    zp, cnt = tools_module.download_landing_zip(body.url, random.randint(10000, 99999))
    dl_url = _register_download(zp, "landing.zip", "application/zip")
    database.spend_credit(user["id"], "tools")
    return {"ok": True, "download_url": dl_url, "assets": cnt, "me": _build_me_payload(user)}


class SpintaxReq(BaseModel):
    pattern: str


@app.post("/api/tools/spintax")
def api_tools_spintax(body: SpintaxReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")

    def expand(pat: str) -> str:
        res = pat
        for _ in range(25):
            upd = re.sub(r"\{([^{}]+)\}", lambda m: random.choice(m.group(1).split("|")), res)
            if upd == res:
                break
            res = upd
        return res

    database.spend_credit(user["id"], "tools")
    return {"ok": True, "variants": [expand(body.pattern) for _ in range(10)], "me": _build_me_payload(user)}


@app.post("/api/tools/keywords")
def api_tools_keywords(body: TopicReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    ans = ask_pollinations(
        f"Для темы '{body.topic}' придумай 12 безопасных ключевых слов (до 3 слов) без триггеров модерации. Выведи списком.",
        max_tokens=450,
    )
    if ans.startswith("ERROR"):
        raise HTTPException(status_code=502, detail=ans)
    database.spend_credit(user["id"], "tools")
    return {"ok": True, "keywords": ans, "me": _build_me_payload(user)}


class ProxyCheckReq(BaseModel):
    proxies: str = ""
    mode: str = "parse"  # parse | check


@app.post("/api/tools/proxies")
def api_tools_proxies(body: ProxyCheckReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    plist = []
    if body.mode == "check":
        plist = [x.strip() for x in body.proxies.splitlines() if x.strip()][:80]
    else:
        for proto, u in (
            ("http://", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt"),
            ("socks5://", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt"),
        ):
            try:
                lines = [f"{proto}{ln.strip()}" for ln in requests.get(u, timeout=8).text.splitlines() if ln.strip()]
                random.shuffle(lines)
                plist.extend(lines[:40])
            except Exception:
                pass

    working = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=40) as ex:
        for r in ex.map(_check_single_proxy_fast, plist):
            if r:
                working.append(r)

    database.spend_credit(user["id"], "tools")
    return {"ok": True, "tested": len(plist), "working": working, "me": _build_me_payload(user)}


# ---------- ПОДДЕРЖКА И СЕКРЕТНАЯ МИНИ-АДМИНКА ----------

class TicketReq(BaseModel):
    message: str


@app.post("/api/support/ticket")
def api_support_ticket(body: TicketReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    msg = body.message.strip()
    if len(msg) < 3:
        raise HTTPException(status_code=400, detail="Напиши сообщение подробнее")
    database.cursor.execute(
        "INSERT INTO tickets (user_id, username, message, status) VALUES (?, ?, ?, 'open')",
        (user["id"], user.get("username") or "скрыт", msg),
    )
    database.conn.commit()
    tid = database.cursor.lastrowid
    try:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("Ответить", callback_data=f"reply_{tid}"))
        bot.send_message(
            ADMIN_ID,
            f"🎫 <b>Тикет #{tid} (из Mini App)</b> от @{user.get('username') or user['id']}\n\n{msg}",
            reply_markup=kb,
            parse_mode="HTML",
        )
    except Exception:
        pass
    return {"ok": True, "ticket_id": tid}


@app.get("/api/admin/overview")
def api_admin_overview(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if not database.is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="Только для администратора")
    st = database.get_detailed_stats()
    promos = [{"code": c, "type": rt, "value": v, "used": u, "max": m} for c, rt, v, u, m in database.list_promocodes()]
    health_txt = re.sub(r"<[^>]+>", "", tools_module.get_system_health())
    return {"ok": True, "stats": st, "promos": promos, "health": health_txt}


class AdminActReq(BaseModel):
    action: str  # grant_pro | add_credits | create_promo
    target_id: int = 0
    value: int = 30
    code: str = ""
    reward_type: str = "credits"
    max_uses: int = 100


@app.post("/api/admin/action")
def api_admin_action(body: AdminActReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if not database.is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="Только для администратора")
    if body.action == "grant_pro":
        exp = database.grant_pro(body.target_id, days=max(1, body.value))
        try:
            bot.send_message(body.target_id, f"🎉 <b>Твой Pro активирован до {exp}!</b>", parse_mode="HTML")
        except Exception:
            pass
        return {"ok": True, "message": f"✅ Выдан Pro юзеру {body.target_id} до {exp}"}
    elif body.action == "add_credits":
        database.add_credits_all(body.target_id, body.value)
        try:
            bot.send_message(body.target_id, f"🎁 <b>Бонус от админа:</b> +{body.value} кредитов во все разделы!", parse_mode="HTML")
        except Exception:
            pass
        return {"ok": True, "message": f"✅ Начислено +{body.value} кредитов юзеру {body.target_id}"}
    elif body.action == "create_promo":
        ok = database.create_promocode(body.code, body.reward_type, body.value, body.max_uses)
        if not ok:
            raise HTTPException(status_code=400, detail="Проверь параметры промокода")
        return {"ok": True, "message": f"✅ Промокод {body.code.upper()} создан!"}
    raise HTTPException(status_code=400, detail="Неизвестное действие")


# ==============================================================================
# MEDIA BUYER OS v6.0 — ВСЕ НОВЫЕ ЭНДПОИНТЫ КОМБАЙНА ДЛЯ МЕДИАБАЕРОВ
# ==============================================================================

class SendToChatReq(BaseModel):
    download_url: str = ""
    image_data_url: str = ""
    audio_data_url: str = ""
    text: str = ""
    caption: str = "⚡ Результат из MetaBreaker AI Studio"


@app.post("/api/send-to-chat")
def api_send_to_chat(body: SendToChatReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """Отправляет сгенерированный файл/фото/видео/аудио/текст напрямую в чат пользователя с ботом!"""
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"]
    if uid == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram-бота @MetaBreakerAI.")
    cap = (body.caption or "⚡ Результат из MetaBreaker AI Studio").strip()[:950]

    try:
        if body.download_url and "/api/download/" in body.download_url:
            fid = body.download_url.split("?", 1)[0].rsplit("/", 1)[-1].strip()
            item = DOWNLOAD_REGISTRY.get(fid)
            if not item or not os.path.exists(item[0]):
                raise HTTPException(status_code=404, detail="Файл уже устарел, сгенерируй повторно")
            fpath, fname, mtype, _ = item
            low_name = (fname or "").lower()
            low_mt = (mtype or "").lower()
            with open(fpath, "rb") as f:
                if "video" in low_mt or low_name.endswith(".mp4"):
                    try:
                        bot.send_video(uid, f, caption=cap)
                    except Exception:
                        f.seek(0)
                        bot.send_document(uid, f, visible_file_name=fname, caption=cap)
                elif "audio" in low_mt or low_name.endswith((".mp3", ".ogg", ".wav")):
                    bot.send_audio(uid, f, title=fname, caption=cap)
                elif low_name.endswith(".gif") or "image/gif" in low_mt:
                    bot.send_animation(uid, f, caption=cap)
                elif low_name.endswith((".jpg", ".jpeg")) or "image/jpeg" in low_mt:
                    bot.send_photo(uid, f, caption=cap)
                else:
                    bot.send_document(uid, f, visible_file_name=fname, caption=cap)
            return {"ok": True, "message": "📩 Файл отправлен в твой чат с @MetaBreakerAI!"}

        if body.image_data_url and "," in body.image_data_url:
            raw = base64.b64decode(body.image_data_url.split(",", 1)[1])
            bio = io.BytesIO(raw)
            bio.name = "metabreaker_creative.jpg"
            bot.send_photo(uid, bio, caption=cap)
            return {"ok": True, "message": "📩 Картинка отправлена в твой чат с @MetaBreakerAI!"}

        if body.audio_data_url and "," in body.audio_data_url:
            raw = base64.b64decode(body.audio_data_url.split(",", 1)[1])
            bio = io.BytesIO(raw)
            bio.name = "metabreaker_voice.mp3"
            bot.send_audio(uid, bio, title="MetaBreaker Voice", caption=cap)
            return {"ok": True, "message": "📩 Аудио отправлено в твой чат с @MetaBreakerAI!"}

        if body.text.strip():
            chunk = body.text.strip()[:3900]
            try:
                bot.send_message(
                    uid,
                    f"⚡ <b>{html_lib.escape(cap)}</b>\n\n{html_lib.escape(chunk)}",
                    parse_mode="HTML",
                )
            except Exception:
                bot.send_message(uid, f"⚡ {cap}\n\n{chunk}")
            return {"ok": True, "message": "📩 Текст отправлен в твой чат с @MetaBreakerAI!"}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("api_send_to_chat error for uid=%s: %s", uid, e)
        raise HTTPException(status_code=500, detail=f"Не удалось отправить в Telegram: {e}")

    raise HTTPException(status_code=400, detail="Нет данных для отправки")


# ---------- МОИ ПРОЕКТЫ (ИСТОРИЯ) ----------

@app.get("/api/projects")
def api_projects(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    return {"ok": True, "projects": database.list_projects(user["id"], limit=25)}


# ---------- QUEST HUB & ЛИДЕРБОРД ----------

@app.get("/api/quests")
def api_quests(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    return {
        "ok": True,
        "quests": database.get_quests_status(user["id"]),
        "leaderboard": database.get_leaderboard(8),
    }


class QuestClaimReq(BaseModel):
    quest_id: str


@app.post("/api/quests/claim")
def api_quests_claim(body: QuestClaimReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    ok, msg = database.claim_quest(user["id"], body.quest_id)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {
        "ok": True,
        "message": msg,
        "quests": database.get_quests_status(user["id"]),
        "me": _build_me_payload(user),
    }


# ---------- ПРОФИТ-ТРЕКЕР СВЯЗОК ----------

class CampaignReq(BaseModel):
    offer: str
    geo: str = "RU"
    source: str = "FB"
    spend: float = 100.0
    leads: int = 5
    payout: float = 30.0
    commission_pct: float = 5.0
    tax_pct: float = 0.0
    note: str = ""


@app.get("/api/tracker/campaigns")
def api_tracker_list(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    items = database.list_campaigns(user["id"], limit=50)
    total_spend = round(sum(x["gross_spend"] for x in items), 2)
    total_rev = round(sum(x["revenue"] for x in items), 2)
    total_profit = round(total_rev - total_spend, 2)
    avg_roi = round((total_profit / total_spend * 100.0) if total_spend > 0 else 0.0, 1)
    return {
        "ok": True,
        "campaigns": items,
        "summary": {
            "total_spend": total_spend,
            "total_revenue": total_rev,
            "total_profit": total_profit,
            "avg_roi": avg_roi,
            "count": len(items),
        },
    }


@app.post("/api/tracker/campaigns")
def api_tracker_add(body: CampaignReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи название оффера/связки")
    cid = database.add_campaign(
        user["id"],
        body.offer.strip(),
        body.geo.strip() or "RU",
        body.source.strip() or "FB",
        body.spend,
        body.leads,
        body.payout,
        body.commission_pct,
        body.tax_pct,
        body.note.strip(),
    )
    items = database.list_campaigns(user["id"], limit=50)
    total_spend = round(sum(x["gross_spend"] for x in items), 2)
    total_rev = round(sum(x["revenue"] for x in items), 2)
    total_profit = round(total_rev - total_spend, 2)
    avg_roi = round((total_profit / total_spend * 100.0) if total_spend > 0 else 0.0, 1)
    return {
        "ok": True,
        "id": cid,
        "campaigns": items,
        "summary": {"total_spend": total_spend, "total_revenue": total_rev, "total_profit": total_profit, "avg_roi": avg_roi, "count": len(items)},
    }


@app.delete("/api/tracker/campaigns/{cid}")
def api_tracker_delete(cid: int, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    database.delete_campaign(user["id"], cid)
    return {"ok": True}


# ---------- КРЕАТИВНЫЙ ЗАВОД v6.0 ----------

@app.post("/api/mb/autopack")
def api_mb_autopack(
    request: Request,
    file: UploadFile = File(...),
    uniq: bool = Form(True),
    x_tg_init_data: str | None = Header(default=None),
):
    """📐 Auto-Pack Ресайзер: 1 крео -> 4 плейсмента (1:1, 4:5, 9:16, 16:9) в ZIP!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    raw = file.file.read()
    zip_path, items = mediabuyer_module.build_autopack_zip(raw, uniq=uniq)
    dl_url = _register_download(zip_path, "MetaBreaker_AutoPack_4x.zip", "application/zip")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", "📐 Auto-Pack 4 плейсмента", "1:1, 4:5, 9:16, 16:9", dl_url)
    return {"ok": True, "download_url": dl_url, "items": items, "me": _build_me_payload(user)}


class Matrix3x3Req(BaseModel):
    offer: str
    geo: str = "Россия / RU"
    ratio: str = "1:1"


@app.post("/api/mb/matrix3x3")
def api_mb_matrix3x3(body: Matrix3x3Req, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🏭 Матрица Тестов 3×3: 3 угла × 3 визуала = 9 готовых креативов + CSV в ZIP!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер/продукт")
    zip_path, meta = mediabuyer_module.build_matrix_3x3_zip(body.offer.strip(), body.geo, body.ratio)
    dl_url = _register_download(zip_path, "MetaBreaker_Matrix_3x3.zip", "application/zip")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🏭 Матрица 3×3: {body.offer[:30]}", f"9 крео ({body.geo})", dl_url)
    return {"ok": True, "download_url": dl_url, **meta, "me": _build_me_payload(user)}


@app.post("/api/mb/multigeo")
def api_mb_multigeo(
    request: Request,
    file: UploadFile = File(...),
    geos: str = Form("DE,ES,PL"),
    x_tg_init_data: str | None = Header(default=None),
):
    """🌍 Мульти-ГЕО Локализатор: 1 крео -> до 5 стран с валютой и сленгом в ZIP!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    raw = file.file.read()
    geo_list = [x.strip().upper() for x in geos.split(",") if x.strip()]
    zip_path, results = mediabuyer_module.build_multigeo_zip(raw, geo_list)
    dl_url = _register_download(zip_path, "MetaBreaker_MultiGEO.zip", "application/zip")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🌍 Мульти-ГЕО ({', '.join(r['geo'] for r in results)})", f"{len(results)} стран в ZIP", dl_url)
    return {"ok": True, "download_url": dl_url, "results": results, "me": _build_me_payload(user)}


class CarouselReq(BaseModel):
    topic: str
    lang: str = "ru"
    slides: int = 5


@app.post("/api/mb/carousel")
def api_mb_carousel(body: CarouselReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🎠 AI-Карусель 9:16 (5 слайдов для TikTok/Instagram в ZIP)!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    if not body.topic.strip():
        raise HTTPException(status_code=400, detail="Введи тему карусели")
    zip_path, slides = mediabuyer_module.build_carousel_zip(body.topic.strip(), body.lang, body.slides)
    dl_url = _register_download(zip_path, "MetaBreaker_Carousel_9x16.zip", "application/zip")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🎠 Карусель: {body.topic[:32]}", f"{len(slides)} слайдов 9:16", dl_url)
    return {"ok": True, "download_url": dl_url, "slides": slides, "me": _build_me_payload(user)}


# ---------- ИИ-ДОКТОР, POLICY SHIELD, UGC, КОММЕНТЫ ----------

class DoctorReq(BaseModel):
    source: str = "Facebook Ads"
    cpm: float = 12.0
    ctr: float = 1.2
    clicks: int = 200
    leads: int = 4
    approve_pct: float = 45.0
    spend: float = 120.0
    payout: float = 35.0


@app.post("/api/mb/doctor")
def api_mb_doctor(body: DoctorReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🩺 ИИ-Доктор Кампаний: точный диагноз слива и план действий!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    diag = mediabuyer_module.diagnose_campaign(
        body.source, body.cpm, body.ctr, body.clicks, body.leads, body.approve_pct, body.spend, body.payout
    )
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🩺 Доктор ({body.source}): {diag['verdict']}", f"ROI {diag['metrics']['roi']}% | {diag['bottleneck']}")
    return {"ok": True, "diagnosis": diag, "me": _build_me_payload(user)}


class PolicyReq(BaseModel):
    text: str
    platform: str = "Facebook Ads"


@app.post("/api/mb/policy-shield")
def api_mb_policy_shield(body: PolicyReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🛡️ Policy Shield Pro: Анти-Бан сканер текстов и URL!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="Вставь текст или URL")
    try:
        res = mediabuyer_module.scan_policy_shield(body.text, body.platform)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🛡️ Policy Shield ({body.platform})", f"Risk: {res.get('risk_score')}/100")
    return {"ok": True, "shield": res, "me": _build_me_payload(user)}


class UgcReq(BaseModel):
    offer: str
    geo: str = "Россия / RU"
    duration: int = 20


@app.post("/api/mb/ugc-script")
def api_mb_ugc_script(body: UgcReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🎬 Генератор ТЗ для UGC-актёров (раскадровка + 3 хука)!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер")
    brief = mediabuyer_module.generate_ugc_brief(body.offer.strip(), body.geo, body.duration)
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🎬 UGC-ТЗ: {body.offer[:32]}", f"{body.geo} ({body.duration}с)")
    return {"ok": True, "brief": brief, "me": _build_me_payload(user)}


class CommentsReq(BaseModel):
    offer: str
    geo: str = "Польша / PL"
    count: int = 10


@app.post("/api/mb/comments")
def api_mb_comments(body: CommentsReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """💬 Генератор живых комментариев под ГЕО + HTML-блок!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер")
    res = mediabuyer_module.generate_geo_comments(body.offer.strip(), body.geo, body.count)
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"💬 Комменты ({body.geo})", f"{len(res['comments'])} живых комментов")
    return {"ok": True, **res, "me": _build_me_payload(user)}


# ---------- ЛЕНДИНГИ: SPEED & PIXEL AUDIT, WEBP-СЖИМАТЕЛЬ, 4 БОЕВЫХ ПРЕЛЕНДА ----------

@app.post("/api/mb/speed-audit")
def api_mb_speed_audit(body: UrlReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """⚡ Speed & Pixel Аудитор + Spy-разбор лендинга по URL!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    try:
        res = mediabuyer_module.audit_landing_speed_and_spy(body.url)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка аудита URL: {e}")
    database.spend_credit(user["id"], "tools")
    database.log_project(user["id"], "tools", f"⚡ Аудит ленда: {res['title'][:28]}", f"Score {res['speed_score']}/100 • {res['ttfb_ms']}мс")
    return {"ok": True, "audit": res, "me": _build_me_payload(user)}


@app.post("/api/mb/compress-landing")
def api_mb_compress_landing(
    request: Request,
    file: UploadFile = File(...),
    x_tg_init_data: str | None = Header(default=None),
):
    """⚡ WebP-Сжиматель Лендингов (ZIP -> сверхлёгкий ZIP)!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    raw = file.file.read()
    if len(raw) > 30 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="ZIP больше 30 МБ")
    try:
        out_zip, stats = mediabuyer_module.compress_landing_zip(raw)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Некорректный ZIP-архив: {e}")
    dl_url = _register_download(out_zip, "landing_webp_fast.zip", "application/zip")
    database.spend_credit(user["id"], "tools")
    database.log_project(user["id"], "tools", "⚡ WebP-сжатие ленда", f"-{stats['saved_pct']}% ({stats['orig_kb']}→{stats['new_kb']} КБ)", dl_url)
    return {"ok": True, "download_url": dl_url, "stats": stats, "me": _build_me_payload(user)}


class PresellProReq(BaseModel):
    template: str = "quiz"  # quiz | wheel | news | offer
    offer: str
    geo: str = "RU"
    offer_url: str = "https://your-offer-link.com"
    pixel_id: str = ""


@app.post("/api/mb/presell-pro")
def api_mb_presell_pro(body: PresellProReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🌐 Боевой Конструктор Прелендов 2.0 (4 шаблона + проброс UTM + Pixel в ZIP)!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер")
    zip_path, meta = mediabuyer_module.generate_battle_presell_zip(
        body.template, body.offer.strip(), body.geo, body.offer_url, body.pixel_id
    )
    dl_url = _register_download(zip_path, f"presell_{body.template}.zip", "application/zip")
    html_url = ""
    preview_url = ""
    if meta.get("html_path") and Path(meta["html_path"]).exists():
        html_url = _register_download(meta["html_path"], f"presell_{body.template}.html", "text/html")
        preview_url = html_url.replace("/api/download/", "/api/preview/", 1)
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🌐 Преленд ({body.template}): {body.offer[:25]}", meta["headline"], dl_url)
    return {
        "ok": True,
        "download_url": dl_url,
        "html_url": html_url,
        "preview_url": preview_url,
        "template": meta["template"],
        "headline": meta["headline"],
        "cta": meta["cta"],
        "me": _build_me_payload(user),
    }


# ---------- ВИДЕО v6.0: JUMPCUT, AD-SPEC ПОЛИРОВЩИК, ПЕРЕХВАТЧИК REELS ----------

@app.post("/api/mb/jumpcut")
def api_mb_jumpcut(request: Request, file: UploadFile = File(...), x_tg_init_data: str | None = Header(default=None)):
    """✂️ Авто-JumpCut: вырезает паузы и тишину из UGC-видео!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Видео больше 25 МБ")
    try:
        out_mp4, stats = mediabuyer_module.process_video_jumpcut(raw)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка Jump-Cut: {e}")
    dl_url = _register_download(out_mp4, "jumpcut_dynamic.mp4", "video/mp4")
    database.spend_credit(user["id"], "video")
    database.log_project(user["id"], "video", "✂️ Авто-JumpCut видео", f"{stats['orig_sec']}с → {stats['new_sec']}с ({stats['cuts']} склеек)", dl_url)
    return {"ok": True, "video_url": dl_url, "stats": stats, "me": _build_me_payload(user)}


@app.post("/api/mb/adspec-video")
def api_mb_adspec_video(
    request: Request,
    file: UploadFile = File(...),
    target_sec: float = Form(15.0),
    normalize_audio: bool = Form(True),
    x_tg_init_data: str | None = Header(default=None),
):
    """🎚️ Ad-Spec Полировщик: громкость + подгонка под 15с Stories + <15MB!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    if len(raw) > 35 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Видео больше 35 МБ")
    try:
        out_mp4, stats = mediabuyer_module.process_video_adspec(raw, target_sec=target_sec, normalize_audio=normalize_audio)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка полировки видео: {e}")
    dl_url = _register_download(out_mp4, "adspec_ready.mp4", "video/mp4")
    database.spend_credit(user["id"], "video")
    database.log_project(user["id"], "video", "🎚️ Ad-Spec Полировщик", f"{stats['new_sec']}с • {stats['size_mb']} МБ", dl_url)
    return {"ok": True, "video_url": dl_url, "stats": stats, "me": _build_me_payload(user)}


class InterceptReq(BaseModel):
    url: str
    offer: str = ""
    lang: str = "ru"
    build_video: bool = False
    style: str = "tiktok"
    gender: str = "male"


@app.post("/api/mb/reels-intercept")
def api_mb_reels_intercept(body: InterceptReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🔄 Перехватчик Reels/TikTok по URL -> Расшифровка + Рерайт + опц. новый AI Reels!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    if not body.url.strip():
        raise HTTPException(status_code=400, detail="Вставь ссылку на ролик")
    try:
        res = mediabuyer_module.intercept_reels_url(
            body.url, body.offer, body.lang, body.build_video, body.style, body.gender
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка перехвата ролика: {e}")
    vid_url = _register_download(res["out_mp4"], "intercepted_reels.mp4", "video/mp4") if res.get("out_mp4") else None
    database.spend_credit(user["id"], "video")
    database.log_project(user["id"], "video", f"🔄 Перехват Reels: {body.offer[:26] or 'ролик'}", res["hook_analysis"][:100], vid_url or "")
    return {
        "ok": True,
        "orig_transcript": res["orig_transcript"],
        "hook_analysis": res["hook_analysis"],
        "rewritten_script": res["rewritten_script"],
        "video_url": vid_url,
        "me": _build_me_payload(user),
    }


@app.post("/api/mb/reels-intercept-file")
def api_mb_reels_intercept_file(
    request: Request,
    file: UploadFile = File(...),
    offer: str = Form(""),
    lang: str = Form("ru"),
    build_video: bool = Form(False),
    style: str = Form("tiktok"),
    gender: str = Form("male"),
    x_tg_init_data: str | None = Header(default=None),
):
    """🔄 Перехватчик Reels/TikTok из загруженного MP4 файла (если ролик приватный или без ссылки)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    if not raw or len(raw) > 45 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Загрузи видео до 45 МБ")
    try:
        res = mediabuyer_module.intercept_reels_url(
            "", offer, lang, build_video, style, gender, raw_video_bytes=raw
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка разбора файла: {e}")
    vid_url = _register_download(res["out_mp4"], "intercepted_reels.mp4", "video/mp4") if res.get("out_mp4") else None
    database.spend_credit(user["id"], "video")
    return {
        "ok": True,
        "orig_transcript": res["orig_transcript"],
        "hook_analysis": res["hook_analysis"],
        "rewritten_script": res["rewritten_script"],
        "video_url": vid_url,
        "me": _build_me_payload(user),
    }


# ---------- ПРОКСИ PRO, ГЕО-ПУЛЬТ, НЕЙМИНГ & UTM ----------

class ProxyProReq(BaseModel):
    proxies: str
    out_format: str = "http"  # http | socks5 | ip_port_user_pass | user_pass_at_ip_port
    check_live: bool = False


@app.post("/api/mb/proxy-pro")
def api_mb_proxy_pro(body: ProxyProReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🧹 Конвертер, дедупликатор и ГЕО-чекер прокси для антидетектов!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "tools")
    res = mediabuyer_module.process_proxies_pro(body.proxies, body.out_format, body.check_live)
    database.spend_credit(user["id"], "tools")
    return {"ok": True, **res, "me": _build_me_payload(user)}


@app.get("/api/mb/geo-pulse")
def api_mb_geo_pulse(geo: str = "BR"):
    """🌎 ГЕО-Пульт Медиабаера (живое время, прайм-тайм, CPM/CPC, табу)."""
    return {
        "ok": True,
        "pulse": mediabuyer_module.get_geo_pulse(geo),
        "all_geos": [{"code": k, "name": v["name"]} for k, v in mediabuyer_module.GEO_DATABASE.items()],
    }


class NamingUtmReq(BaseModel):
    base_url: str = "https://your-tracker.com/click"
    source: str = "facebook"
    tracker: str = "keitaro"
    geo: str = "BR"
    offer: str = "OFFER"
    angle: str = "HOOK1"
    buyer: str = "MB"
    creative_id: str = "V1"


@app.post("/api/mb/naming-utm")
def api_mb_naming_utm(body: NamingUtmReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🏷️ Генератор Нейминга кампаний + PRO UTM/SubID Конструктор!"""
    user = _resolve_user(request, x_tg_init_data)
    res = mediabuyer_module.build_naming_and_utm(
        body.base_url, body.source, body.tracker, body.geo, body.offer, body.angle, body.buyer, body.creative_id
    )
    return {"ok": True, **res}


# ==============================================================================
# APEX MEDIA BUYER OS v7.0 — 7 НОВЫХ API + АВТО-ПУБЛИКАТОР ОБНОВЛЕНИЙ
# ==============================================================================

class AngleMatrixReq(BaseModel):
    offer: str
    geo: str = "Россия / RU"


@app.post("/api/v7/angles")
def api_v7_angles(body: AngleMatrixReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🧠 ИИ-Шпион Углов и Офферов (5 боевых маркетинговых углов)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер/продукт")
    res = mediabuyer_module.generate_angle_matrix(body.offer.strip(), body.geo)
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🧠 5 углов: {body.offer[:28]}", body.geo)
    return {"ok": True, **res, "me": _build_me_payload(user)}


@app.post("/api/v7/banner")
def api_v7_banner(
    request: Request,
    file: UploadFile = File(...),
    headline: str = Form("ХИТ СЕЗОНА"),
    badge: str = Form("-50%"),
    cta: str = Form("ЗАБРАТЬ СО СКИДКОЙ →"),
    style: str = Form("neon"),
    ratio: str = Form("1:1"),
    x_tg_init_data: str | None = Header(default=None),
):
    """🎨 Product Banner Studio — рекламный баннер с фото товара за 0.5 сек."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    raw = file.file.read()
    img_bytes, md5 = mediabuyer_module.build_product_banner(raw, headline, badge, cta, style, ratio)
    op = temp_path(f"v7_banner_{uuid.uuid4().hex[:8]}.jpg")
    Path(op).write_bytes(img_bytes)
    dl_url = _register_download(op, f"banner_{style}_{md5}.jpg", "image/jpeg")
    b64 = base64.b64encode(img_bytes).decode("utf-8")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🎨 Баннер: {headline[:26]}", f"{style} • {ratio} • MD5 {md5}", dl_url)
    return {"ok": True, "image_data_url": f"data:image/jpeg;base64,{b64}", "download_url": dl_url, "md5": md5, "me": _build_me_payload(user)}


class AbStatReq(BaseModel):
    clicks_a: int = 400
    leads_a: int = 12
    clicks_b: int = 420
    leads_b: int = 21


@app.post("/api/v7/ab-stat")
def api_v7_ab_stat(body: AbStatReq):
    """📊 Калькулятор A/B Стат-Значимости (Z-Test, p-value, confidence)."""
    return {"ok": True, **mediabuyer_module.calc_ab_significance(body.clicks_a, body.leads_a, body.clicks_b, body.leads_b)}


class ScalePlanReq(BaseModel):
    start_budget: float = 50.0
    target_budget: float = 1000.0
    step_pct: float = 25.0
    expected_roi: float = 35.0
    days: int = 14


@app.post("/api/v7/scale-plan")
def api_v7_scale_plan(body: ScalePlanReq):
    """📅 План масштабирования бюджета на 14 дней."""
    return {"ok": True, **mediabuyer_module.build_scaling_roadmap(body.start_budget, body.target_budget, body.step_pct, body.expected_roi, body.days)}


@app.post("/api/v7/video-bar")
def api_v7_video_bar(
    request: Request,
    file: UploadFile = File(...),
    top_text: str = Form("🔥 СМОТРИ ДО КОНЦА"),
    bottom_text: str = Form("👇 СКИДКА -50% ПО ССЫЛКЕ"),
    brand_tag: str = Form(""),
    x_tg_init_data: str | None = Header(default=None),
):
    """🎬 Видео-Брендирование: вшивает верхний хук + нижний CTA-бар в видео."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    if len(raw) > 30 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Видео больше 30 МБ")
    out_mp4, stats = mediabuyer_module.stamp_video_cta_bar(raw, top_text, bottom_text, brand_tag)
    dl_url = _register_download(out_mp4, f"cta_bar_{stats['md5']}.mp4", "video/mp4")
    database.spend_credit(user["id"], "video")
    database.log_project(user["id"], "video", "🎬 Видео с CTA-баром", f"{stats['duration']}с • MD5 {stats['md5']}", dl_url)
    return {"ok": True, "video_url": dl_url, "stats": stats, "me": _build_me_payload(user)}


@app.post("/api/v7/brand-dna")
def api_v7_brand_dna(
    request: Request,
    file: UploadFile = File(...),
    x_tg_init_data: str | None = Header(default=None),
):
    """🔎 Brand DNA: экстрактор 5 HEX-цветов и CSS-градиентов из креатива."""
    user = _resolve_user(request, x_tg_init_data)
    raw = file.file.read()
    return {"ok": True, **mediabuyer_module.extract_brand_dna(raw)}


@app.get("/api/v7/checklist")
def api_v7_checklist(source: str = "facebook"):
    """🧪 Pre-Launch Чек-лист запуска под выбранный источник."""
    return {"ok": True, **mediabuyer_module.get_prelaunch_checklist(source)}


# ---------- АВТО-ПУБЛИКАТОР ОБНОВЛЕНИЙ (АДМИН API) ----------

@app.get("/api/admin/release/status")
def api_admin_release_status(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if not database.is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="Только для администратора")
    rel = release_manager.get_latest_release()
    ver = str(rel.get("version") or "7.0")
    return {
        "ok": True,
        "version": ver,
        "title": rel.get("title", ""),
        "auto_publish": release_manager.is_auto_publish_enabled(),
        "is_published": database.is_release_published(ver),
        "history": database.list_published_releases(8),
        "preview": release_manager.format_release_html(rel),
    }


class ReleaseToggleReq(BaseModel):
    enabled: bool


@app.post("/api/admin/release/toggle")
def api_admin_release_toggle(body: ReleaseToggleReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if not database.is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="Только для администратора")
    release_manager.set_auto_publish_enabled(body.enabled)
    return {"ok": True, "auto_publish": body.enabled}


class ReleaseDraftReq(BaseModel):
    version: str = "7.1"
    notes: str


@app.post("/api/admin/release/ai-draft")
def api_admin_release_draft(body: ReleaseDraftReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if not database.is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="Только для администратора")
    post = release_manager.generate_release_post_ai(body.version, body.notes)
    return {"ok": True, "post": post}


class ReleasePublishReq(BaseModel):
    version: str = ""
    custom_html: str = ""
    send_channel: bool = True
    send_users: bool = True
    force: bool = True


@app.post("/api/admin/release/publish")
def api_admin_release_publish(body: ReleasePublishReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if not database.is_user_admin(user["id"]):
        raise HTTPException(status_code=403, detail="Только для администратора")
    res = release_manager.publish_release(
        version=body.version.strip() or None,
        custom_html=body.custom_html.strip() or None,
        send_channel=body.send_channel,
        send_users=body.send_users,
        force=body.force,
    )
    return res


# ==============================================================================
# ИНТЕГРАЦИЯ С KEITARO PRO (ADMIN API v1 + S2S POSTBACK В TELEGRAM)
# ==============================================================================

def _get_live_public_base(request: Request) -> str:
    env_p = BASE_DIR / ".env"
    if env_p.exists():
        for ln in env_p.read_text(encoding="utf-8").splitlines():
            if ln.startswith("WEBAPP_URL="):
                u = ln.split("=", 1)[1].strip().rstrip("/")
                if u.startswith("https://"):
                    return u
    return str(request.base_url).rstrip("/")


def _require_keitaro_cfg(uid: int) -> dict:
    cfg = database.get_keitaro_config(uid)
    if not cfg or not cfg.get("base_url") or not cfg.get("api_key"):
        raise HTTPException(status_code=400, detail="Сначала подключи Keitaro (укажи URL и Admin API Key).")
    return cfg


@app.get("/api/keitaro/config")
def api_keitaro_get_config(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"]
    if uid == 0:
        return {"ok": True, "connected": False, "postback_url": "", "postbacks": []}
    token = database.ensure_keitaro_postback_token(uid)
    cfg = database.get_keitaro_config(uid) or {}
    raw_key = cfg.get("api_key") or ""
    masked = (raw_key[:4] + "••••" + raw_key[-4:]) if len(raw_key) > 8 else ("••••" if raw_key else "")
    pub_base = _get_live_public_base(request)
    return {
        "ok": True,
        "connected": bool(cfg.get("base_url") and raw_key),
        "base_url": cfg.get("base_url") or "",
        "api_key_masked": masked,
        "notify_leads": bool(cfg.get("notify_leads", True)),
        "postback_url": keitaro_module.build_postback_url(pub_base, token),
        "postbacks": database.list_keitaro_postbacks(uid, limit=20),
    }


class KeitaroConfigReq(BaseModel):
    base_url: str
    api_key: str = ""
    notify_leads: bool = True
    test_conn: bool = True


@app.post("/api/keitaro/config")
def api_keitaro_save_config(body: KeitaroConfigReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    uid = user["id"]
    if uid == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    prev = database.get_keitaro_config(uid) or {}
    key_to_use = body.api_key.strip() or prev.get("api_key", "")
    url_to_use = body.base_url.strip() or prev.get("base_url", "")
    if not url_to_use or not key_to_use:
        raise HTTPException(status_code=400, detail="Укажи URL Keitaro и Admin API Key")

    test_res = None
    if body.test_conn:
        try:
            test_res = keitaro_module.test_connection(url_to_use, key_to_use)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    saved = database.save_keitaro_config(uid, url_to_use, key_to_use, body.notify_leads)
    pub_base = _get_live_public_base(request)
    return {
        "ok": True,
        "connected": True,
        "base_url": saved["base_url"],
        "postback_url": keitaro_module.build_postback_url(pub_base, saved["postback_token"]),
        "test": test_res,
    }


class KeitaroReportReq(BaseModel):
    interval: str = "today"  # today | yesterday | 7d | 30d
    group_by: str = "campaign"  # campaign | country | offer | stream | sub_id_1


@app.post("/api/keitaro/report")
def api_keitaro_report(body: KeitaroReportReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    cfg = _require_keitaro_cfg(user["id"])
    try:
        rep = keitaro_module.get_report(cfg["base_url"], cfg["api_key"], body.interval, body.group_by)
        return {"ok": True, **rep}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/keitaro/campaigns")
def api_keitaro_campaigns(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    cfg = _require_keitaro_cfg(user["id"])
    try:
        camps = keitaro_module.get_campaigns(cfg["base_url"], cfg["api_key"])
        return {"ok": True, "campaigns": camps}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


class KeitaroToggleReq(BaseModel):
    campaign_id: int
    state: str  # active | disabled


@app.post("/api/keitaro/campaign/toggle")
def api_keitaro_toggle(body: KeitaroToggleReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    cfg = _require_keitaro_cfg(user["id"])
    try:
        res = keitaro_module.toggle_campaign_state(cfg["base_url"], cfg["api_key"], body.campaign_id, body.state)
        return {"ok": True, "campaign": res}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/keitaro/assets")
def api_keitaro_assets(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    cfg = _require_keitaro_cfg(user["id"])
    try:
        domains = keitaro_module.get_domains(cfg["base_url"], cfg["api_key"])
        offers = keitaro_module.get_offers(cfg["base_url"], cfg["api_key"])
        return {"ok": True, "domains": domains, "offers": offers}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/keitaro/import-tracker")
def api_keitaro_import_tracker(body: KeitaroReportReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """Импортирует активные кампании с кликами/спендом из Keitaro в локальный Профит-Трекер."""
    user = _resolve_user(request, x_tg_init_data)
    cfg = _require_keitaro_cfg(user["id"])
    try:
        rep = keitaro_module.get_report(cfg["base_url"], cfg["api_key"], body.interval, "campaign")
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    imported = 0
    for row in rep["rows"][:15]:
        if row["clicks"] <= 0 and row["cost"] <= 0 and row["revenue"] <= 0:
            continue
        cnt = max(1, row["sales"] or row["leads"])
        payout_avg = round(row["revenue"] / cnt, 2) if row["revenue"] > 0 else 0.0
        database.add_campaign(
            user["id"],
            f"[KT] {row['name'][:50]}",
            "ALL",
            "Keitaro",
            row["cost"],
            row["sales"] or row["leads"],
            payout_avg,
            0.0,
            0.0,
            f"Импорт Keitaro ({body.interval})",
        )
        imported += 1
    return {"ok": True, "imported": imported}


@app.api_route("/api/keitaro/postback/{token}", methods=["GET", "POST"])
def api_keitaro_postback(
    token: str,
    request: Request,
    subid: str = "",
    status: str = "lead",
    payout: str = "0",
    currency: str = "USD",
    campaign: str = "",
    offer: str = "",
    country: str = "",
):
    """Живой S2S Postback приёмник Keitaro -> мгновенный пуш о лиде/апруве в Telegram!"""
    cfg = database.get_keitaro_config_by_token(token)
    if not cfg:
        raise HTTPException(status_code=404, detail="Неверный Postback token")
    try:
        pay_val = float(str(payout).replace(",", ".") or 0.0)
    except Exception:
        pay_val = 0.0
    st_low = (status or "lead").strip().lower()
    pid = database.log_keitaro_postback(
        cfg["user_id"], subid or "—", st_low, pay_val, currency or "USD", campaign, offer, country
    )

    if cfg.get("notify_leads", True):
        ico = "💰" if st_low in ("sale", "approve", "approved", "confirmed", "dep", "deposit") else ("❌" if st_low in ("rejected", "trash", "cancel") else "🔔")
        st_title = "НОВЫЙ АПРУВ / SALE!" if ico == "💰" else ("ОТКЛОНЕНИЕ / TRASH" if ico == "❌" else "НОВЫЙ ЛИД (HOLD)")
        try:
            bot.send_message(
                cfg["user_id"],
                f"{ico} <b>Keitaro S2S: {st_title}</b>\n\n"
                f"💵 Выплата: <b>{pay_val:.2f} {currency or 'USD'}</b>\n"
                f"🎯 Кампания: <b>{campaign or '—'}</b>\n"
                f"📦 Оффер: {offer or '—'} • 🌎 ГЕО: <b>{country or '—'}</b>\n"
                f"🔑 SubID: <code>{subid or '—'}</code> | Статус: <code>{st_low}</code>",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning("Failed sending Keitaro postback TG alert: %s", e)

    return {"ok": True, "id": pid, "status": st_low, "payout": pay_val}


# ---------- v8.0 AUTOPILOT & SCALE API ----------

class KeitaroGuardReq(BaseModel):
    enabled: bool = True
    max_spend_zero_leads: float = 50.0
    min_roi_alert: float = -30.0
    check_domains: bool = True
    daily_digest: bool = True


@app.get("/api/keitaro/guard")
def api_keitaro_guard_get(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    return {"ok": True, "guard": database.get_keitaro_guard(user["id"])}


@app.post("/api/keitaro/guard")
def api_keitaro_guard_save(body: KeitaroGuardReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    g = database.save_keitaro_guard(
        user["id"],
        body.enabled,
        max(1.0, body.max_spend_zero_leads),
        body.min_roi_alert,
        body.check_domains,
        body.daily_digest,
    )
    return {"ok": True, "guard": g}


@app.post("/api/keitaro/guard/check-now")
def api_keitaro_guard_check_now(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    res = autopilot_module.run_keitaro_guard_cycle(force_user_id=user["id"])
    return {"ok": True, **res}


@app.post("/api/v8/hook-splitter")
def api_v8_hook_splitter(
    request: Request,
    file: UploadFile = File(...),
    hook1: str = Form("🔥 СТОП! НЕ ЛИСТАЙ — СМОТРИ ЭТО"),
    hook2: str = Form("⚡ 97% ЛЮДЕЙ ДОПУСКАЮТ ЭТУ ОШИБКУ"),
    hook3: str = Form("💰 КАК СЭКОНОМИТЬ В 2 РАЗА СЕГОДНЯ"),
    x_tg_init_data: str | None = Header(default=None),
):
    """⚡ Хук-Сплиттер 3×1: 1 видео + 3 хука -> ZIP из 3 уникальных сплит-тест MP4!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    raw = file.file.read()
    if len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Видео больше 25 МБ")
    try:
        zip_path, meta = mediabuyer_module.build_hook_splitter_zip(raw, [hook1, hook2, hook3])
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка рендера видео: {e}")
    dl_url = _register_download(zip_path, "MetaBreaker_HookSplitter_3x1.zip", "application/zip")
    database.spend_credit(user["id"], "video")
    database.log_project(user["id"], "video", "⚡ Хук-Сплиттер 3×1", f"3 уникальных MP4 ({meta['size_mb']} МБ)", dl_url)
    return {"ok": True, "download_url": dl_url, **meta, "me": _build_me_payload(user)}


class TgAdsReq(BaseModel):
    topic: str
    geo: str = "RU"


@app.post("/api/v8/tg-ads")
def api_v8_tg_ads(body: TgAdsReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """✈️ Генератор 10 объявлений для Telegram Ads (строго <=160 символов) + тематики каналов!"""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.topic.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер, канал или бота")
    res = mediabuyer_module.generate_tg_ads_pack(body.topic.strip(), body.geo.strip() or "RU")
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"✈️ TG Ads ({body.geo}): {body.topic[:28]}", f"{len(res['ads'])} объявлений ≤160 симв.")
    return {"ok": True, **res, "me": _build_me_payload(user)}


class FlexCardReq(BaseModel):
    title: str = "PROFIT REPORT"
    metric: str = "+$1,420"
    subtitle: str = "ROI +118% • ГЕО DE • MetaBreaker OS"
    stats: str = "🎯 Лидов: 42 | Апрув 64%\n🛡️ Проверено Auto-Guard 24/7\n🚀 Связка готова к скейлу"
    theme: str = "neon"  # neon | profit | fire | gold


@app.post("/api/v8/flex-card")
def api_v8_flex_card(body: FlexCardReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🖼️ Виральная PNG-карточка «Поделиться результатом» (1080×1080) с брендингом @MetaBreakerAI!"""
    user = _resolve_user(request, x_tg_init_data)
    lines = [x.strip() for x in (body.stats or "").splitlines() if x.strip()][:4]
    raw_png, md5 = mediabuyer_module.build_viral_flex_card(
        body.title, body.metric, body.subtitle, lines, body.theme
    )
    fp = temp_path(f"wa_flex_{md5}.png")
    Path(fp).write_bytes(raw_png)
    dl_url = _register_download(fp, f"MetaBreaker_Flex_{md5}.png", "image/png")
    b64 = base64.b64encode(raw_png).decode("utf-8")
    return {"ok": True, "image_data_url": f"data:image/png;base64,{b64}", "download_url": dl_url, "md5": md5}


@app.get("/api/team")
def api_team_get(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    return {"ok": True, "team": database.get_user_team(user["id"])}


class TeamNameReq(BaseModel):
    name: str


@app.post("/api/team/create")
def api_team_create(body: TeamNameReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Введи название команды")
    team = database.create_team(user["id"], body.name.strip())
    return {"ok": True, "team": team}


class TeamJoinReq(BaseModel):
    invite_code: str


@app.post("/api/team/join")
def api_team_join(body: TeamJoinReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    ok, msg = database.join_team_by_code(user["id"], body.invite_code)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg, "team": database.get_user_team(user["id"])}


@app.post("/api/team/leave")
def api_team_leave(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    database.leave_team(user["id"])
    return {"ok": True}


class TeamAssetReq(BaseModel):
    title: str
    note: str = ""
    download_url: str = ""


@app.post("/api/team/share-asset")
def api_team_share_asset(body: TeamAssetReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="Укажи название связки/крео")
    ok = database.add_team_asset(
        user["id"], user.get("first_name") or "Баер", body.title.strip(), body.note.strip(), body.download_url.strip()
    )
    if not ok:
        raise HTTPException(status_code=400, detail="Сначала создай команду или вступи по инвайт-коду")
    return {"ok": True, "team": database.get_user_team(user["id"])}


class NudgeToggleReq(BaseModel):
    enabled: bool


@app.get("/api/admin/nudge")
def api_admin_nudge_get(request: Request, x_tg_init_data: str | None = Header(default=None)):
    _require_admin(request, x_tg_init_data)
    return {"ok": True, "enabled": database.get_setting("auto_pro_nudge", "1") == "1"}


@app.post("/api/admin/nudge")
def api_admin_nudge_set(body: NudgeToggleReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    _require_admin(request, x_tg_init_data)
    database.set_setting("auto_pro_nudge", "1" if body.enabled else "0")
    return {"ok": True, "enabled": body.enabled}


# ---------- v9.0 «APEX EMPIRE» API (10 НОВЫХ ДВИЖКОВ) ----------

@app.post("/api/v9/native-ugc")
def api_v9_native_ugc(
    request: Request,
    kind: str = Form("notes"),
    title: str = Form("Мой чек-лист на 2026:"),
    body: str = Form("Перестать сливать бюджет\nПодключить MetaBreaker OS\nВыйти на ROI +120%"),
    file1: UploadFile | None = File(default=None),
    file2: UploadFile | None = File(default=None),
    x_tg_init_data: str | None = Header(default=None),
):
    """🎭 Нативные UGC-крео: iPhone Notes, До/После, Сторис-Опросник, iOS 18 Lockscreen."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    b1 = file1.file.read() if file1 else None
    b2 = file2.file.read() if file2 else None
    raw, md5 = empire_module.build_native_ugc_creative(kind, title, body, b1, b2)
    fp = temp_path(f"wa_ugc_{kind}_{md5}.jpg")
    Path(fp).write_bytes(raw)
    dl_url = _register_download(fp, f"MetaBreaker_UGC_{kind}_{md5}.jpg", "image/jpeg")
    b64 = base64.b64encode(raw).decode("utf-8")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🎭 UGC ({kind}): {title[:26]}", f"MD5 {md5}", dl_url)
    return {"ok": True, "image_data_url": f"data:image/jpeg;base64,{b64}", "download_url": dl_url, "md5": md5, "me": _build_me_payload(user)}


class MultiVoiceReq(BaseModel):
    script: str
    geos: str = "DE,ES,PL"
    gender: str = "female"


@app.post("/api/v9/multigeo-voice")
def api_v9_multigeo_voice(body: MultiVoiceReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🎙️ Мульти-ГЕО Озвучка + SRT субтитры (до 5 стран в 1 ZIP)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.script.strip():
        raise HTTPException(status_code=400, detail="Введи текст озвучки")
    geo_list = [g.strip().upper() for g in body.geos.split(",") if g.strip()]
    zp, meta = empire_module.build_multigeo_voiceover_zip(body.script.strip(), geo_list, body.gender)
    dl_url = _register_download(zp, "MetaBreaker_MultiGEO_Voice_SRT.zip", "application/zip")
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🎙️ Мульти-Озвучка ({body.geos})", f"{meta['count']} стран MP3+SRT", dl_url)
    return {"ok": True, "download_url": dl_url, **meta, "me": _build_me_payload(user)}


class WhitepageV2Req(BaseModel):
    niche: str
    geo: str = "US"
    brand: str = ""


@app.post("/api/v9/whitepage-v2")
def api_v9_whitepage_v2(body: WhitepageV2Req, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🌐 White Page 2.0: полноценный 4-страничный ZIP со статьями и Cookie Banner."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    if not body.niche.strip():
        raise HTTPException(status_code=400, detail="Укажи нишу для White Page 2.0")
    zp, meta = empire_module.build_whitepage_v2_zip(body.niche.strip(), body.geo.strip() or "US", body.brand.strip())
    dl_url = _register_download(zp, f"WhitePageV2_{meta['geo']}.zip", "application/zip")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🌐 WhitePage 2.0 ({meta['geo']})", meta["brand"], dl_url)
    return {"ok": True, "download_url": dl_url, **meta, "me": _build_me_payload(user)}


class SpyNavReq(BaseModel):
    offer: str
    geo: str = "DE"


@app.post("/api/v9/spy-nav")
def api_v9_spy_nav(body: SpyNavReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🕵️‍♂️ Spy-Навигатор (Meta Ad Library + TikTok + Google + 3 контр-хука от ИИ)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер/нишу")
    res = empire_module.build_spy_navigator(body.offer.strip(), body.geo.strip() or "DE")
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🕵️‍♂️ Spy-Навигатор ({res['geo']})", body.offer[:40])
    return {"ok": True, **res, "me": _build_me_payload(user)}


class FanPageReq(BaseModel):
    niche: str
    geo: str = "RU"


@app.post("/api/v9/fanpage-pack")
def api_v9_fanpage_pack(body: FanPageReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """⚡ Генератор Facebook Fan Page Пака (Ава + Обложка FLUX + 5 постов в ZIP)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    if not body.niche.strip():
        raise HTTPException(status_code=400, detail="Укажи нишу/оффер")
    zp, meta = empire_module.build_fanpage_pack_zip(body.niche.strip(), body.geo.strip() or "RU")
    dl_url = _register_download(zp, "MetaBreaker_FanPage_Pack.zip", "application/zip")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"⚡ FP Пак: {meta['fp_name'][:28]}", f"Ава + Обложка + 5 постов", dl_url)
    return {"ok": True, "download_url": dl_url, **meta, "me": _build_me_payload(user)}


@app.get("/api/v9/monitors")
def api_v9_monitors_list(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    return {"ok": True, "monitors": database.list_domain_monitors(user["id"])}


class DomMonAddReq(BaseModel):
    url: str


@app.post("/api/v9/monitors")
def api_v9_monitors_add(body: DomMonAddReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    try:
        clean = empire_module._assert_public_url(body.url)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    ok, msg = database.add_domain_monitor(user["id"], clean)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {"ok": True, "message": msg, "monitors": database.list_domain_monitors(user["id"])}


@app.delete("/api/v9/monitors/{mid}")
def api_v9_monitors_del(mid: int, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    database.delete_domain_monitor(user["id"], mid)
    return {"ok": True, "monitors": database.list_domain_monitors(user["id"])}


@app.post("/api/v9/monitors/check-now")
def api_v9_monitors_check_now(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    res = autopilot_module.run_domain_monitor_cycle(force_user_id=user["id"])
    return {"ok": True, **res, "monitors": database.list_domain_monitors(user["id"])}


class KtCheckReq(BaseModel):
    domain: str


@app.post("/api/v9/kt-check")
def api_v9_kt_check(body: KtCheckReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🛡️ Мгновенная проверка домена на КТ (Google Safe Browsing + MetaMask + Cloudflare)."""
    _resolve_user(request, x_tg_init_data)
    dom = (body.domain or "").strip()
    if not dom:
        raise HTTPException(status_code=400, detail="Введи домен для проверки на КТ")
    try:
        kt = empire_module.check_domain_kt(dom)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка проверки: {e}")
    return {"ok": True, "kt": kt}


@app.get("/api/v9/servers")
def api_v9_servers_list(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    return {"ok": True, "servers": database.list_server_monitors(user["id"])}


class ServerMonAddReq(BaseModel):
    host: str
    port: int = 443
    label: str = ""


@app.post("/api/v9/servers")
def api_v9_servers_add(body: ServerMonAddReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    raw_host = (body.host or "").strip()
    port_val = int(body.port or 443)
    if ":" in raw_host and raw_host.count(":") == 1:
        h_part, p_part = raw_host.split(":", 1)
        raw_host = h_part.strip()
        if p_part.strip().isdigit():
            port_val = int(p_part.strip())
    # Проверим сразу валидность/публичность IP
    try:
        chk = empire_module.check_server_port(raw_host, port_val, timeout=3.5)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    ok, msg = database.add_server_monitor(user["id"], raw_host, port_val, body.label)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    # Сохраним сразу первый результат проверки
    srvs = database.list_server_monitors(user["id"])
    for s in srvs:
        if s["host"].lower() == raw_host.lower() and int(s["port"]) == port_val:
            database.update_server_monitor_state(s["id"], chk["status"], chk["ping_ms"])
            break
    return {"ok": True, "message": msg, "servers": database.list_server_monitors(user["id"])}


@app.delete("/api/v9/servers/{sid}")
def api_v9_servers_del(sid: int, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    database.delete_server_monitor(user["id"], sid)
    return {"ok": True, "servers": database.list_server_monitors(user["id"])}


@app.post("/api/v9/servers/check-now")
def api_v9_servers_check_now(request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    res = autopilot_module.run_server_monitor_cycle(force_user_id=user["id"])
    return {"ok": True, **res, "servers": database.list_server_monitors(user["id"])}


class BreakEvenReq(BaseModel):
    payout: float = 35.0
    cr_pct: float = 3.0
    cpc_center: float = 0.25
    approve_center: float = 50.0


@app.post("/api/v9/breakeven")
def api_v9_breakeven(body: BreakEvenReq):
    """📊 Тепловая матрица Безубыточности (Апрув × CPC)."""
    return {"ok": True, **empire_module.calc_breakeven_matrix(body.payout, body.cr_pct, body.cpc_center, body.approve_center)}


class QuizFunnelReq(BaseModel):
    offer: str
    geo: str = "RU"


@app.post("/api/v9/quiz-funnel")
def api_v9_quiz_funnel(body: QuizFunnelReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🎣 БОНУС #1: Генератор продающих квиз-воронок + готовый HTML-файл."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.offer.strip():
        raise HTTPException(status_code=400, detail="Укажи оффер")
    res = empire_module.generate_quiz_funnel(body.offer.strip(), body.geo.strip() or "RU")
    dl_url = _register_download(res["html_path"], "MetaBreaker_Quiz_Funnel.html", "text/html")
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🎣 Квиз-Воронка: {body.offer[:26]}", res["title"][:60], dl_url)
    return {"ok": True, "download_url": dl_url, "title": res["title"], "subtitle": res["subtitle"], "bonus": res["bonus"], "questions": res["questions"], "me": _build_me_payload(user)}


class FatigueReq(BaseModel):
    frequency: float = 2.4
    ctr_start: float = 2.6
    ctr_now: float = 1.5
    cpm_start: float = 9.0
    cpm_now: float = 14.5
    days_running: int = 7


@app.post("/api/v9/ad-fatigue")
def api_v9_ad_fatigue(body: FatigueReq):
    """🔥 БОНУС #2: Детектор усталости креатива (Ad Fatigue 0-100% + План рефреша)."""
    return {"ok": True, **empire_module.analyze_ad_fatigue(body.frequency, body.ctr_start, body.ctr_now, body.cpm_start, body.cpm_now, body.days_running)}


@app.get("/api/v9/partner")
def api_v9_partner_get(request: Request, x_tg_init_data: str | None = Header(default=None)):
    """Партнёрская программа (25% ревшара, вывод в USDT / TON / Stars)."""
    user = _resolve_user(request, x_tg_init_data)
    return {"ok": True, **database.get_partner_stats(user["id"], ton_usd_rate=_get_ton_usd_rate())}


class PartnerRedeemReq(BaseModel):
    reward_key: str


@app.post("/api/v9/partner/redeem")
def api_v9_partner_redeem(body: PartnerRedeemReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    ok, msg = database.partner_redeem_reward(user["id"], body.reward_key)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    return {
        "ok": True,
        "message": msg,
        "partner": database.get_partner_stats(user["id"], ton_usd_rate=_get_ton_usd_rate()),
        "me": _build_me_payload(user),
    }


class PartnerPayoutReq(BaseModel):
    target: str
    currency: str = "USDT"  # USDT | TON | STARS


@app.post("/api/v9/partner/payout")
def api_v9_partner_payout(body: PartnerPayoutReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    rate = _get_ton_usd_rate()
    ok, msg, amt, cur, amt_text = database.partner_request_payout(
        user["id"], body.target, body.currency, ton_usd_rate=rate
    )
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    try:
        bot.send_message(
            ADMIN_ID,
            f"💸 <b>ЗАЯВКА НА ВЫВОД ПАРТНЁРКИ ({cur})</b>\n\n"
            f"👤 Партнёр: @{user.get('username') or user['id']} (ID <code>{user['id']}</code>)\n"
            f"💱 Валюта: <b>{cur}</b>\n"
            f"💰 К выплате: <b>{amt_text}</b> (списано {amt} Stars)\n"
            f"🎯 Реквизиты: <code>{body.target}</code>",
            parse_mode="HTML",
        )
    except Exception:
        pass
    return {
        "ok": True,
        "message": msg,
        "partner": database.get_partner_stats(user["id"], ton_usd_rate=rate),
    }


# ---------- v10.0 «TITANIUM NEURAL GLASS» — 5 НОВЫХ API ----------

class FullLandingReq(BaseModel):
    product: str
    price_new: str = "$29"
    price_old: str = "$59"
    geo: str = "RU"
    offer_url: str = "https://your-offer-link.com"


@app.post("/api/v10/full-landing")
def api_v10_full_landing(body: FullLandingReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """⚡ One-Click Полный Продающий Лендинг (HTML + Таймер + Отзывы + Форма + UTM)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    if not body.product.strip():
        raise HTTPException(status_code=400, detail="Укажи название продукта")
    res = empire_module.build_full_landing_html(body.product.strip(), body.price_new, body.price_old, body.geo, body.offer_url)
    dl_url = _register_download(res["html_path"], "MetaBreaker_Full_Landing.html", "text/html")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"⚡ Лендинг: {body.product[:26]}", res["h1"][:60], dl_url)
    return {"ok": True, "download_url": dl_url, "h1": res["h1"], "badge": res["badge"], "benefits": res["benefits"], "me": _build_me_payload(user)}


class Headline10xReq(BaseModel):
    headline: str
    geo: str = "RU"


@app.post("/api/v10/headline-10x")
def api_v10_headline_10x(body: Headline10xReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🧠 ИИ-Усилитель заголовков (1 заголовок -> 10 вариантов с CTR-скором)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.headline.strip():
        raise HTTPException(status_code=400, detail="Введи исходный заголовок")
    res = empire_module.boost_headline_10x(body.headline.strip(), body.geo.strip() or "RU")
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🧠 10x Заголовки ({body.geo})", body.headline[:50])
    return {"ok": True, **res, "me": _build_me_payload(user)}


class CapcutOverlayReq(BaseModel):
    text: str


@app.post("/api/v10/capcut-overlays")
def api_v10_capcut_overlays(body: CapcutOverlayReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🎬 5 прозрачных PNG хук-плашек для CapCut / TikTok / Reels в ZIP."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "creative")
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="Введи текст хук-плашки")
    zp, meta = empire_module.build_capcut_hook_overlays_zip(body.text.strip())
    dl_url = _register_download(zp, "MetaBreaker_CapCut_Overlays_5x.zip", "application/zip")
    database.spend_credit(user["id"], "creative")
    database.log_project(user["id"], "creative", f"🎬 CapCut Плашки ×5", meta["text"][:40], dl_url)
    return {"ok": True, "download_url": dl_url, **meta, "me": _build_me_payload(user)}


class CurrencyReq(BaseModel):
    amount: float = 1000.0
    from_cur: str = "USD"
    fee_pct: float = 3.0


@app.post("/api/v10/currency")
def api_v10_currency(body: CurrencyReq):
    """💳 Мульти-валютный конвертер выплат арбитражника (живые курсы + комиссия)."""
    return {"ok": True, **empire_module.convert_arbitrage_currency(body.amount, body.from_cur, body.fee_pct)}


class ReelsSeoReq(BaseModel):
    topic: str
    geo: str = "RU"


@app.post("/api/v10/reels-seo")
def api_v10_reels_seo(body: ReelsSeoReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🎯 SEO & Хэштег-бустер для Reels / TikTok / Shorts + 3 первых коммента."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "ai")
    if not body.topic.strip():
        raise HTTPException(status_code=400, detail="Укажи тему ролика")
    res = empire_module.generate_reels_seo_pack(body.topic.strip(), body.geo.strip() or "RU")
    database.spend_credit(user["id"], "ai")
    database.log_project(user["id"], "ai", f"🎯 Reels SEO ({body.geo})", body.topic[:40])
    return {"ok": True, **res, "me": _build_me_payload(user)}


class CpaChatParseReq(BaseModel):
    query: str = ""
    category: str = "all"
    entity_filter: str = "both"  # "both" | "chats" | "channels"
    only_flood: bool = True
    min_members: int = 30
    min_online: int = 0
    max_results: int = 50


@app.post("/api/v10/cpa-chats/parse")
def api_v10_cpa_chats_parse(body: CpaChatParseReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """💬📢 Отдельный платный VIP-модуль: Парсер живых Telegram чатов и каналов по CPA и MediaBuying."""
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram-бота @MetaBreakerAI.")
    if not database.has_cpa_parser_access(user["id"]):
        raise HTTPException(
            status_code=402,
            detail="🔒 Это отдельная платная VIP-функция! Активируй доступ «Парсер CPA-Чатов и Каналов» (350 ⭐ / 30 дн. или 990 ⭐ Навсегда).",
        )
    ef = (body.entity_filter or "both").strip().lower()
    if ef not in ("both", "chats", "channels"):
        ef = "both"
    res = cpa_chat_parser.parse_cpa_flood_chats(
        query=(body.query or "").strip(),
        category=(body.category or "all").strip(),
        only_flood=bool(body.only_flood),
        min_members=max(0, int(body.min_members)),
        min_online=max(0, int(body.min_online)),
        max_results=max(5, min(100, int(body.max_results))),
        snowball_depth=1,
        entity_filter=ef,
    )
    csv_url = _register_download(res["csv_path"], "MetaBreaker_CPA_Chats_Channels.csv", "text/csv")
    txt_url = _register_download(res["txt_path"], "MetaBreaker_CPA_Chats_Channels.txt", "text/plain")
    json_url = _register_download(res["json_path"], "MetaBreaker_CPA_Chats_Channels.json", "application/json")
    database.log_project(
        user["id"],
        "tools",
        f"💬📢 Парсер CPA ({res['chats_count']} чат. / {res['channels_count']} кан.)",
        body.query or body.category,
        csv_url,
    )
    return {
        "ok": True,
        "elapsed_sec": res["elapsed_sec"],
        "checked_total": res["checked_total"],
        "rejected_non_chats": res["rejected_non_chats"],
        "found_count": res["found_count"],
        "chats_count": res["chats_count"],
        "channels_count": res["channels_count"],
        "entity_filter": ef,
        "chats": res["chats"],
        "csv_url": csv_url,
        "txt_url": txt_url,
        "json_url": json_url,
        "me": _build_me_payload(user),
    }


@app.get("/api/v10/cpa-chats/my-license")
def api_v10_cpa_chats_my_license(request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🔑 Возвращает персональный Ed25519-ключ пользователя и ссылку на Setup (.exe)."""
    user = _resolve_user(request, x_tg_init_data)
    if user["id"] == 0:
        raise HTTPException(status_code=401, detail="Открой Mini App через Telegram.")
    if not database.has_cpa_parser_access(user["id"]):
        raise HTTPException(status_code=402, detail="Нет активной VIP-лицензии Парсера CPA-Чатов.")
    lic = database.get_user_latest_license(user["id"])
    if not lic:
        is_adm = database.is_user_admin(user["id"])
        st = database.get_cpa_parser_status(user["id"])
        days = 0 if (is_adm or st.get("is_lifetime")) else 30
        lic = license_issuer.issue_license(user["id"], days=days, tier="ADMIN" if is_adm else None, save_to_db=True)
    setup_path = license_issuer.get_setup_exe_path()
    setup_url = _register_download(str(setup_path), "CPA_Flood_Chat_Parser_Setup.exe", "application/octet-stream") if setup_path else ""
    return {
        "ok": True,
        "kid": lic["kid"],
        "tier": lic["tier"],
        "expires_label": lic["expires_label"],
        "key": lic["key"],
        "setup_url": setup_url,
    }


class LicenseVerifyReq(BaseModel):
    kid: str
    hwid: str = ""


@app.post("/api/license/verify")
def api_license_verify_online(body: LicenseVerifyReq):
    """Опциональная онлайн-проверка отзыва (revoked) и HWID-привязки."""
    ok, msg = database.check_license_online_db(body.kid, body.hwid)
    return {"ok": ok, "message": msg}


class IphoneLiveVideoReq(BaseModel):
    mode: str = "push_rain"  # push_rain | live_chat | balance_surge
    data: str = ""


@app.post("/api/v10/iphone-video")
def api_v10_iphone_video(body: IphoneLiveVideoReq, request: Request, x_tg_init_data: str | None = Header(default=None)):
    """🎬 Генератор анимированных скринкастов iPhone 16 Pro / iOS 18 MP4 со звуком (9:16)."""
    user = _resolve_user(request, x_tg_init_data)
    _ensure_credits(user["id"], "video")
    mid = random.randint(100000, 999999)
    try:
        res = iphone_video_gen.generate_iphone_live_video(body.mode, body.data, mid)
        dl_url = _register_download(res["path"], f"MetaBreaker_iPhone_{body.mode}_{res['md5']}.mp4", "video/mp4")
        database.spend_credit(user["id"], "video")
        database.log_project(user["id"], "video", f"🎬 iPhone Live ({body.mode})", (body.data or body.mode)[:60], dl_url)
        return {
            "ok": True,
            "video_url": dl_url,
            "duration": res["duration"],
            "md5": res["md5"],
            "size_mb": res["size_mb"],
            "me": _build_me_payload(user),
        }
    except Exception as e:
        logger.exception("api_v10_iphone_video error: %s", e)
        raise HTTPException(status_code=400, detail=f"Ошибка рендера iPhone-видео: {e}")


@app.get("/api/download/{file_id}")
async def api_download(file_id: str):
    item = DOWNLOAD_REGISTRY.get(file_id)
    if not item or not os.path.exists(item[0]):
        raise HTTPException(status_code=404, detail="Файл не найден или устарел")
    return FileResponse(item[0], filename=item[1], media_type=item[2])


@app.get("/api/preview/{file_id}")
async def api_preview(file_id: str):
    item = DOWNLOAD_REGISTRY.get(file_id)
    if not item or not os.path.exists(item[0]):
        raise HTTPException(status_code=404, detail="Превью не найдено или устарело")
    if "html" in (item[2] or "").lower() or (item[1] or "").lower().endswith(".html"):
        return HTMLResponse(Path(item[0]).read_text(encoding="utf-8", errors="ignore"))
    return FileResponse(item[0], media_type=item[2])


app.mount("/static", StaticFiles(directory=str(WEBAPP_DIR)), name="static")

if __name__ == "__main__":
    logger.info("🌐 MetaBreaker AI Mini App Server 10.0 (TITANIUM NEURAL GLASS) запускается на http://0.0.0.0:%d", WEBAPP_PORT)
    uvicorn.run(app, host="0.0.0.0", port=WEBAPP_PORT, log_level="info", timeout_keep_alive=2)
