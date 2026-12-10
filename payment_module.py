import html as html_lib
import random
import re
from datetime import datetime

from config import temp_path
from image_gen import (
    ios_font_face_css,
    ios_home_indicator_html,
    ios_status_bar_css,
    ios_status_bar_html,
    render_html_to_image,
)

_RU_MONTHS_SHORT = [
    "", "янв.", "фев.", "мар.", "апр.", "мая", "июн.",
    "июл.", "авг.", "сен.", "окт.", "ноя.", "дек.",
]


def _format_money(raw_amount: str, default_symbol: str = "$", symbol_after: bool = False) -> str:
    s = (raw_amount or "0").strip()
    # Если пользователь уже указал символ валюты — сохраняем его
    if any(ch in s for ch in ("$", "€", "£", "₽", "₸", "₴")):
        return s
    clean = re.sub(r"[^0-9.,]", "", s).replace(",", ".")
    try:
        val = float(clean)
        if symbol_after:
            if val == int(val):
                num_s = f"{int(val):,}".replace(",", " ")
            else:
                num_s = f"{val:,.2f}".replace(",", " ")
            return f"{num_s} {default_symbol}"
        else:
            num_s = f"{val:,.2f}"
            return f"{default_symbol}{num_s}"
    except Exception:
        return f"{s} {default_symbol}" if symbol_after else f"{default_symbol}{s}"


