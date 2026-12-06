"""
Серверный генератор Ed25519 лицензионных ключей CPA Flood Chat Parser PRO.
ВНИМАНИЕ: Этот модуль и secrets/license_private.pem используются ТОЛЬКО ботом и сервером,
и НИКОГДА не включаются в клиентские EXE / Setup!
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import time
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import database
from license_verify import KEY_PREFIX, verify_license_key

BASE_DIR = Path(__file__).resolve().parent
PRIV_KEY_PATH = BASE_DIR / "secrets" / "license_private.pem"
SETUP_EXE_PATH = BASE_DIR / "dist_setup" / "CPA_Flood_Chat_Parser_Setup.exe"


def _b64u_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _load_private_key() -> Ed25519PrivateKey:
    b64_env = (os.getenv("LICENSE_PRIVATE_KEY_B64") or "").strip()
    if b64_env:
        pem_bytes = base64.b64decode(b64_env)
        return serialization.load_pem_private_key(pem_bytes, password=None)
    if not PRIV_KEY_PATH.exists():
        raise RuntimeError(f"Отсутствует приватный ключ лицензий: {PRIV_KEY_PATH}")
    return serialization.load_pem_private_key(PRIV_KEY_PATH.read_bytes(), password=None)


def issue_license(
    user_id: int,
    days: int = 30,
    tier: str | None = None,
    save_to_db: bool = True,
) -> dict:
    """
    Генерирует и подписывает Ed25519-ключ для CPA Flood Chat Parser PRO.
      - days > 0  -> срочная лицензия (например 30 дней, tier='30D' или '{days}D')
      - days <= 0 -> бесконечная лицензия (tier='LIFE' или 'ADMIN')
    """
    priv = _load_private_key()
    now_ts = int(time.time())
    kid = f"L-{secrets.token_hex(4).upper()}"

    if tier:
        tier_norm = tier.strip().upper()
    elif days <= 0:
        tier_norm = "LIFE"
    else:
        tier_norm = f"{int(days)}D"

    if tier_norm in ("ADMIN", "LIFE") or days <= 0:
        exp_ts = 0
        expires_label = "∞ БЕССРОЧНО (ADMIN)" if tier_norm == "ADMIN" else "∞ НАВСЕГДА (LIFETIME)"
    else:
        exp_ts = now_ts + int(days) * 86400
        expires_label = datetime.fromtimestamp(exp_ts).strftime("%Y-%m-%d %H:%M")

    payload = {
        "v": 1,
        "kid": kid,
        "uid": int(user_id),
        "tier": tier_norm,
        "iat": now_ts,
        "exp": exp_ts,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig_bytes = priv.sign(payload_bytes)
    key_str = f"{KEY_PREFIX}{_b64u_encode(payload_bytes)}.{_b64u_encode(sig_bytes)}"

    # Самопроверка публичным ключом
    chk = verify_license_key(key_str, check_clock_tamper=False)
    if not chk.get("valid"):
        raise RuntimeError(f"Ошибка самопроверки сгенерированного ключа: {chk}")

    if save_to_db:
        database.save_parser_license(
            kid=kid,
            user_id=int(user_id),
            tier=tier_norm,
            key_str=key_str,
            exp_ts=exp_ts,
            expires_label=expires_label,
        )

    return {
        "ok": True,
        "kid": kid,
        "user_id": int(user_id),
        "tier": tier_norm,
        "exp_ts": exp_ts,
        "expires_label": expires_label,
        "key": key_str,
    }


def get_setup_exe_path() -> Path | None:
    for p in (
        SETUP_EXE_PATH,
        Path.home() / "Desktop" / "CPA_Flood_Chat_Parser_Setup.exe",
    ):
        if p.exists() and p.stat().st_size > 100_000:
            return p
    return None
