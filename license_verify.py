"""
Клиентский модуль криптографической проверки лицензий CPA Flood Chat Parser PRO.
Использует ТОЛЬКО публичный ключ Ed25519 (подделать ключ без приватного ключа математически невозможно).
Включает HWID-идентификацию ПК и защиту от отката системных часов.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import time
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# Публичный ключ Ed25519 (безопасно вшивать в EXE; приватный ключ хранится только на сервере бота)
PUBLIC_KEY_B64 = "x8a3ml0ueeEButdf1v8mG47WOoTJHQkHByLnFH7cOFA="
KEY_PREFIX = "MBCP-"

_PUB_KEY = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64))


def _b64u_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def get_license_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    d = Path(base) / "CPAFloodChatParser"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_license_file() -> Path:
    return get_license_dir() / "license.dat"


def get_hwid() -> str:
    """Стабильный HWID машины Windows (MachineGuid + CPU + хост)."""
    parts = [platform.node(), platform.machine(), platform.processor()]
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
            guid, _ = winreg.QueryValueEx(k, "MachineGuid")
            parts.insert(0, str(guid))
    except Exception:
        pass
    digest = hashlib.sha256("|".join(parts).encode("utf-8", errors="ignore")).hexdigest().upper()
    return f"PC-{digest[:4]}-{digest[4:8]}-{digest[8:12]}"


def _read_store() -> dict:
    p = get_license_file()
    if not p.exists():
        return {}
    try:
        raw = base64.b64decode(p.read_bytes())
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_store(data: dict) -> None:
    p = get_license_file()
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    p.write_bytes(base64.b64encode(raw))


def verify_license_key(key_str: str, check_clock_tamper: bool = True) -> dict:
    """
    Проверяет лицензионный ключ формата MBCP-<payload_b64u>.<sig_b64u>.
    Возвращает dict:
      {valid, error, kid, uid, tier, is_admin, is_infinite, exp_ts, expires_label, days_left, key, hwid}
    """
    hwid = get_hwid()
    clean = "".join((key_str or "").strip().split())
    if not clean:
        return {"valid": False, "error": "Ключ лицензии не введён", "hwid": hwid}

    if not clean.startswith(KEY_PREFIX):
        return {"valid": False, "error": "Неверный формат ключа (должен начинаться с MBCP-)", "hwid": hwid}

    body = clean[len(KEY_PREFIX):]
    if "." not in body:
        return {"valid": False, "error": "Повреждённый формат лицензионного ключа", "hwid": hwid}

    payload_b64, sig_b64 = body.split(".", 1)
    try:
        payload_bytes = _b64u_decode(payload_b64)
        sig_bytes = _b64u_decode(sig_b64)
    except Exception:
        return {"valid": False, "error": "Не удалось декодировать ключ лицензии", "hwid": hwid}

    # Криптографическая проверка подписи Ed25519
    try:
        _PUB_KEY.verify(sig_bytes, payload_bytes)
    except Exception:
        return {"valid": False, "error": "Недействительная криптоподпись ключа (подделка или опечатка)", "hwid": hwid}

    try:
        data = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return {"valid": False, "error": "Повреждённые данные лицензии", "hwid": hwid}

    kid = str(data.get("kid") or "L-UNKNOWN")
    uid = int(data.get("uid") or 0)
    tier = str(data.get("tier") or "30D").upper()
    exp_ts = int(data.get("exp") or 0)
    iat_ts = int(data.get("iat") or 0)
    is_admin = tier == "ADMIN"
    is_infinite = exp_ts == 0 or is_admin or tier == "LIFE"

    now_ts = int(time.time())

    # Защита от отката системных часов Windows для срочных лицензий
    if check_clock_tamper and not is_infinite:
        store = _read_store()
        max_seen = int(store.get("max_seen_ts") or 0)
        if max_seen > 0 and now_ts + 3600 < max_seen:
            return {
                "valid": False,
                "error": "Обнаружен перевод системных часов назад! Восстановите точное время Windows.",
                "kid": kid,
                "tier": tier,
                "hwid": hwid,
            }
        effective_now = max(now_ts, max_seen)
    else:
        effective_now = now_ts

    if is_infinite:
        expires_label = "∞ БЕССРОЧНО (ADMIN)" if is_admin else "∞ НАВСЕГДА (LIFETIME)"
        days_left = 99999
    else:
        if effective_now > exp_ts:
            exp_dt = datetime.fromtimestamp(exp_ts).strftime("%Y-%m-%d %H:%M")
            return {
                "valid": False,
                "error": f"Срок действия лицензии истёк {exp_dt}. Продлите ключ в @MetaBreakerAI.",
                "kid": kid,
                "uid": uid,
                "tier": tier,
                "exp_ts": exp_ts,
                "expires_label": exp_dt,
                "days_left": 0,
                "hwid": hwid,
            }
        days_left = max(1, int((exp_ts - effective_now + 86399) // 86400))
        expires_label = datetime.fromtimestamp(exp_ts).strftime("%Y-%m-%d %H:%M")

    return {
        "valid": True,
        "error": "",
        "kid": kid,
        "uid": uid,
        "tier": tier,
        "is_admin": is_admin,
        "is_infinite": is_infinite,
        "iat_ts": iat_ts,
        "exp_ts": exp_ts,
        "expires_label": expires_label,
        "days_left": days_left,
        "key": clean,
        "hwid": hwid,
    }


def activate_and_save_license(key_str: str) -> dict:
    """Проверяет ключ и сохраняет его локально на ПК."""
    info = verify_license_key(key_str, check_clock_tamper=True)
    if not info.get("valid"):
        return info
    store = _read_store()
    now_ts = int(time.time())
    store["key"] = info["key"]
    store["hwid"] = info["hwid"]
    store["activated_at"] = now_ts
    store["max_seen_ts"] = max(now_ts, int(store.get("max_seen_ts") or 0))
    _write_store(store)
    return info


def load_saved_license() -> dict:
    """Загружает и валидирует сохранённую на ПК лицензию."""
    store = _read_store()
    key = store.get("key") or ""
    if not key:
        return {"valid": False, "error": "Лицензия не активирована", "hwid": get_hwid()}
    info = verify_license_key(key, check_clock_tamper=True)
    if info.get("valid"):
        now_ts = int(time.time())
        if now_ts > int(store.get("max_seen_ts") or 0):
            store["max_seen_ts"] = now_ts
            try:
                _write_store(store)
            except Exception:
                pass
    return info


def clear_saved_license() -> None:
    store = _read_store()
    store.pop("key", None)
    try:
        _write_store(store)
    except Exception:
        pass