def create_payment_receipt(platform: str, amount: str, sender_name: str, message_id: int) -> str:
    """Генерирует фотореалистичный iPhone 16 Pro / iOS 18 чек оплаты (Stripe, PayPal, Сбер, Т-Банк, Kaspi, Wise и др.)."""
    p_raw = (platform or "stripe").strip()
    p = p_raw.lower()
    safe_sender = html_lib.escape((sender_name or "Client").strip() or "Client")
    now = datetime.now()
    date_en = now.strftime("%b %d, %Y, %H:%M")
    date_ru = f"{now.day} {_RU_MONTHS_SHORT[now.month]} {now.year}, {now.strftime('%H:%M')}"
    card_last4 = f"{random.randint(1000, 9999)}"
    tx_num = random.randint(10000000, 99999999)

    is_sber = any(k in p for k in ("sber", "сбер"))
    is_tbank = any(k in p for k in ("tbank", "t-bank", "tinkoff", "тиньк", "тбанк", "т-банк"))
    is_kaspi = any(k in p for k in ("kaspi", "каспи"))
    is_paypal = "paypal" in p or "пейпал" in p
    is_stripe = "stripe" in p or "страйп" in p

    if is_sber:
        theme = "dark"
        amt_str = html_lib.escape(_format_money(amount, "₽", symbol_after=True))
        bg = "background: linear-gradient(180deg, #0D1A12 0%, #0E0F12 38%, #0E0F12 100%);"
        card_bg = "#1A1C20"
        fg, muted, sep = "#FFFFFF", "#8E8E93", "rgba(255,255,255,0.08)"
        accent = "#21A038"
        brand_html = '<span style="font-size:17px;font-weight:700;color:#21A038;letter-spacing:-0.3px;">СБЕРБАНК</span>'
        subtitle = "Перевод доставлен"
        btn_bg, btn_fg, btn_label = "#21A038", "#FFFFFF", "Сохранить чек"
        rows = [
            ("Получатель", safe_sender),
            ("Счёт списания", f"Мир •••• {card_last4}"),
            ("Комиссия", "0 ₽"),
            ("Дата и время", date_ru),
            ("Номер документа", f"SB-{tx_num}"),
            ("Статус", '<span style="color:#30D158;font-weight:600;">Исполнено</span>'),
        ]
        footer = "ПАО Сбербанк • Генеральная лицензия ЦБ РФ №1481"
    elif is_tbank:
        theme = "dark"
        amt_str = html_lib.escape(_format_money(amount, "₽", symbol_after=True))
        bg = "background: #121214;"
        card_bg = "#1C1C1F"
        fg, muted, sep = "#FFFFFF", "#8E8E93", "rgba(255,255,255,0.08)"
        accent = "#FFDD2D"
        brand_html = '<span style="display:inline-flex;align-items:center;gap:6px;font-size:16px;font-weight:800;color:#FFFFFF;"><span style="background:#FFDD2D;color:#121214;padding:2px 6px;border-radius:6px;font-size:13px;">Т</span>Т-Банк</span>'
        subtitle = "Выполнено"
        btn_bg, btn_fg, btn_label = "#FFDD2D", "#121214", "Квитанция PDF"
        rows = [
            ("Получатель", safe_sender),
            ("Карта списания", f"Black •••• {card_last4}"),
            ("Комиссия", "0 ₽"),
            ("Дата операции", date_ru),
            ("Номер квитанции", f"1-{tx_num}"),
            ("Статус", '<span style="color:#30D158;font-weight:600;">Выполнено</span>'),
        ]
        footer = "АО «ТБанк» • Перевод по СБП"
    elif is_kaspi:
        theme = "light"
        amt_str = html_lib.escape(_format_money(amount, "₸", symbol_after=True))
        bg = "background: #F5F5F7;"
        card_bg = "#FFFFFF"
        fg, muted, sep = "#1C1C1E", "#8E8E93", "rgba(0,0,0,0.08)"
        accent = "#F14635"
        brand_html = '<span style="font-size:18px;font-weight:800;color:#F14635;letter-spacing:-0.4px;">Kaspi.kz</span>'
        subtitle = "Перевод совершён"
        btn_bg, btn_fg, btn_label = "#0089D0", "#FFFFFF", "Поделиться квитанцией"
        rows = [
            ("Получатель", safe_sender),
            ("Счёт списания", f"Kaspi Gold *{card_last4}"),
            ("Комиссия", "0 ₸"),
            ("Дата и время", date_ru),
            ("№ квитанции", f"QR{tx_num}"),
            ("Статус", '<span style="color:#22A947;font-weight:600;">Успешно</span>'),
        ]
        footer = "АО «Kaspi Bank» • Чек сформирован автоматически"
    elif is_paypal:
        theme = "light"
        amt_str = html_lib.escape(_format_money(amount, "$", symbol_after=False))
        bg = "background: #F5F7FA;"
        card_bg = "#FFFFFF"
        fg, muted, sep = "#0C1427", "#687182", "rgba(12,20,39,0.08)"
        accent = "#0070BA"
        brand_html = '<span style="font-size:21px;font-weight:800;font-style:italic;letter-spacing:-0.6px;"><span style="color:#003087;">Pay</span><span style="color:#009CDE;">Pal</span></span>'
        subtitle = f"You sent {amt_str}"
        btn_bg, btn_fg, btn_label = "#003087", "#FFFFFF", "Done"
        rows = [
            ("Sent to", safe_sender),
            ("Payment method", f"Visa •••• {card_last4}"),
            ("Fee", "$0.00"),
            ("Date", date_en),
            ("Transaction ID", f"7PY{tx_num}W"),
            ("Status", '<span style="color:#16A34A;font-weight:600;">Completed</span>'),
        ]
        footer = "PayPal Buyer Protection applies • Instant Transfer"
    else:
        # Stripe (default) или любая другая международная система
        theme = "light"
        amt_str = html_lib.escape(_format_money(amount, "$", symbol_after=False))
        bg = "background: #F7F8FA;"
        card_bg = "#FFFFFF"
        fg, muted, sep = "#0A2540", "#697386", "rgba(10,37,64,0.08)"
        accent = "#635BFF"
        brand_label = "stripe" if is_stripe else html_lib.escape(p_raw.title())
        brand_html = f'<span style="font-size:22px;font-weight:800;color:#635BFF;letter-spacing:-0.8px;">{brand_label}</span>'
        subtitle = "Payment successful"
        btn_bg, btn_fg, btn_label = "#0A2540", "#FFFFFF", "Download receipt"
        rows = [
            ("Paid by", safe_sender),
            ("Payment method", f"Apple Pay •••• {card_last4}"),
            ("Date", date_en),
            ("Receipt number", f"#{random.randint(1000,9999)}-{random.randint(1000,9999)}"),
            ("Status", '<span style="color:#16A34A;font-weight:600;">Succeeded</span>'),
        ]
        footer = "Secured by Stripe • Verified iOS Receipt"

    check_circle_bg = "rgba(48, 209, 88, 0.16)" if theme == "dark" else "rgba(22, 163, 74, 0.12)"
    check_stroke = "#30D158" if theme == "dark" else "#16A34A"
    rows_html = "\n".join(
        f'<div class="row"><span class="lbl">{lbl}</span><span class="val">{val}</span></div>'
        for lbl, val in rows
    )

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
  {ios_font_face_css()}
  {ios_status_bar_css()}
  body {{
    {bg}
    color: {fg};
    display: flex; flex-direction: column; position: relative;
  }}
  .top-nav {{
    height: 44px; padding: 0 18px;
    display: flex; align-items: center; justify-content: space-between;
  }}
  .close-btn {{
    width: 30px; height: 30px; border-radius: 50%;
    background: {"rgba(255,255,255,0.1)" if theme=="dark" else "rgba(0,0,0,0.06)"};
    display: flex; align-items: center; justify-content: center;
    color: {muted}; font-size: 15px; font-weight: 600;
  }}
  .hero {{
    margin-top: 22px; padding: 0 24px;
    display: flex; flex-direction: column; align-items: center; text-align: center;
  }}
  .check-ring {{
    width: 66px; height: 66px; border-radius: 50%;
    background: {check_circle_bg};
    display: flex; align-items: center; justify-content: center;
    margin-bottom: 16px;
  }}
  .sub {{
    font-size: 16px; font-weight: 500; color: {muted}; letter-spacing: -0.2px;
  }}
  .amount {{
    margin-top: 6px; font-size: 40px; font-weight: 700;
    letter-spacing: -1.1px; color: {fg}; line-height: 1.08;
  }}
  .card {{
    margin: 26px 16px 0;
    background: {card_bg};
    border-radius: 18px;
    border: 0.5px solid {sep};
    box-shadow: {"none" if theme=="dark" else "0 4px 20px rgba(10,37,64,0.05)"};
    overflow: hidden;
  }}
  .row {{
    padding: 14px 16px;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    border-bottom: 0.5px solid {sep};
    font-size: 14.5px;
  }}
  .row:last-child {{ border-bottom: none; }}
  .lbl {{ color: {muted}; font-weight: 400; flex-shrink: 0; }}
  .val {{
    color: {fg}; font-weight: 500; text-align: right;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }}
  .bottom {{
    margin-top: auto; padding: 0 16px 34px;
  }}
  .cta {{
    width: 100%; height: 50px; border-radius: 14px;
    background: {btn_bg}; color: {btn_fg};
    font-size: 16px; font-weight: 600;
    display: flex; align-items: center; justify-content: center;
  }}
  .foot {{
    text-align: center; margin-top: 11px; font-size: 11.5px; color: {muted};
  }}
</style>
</head>
<body>
  {ios_status_bar_html(theme=theme)}
  <div class="top-nav">
    <div class="close-btn">✕</div>
    <div>{brand_html}</div>
    <div style="width:30px;display:flex;justify-content:flex-end;">
      <svg width="19" height="19" viewBox="0 0 24 24" fill="none"><path d="M12 3v12m0-12L8 7m4-4l4 4M5 13v6a2 2 0 002 2h10a2 2 0 002-2v-6" stroke="{accent}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </div>
  </div>

  <div class="hero">
    <div class="check-ring">
      <svg width="32" height="32" viewBox="0 0 24 24" fill="none"><path d="M5 12.8l4.6 4.7L19 7.5" stroke="{check_stroke}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </div>
    <div class="sub">{subtitle}</div>
    <div class="amount">{amt_str}</div>
  </div>

  <div class="card">
    {rows_html}
  </div>

  <div class="bottom">
    <div class="cta">{btn_label}</div>
    <div class="foot">{footer}</div>
  </div>
  {ios_home_indicator_html(theme=theme)}
</body>
</html>"""

    safe_plat = re.sub(r"[^a-z0-9_]", "", p) or "pay"
    out = temp_path(f"payment_{safe_plat}_{message_id}.jpg")
    return render_html_to_image(html, out, 393, 852, device_scale_factor=2.0)
