import os
import io
import re
import ssl
import time
import html as html_lib
import socket
import zipfile
import ipaddress
import urllib.parse
from datetime import datetime

import dns.resolver
import psutil
import qrcode
import requests
import whois
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers.pil import RoundedModuleDrawer
from qrcode.image.styles.colormasks import RadialGradiantColorMask

from config import BOT_START_TIME, ask_pollinations, temp_path


# ---------- MARKDOWN -> TELEGRAM HTML ----------

def markdown_to_tg_html(text: str) -> str:
    """Конвертирует базовый Markdown от ИИ в аккуратный и безопасный Telegram HTML."""
    if not text:
        return ""

    # 1. Сохраняем блоки кода ```...``` отдельно, чтобы не трогать разметку внутри них
    code_blocks = []

    def _store_block(m):
        code = html_lib.escape(m.group(2).strip("\n"))
        code_blocks.append(f"<pre><code>{code}</code></pre>")
        return f"@@CODEBLOCK{len(code_blocks) - 1}@@"

    text = re.sub(r"```([a-zA-Z0-9_+-]*)\n?(.*?)```", _store_block, text, flags=re.DOTALL)

    # 2. Сохраняем инлайн-код `...`
    inline_codes = []

    def _store_inline(m):
        code = html_lib.escape(m.group(1))
        inline_codes.append(f"<code>{code}</code>")
        return f"@@INLINECODE{len(inline_codes) - 1}@@"

    text = re.sub(r"`([^`\n]+)`", _store_inline, text)

    # 3. Экранируем остальной текст
    text = html_lib.escape(text)

    # 4. Заголовки ### -> жирный текст
    text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.MULTILINE)
    # 5. Жирный **text**
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.DOTALL)
    # 6. Курсив *text* (не трогая маркеры списков в начале строки)
    text = re.sub(r"(?<!\*)\*(?!\s)([^\n*]+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", text)
    # 7. Маркированные списки
    text = re.sub(r"^[\-\*]\s+", "• ", text, flags=re.MULTILINE)

    # 8. Возвращаем код обратно
    for i, code in enumerate(inline_codes):
        text = text.replace(f"@@INLINECODE{i}@@", code)
    for i, block in enumerate(code_blocks):
        text = text.replace(f"@@CODEBLOCK{i}@@", block)

    return text.strip()


# ---------- ЧЕКЕР ДОМЕНА PRO (DNS + WHOIS + SSL + HTTP + GEO) ----------

def check_domain_pro(raw_domain: str) -> str:
    domain = re.sub(r"^https?://", "", raw_domain.strip()).split("/")[0].split(":")[0].lower()
    if not domain or "." not in domain:
        return "❌ Некорректный домен. Пример: <code>example.com</code>"

    lines = [f"🛡️ <b>Полный анализ домена:</b> <code>{html_lib.escape(domain)}</code>\n"]

    # 1. DNS A / IP + Geo
    ip_addr = None
    try:
        answers = dns.resolver.resolve(domain, "A", lifetime=4)
        ips = [r.to_text() for r in answers]
        ip_addr = ips[0]
        lines.append(f"🌐 <b>IP (A):</b> <code>{', '.join(ips[:4])}</code>")
    except Exception:
        lines.append("🌐 <b>IP (A):</b> не найдены")

    if ip_addr:
        try:
            geo = requests.get(
                f"http://ip-api.com/json/{ip_addr}?fields=status,country,city,isp,org", timeout=4
            ).json()
            if geo.get("status") == "success":
                lines.append(
                    f"📍 <b>Локация / Хостинг:</b> {html_lib.escape(geo.get('country', '—'))}, "
                    f"{html_lib.escape(geo.get('city', '—'))} ({html_lib.escape(geo.get('isp', '—'))})"
                )
        except Exception:
            pass

    # 2. NS & MX
    for rtype, icon in (("NS", "🧭"), ("MX", "📧")):
        try:
            ans = dns.resolver.resolve(domain, rtype, lifetime=4)
            vals = [r.to_text().rstrip(".") for r in ans][:3]
            lines.append(f"{icon} <b>{rtype}:</b> <code>{html_lib.escape(', '.join(vals))}</code>")
        except Exception:
            pass

    # 3. HTTP / HTTPS доступность
    try:
        t0 = time.time()
        resp = requests.get(f"https://{domain}", timeout=6, allow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
        ms = int((time.time() - t0) * 1000)
        srv = resp.headers.get("Server", "—")
        lines.append(f"⚡ <b>HTTPS:</b> <code>{resp.status_code}</code> ({ms} ms) | Server: <code>{html_lib.escape(srv[:40])}</code>")
    except Exception as e:
        lines.append(f"⚠️ <b>HTTPS:</b> недоступен ({html_lib.escape(type(e).__name__)})")

    # 4. SSL-сертификат
    try:
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(socket.socket(), server_hostname=domain) as s:
            s.settimeout(4)
            s.connect((domain, 443))
            cert = s.getpeercert()
        not_after = cert.get("notAfter", "")
        issuer_dict = dict(x[0] for x in cert.get("issuer", []))
        issuer = issuer_dict.get("organizationName") or issuer_dict.get("commonName") or "—"
        if not_after:
            exp_dt = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z")
            days_left = (exp_dt - datetime.utcnow()).days
            lines.append(
                f"🔒 <b>SSL:</b> валиден ещё <b>{days_left} дн.</b> (до {exp_dt.strftime('%d.%m.%Y')}, {html_lib.escape(issuer)})"
            )
    except Exception:
        lines.append("🔓 <b>SSL:</b> сертификат не обнаружен или невалиден")

    # 5. WHOIS
    try:
        w = whois.whois(domain)
        registrar = w.registrar
        if isinstance(registrar, list):
            registrar = registrar[0]
        created = w.creation_date
        if isinstance(created, list):
            created = created[0]
        expires = w.expiration_date
        if isinstance(expires, list):
            expires = expires[0]

        def _fmt(dt):
            return dt.strftime("%d.%m.%Y") if hasattr(dt, "strftime") else str(dt or "—")[:10]

        if registrar or created or expires:
            lines.append(f"\n📋 <b>WHOIS:</b>")
            if registrar:
                lines.append(f"• Регистратор: <code>{html_lib.escape(str(registrar)[:60])}</code>")
            if created:
                lines.append(f"• Создан: <b>{_fmt(created)}</b>")
            if expires:
                lines.append(f"• Оплачен до: <b>{_fmt(expires)}</b>")
    except Exception:
        pass

    return "\n".join(lines)


# ---------- СТИЛЬНЫЙ QR-КОД ----------

def generate_styled_qr(data: str, msg_id: int, style: str = "neon") -> str:
    """Генерирует красивый скругленный QR-код с градиентом на белой карточке."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=18,
        border=3,
    )
    qr.add_data(data.strip())
    qr.make(fit=True)

    palettes = {
        "neon": ((99, 102, 241), (16, 185, 129)),      # Индиго -> Изумруд
        "fire": ((239, 68, 68), (245, 158, 11)),       # Красный -> Янтарный
        "ocean": ((14, 165, 233), (37, 99, 235)),      # Голубой -> Синий
        "dark": ((15, 23, 42), (51, 65, 85)),          # Графит
    }
    center_rgb, edge_rgb = palettes.get(style, palettes["neon"])

    qr_img = qr.make_image(
        image_factory=StyledPilImage,
        module_drawer=RoundedModuleDrawer(),
        color_mask=RadialGradiantColorMask(
            back_color=(255, 255, 255),
            center_color=center_rgb,
            edge_color=edge_rgb,
        ),
    ).convert("RGB")

    # Красивая карточка с рамкой и тенью
    pad = 64
    card_w = qr_img.width + pad * 2
    card_h = qr_img.height + pad * 2
    bg = Image.new("RGB", (card_w, card_h), (15, 23, 42))
    draw = ImageDraw.Draw(bg)
    draw.rounded_rectangle(
        [24, 24, card_w - 24, card_h - 24],
        radius=36,
        fill=(255, 255, 255),
    )
    bg.paste(qr_img, (pad, pad))

    out = temp_path(f"qr_{msg_id}.png")
    bg.save(out, "PNG")
    return out


# ---------- СОКРАЩАТЕЛЬ ССЫЛОК ----------

def shorten_url(url: str) -> str:
    clean = url.strip()
    if not clean.startswith(("http://", "https://")):
        clean = "https://" + clean

    encoded = urllib.parse.quote(clean, safe="")
    endpoints = [
        f"https://clck.ru/--?url={encoded}",
        f"https://is.gd/create.php?format=simple&url={encoded}",
        f"https://tinyurl.com/api-create.php?url={encoded}",
    ]
    last_err = "Сервисы сокращения недоступны"
    for ep in endpoints:
        try:
            r = requests.get(ep, timeout=8)
            txt = r.text.strip()
            if r.status_code == 200 and txt.startswith("http"):
                return txt
        except Exception as e:
            last_err = str(e)
    raise RuntimeError(last_err)


# ---------- МОНИТОРИНГ СИСТЕМЫ ----------

def get_system_health() -> str:
    uptime_s = int(time.time() - BOT_START_TIME)
    h, rem = divmod(uptime_s, 3600)
    m, s = divmod(rem, 60)
    cpu = psutil.cpu_percent(interval=0.2)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(".")
    return (
        f"🖥️ <b>Сервер / ПК:</b>\n"
        f"• Аптайм: <b>{h}ч {m}м {s}с</b>\n"
        f"• CPU: <b>{cpu:.0f}%</b> | RAM: <b>{mem.percent:.0f}%</b> ({mem.used // (1024**2)}/{mem.total // (1024**2)} МБ)\n"
        f"• Диск: свободно <b>{disk.free / (1024**3):.1f} ГБ</b>"
    )


# ---------- КАЛЬКУЛЯТОР АРБИТРАЖНИКА (ROI / ROAS / CPL / EPC) ----------

def calculate_arbitrage_roi(raw_text: str) -> str:
    """
    Формат: Расход | Доход | Клики (опц.) | Лиды (опц.)
    Пример: 500 | 820 | 1200 | 35
    """
    parts = [p.strip().replace(",", ".").replace("$", "") for p in raw_text.split("|") if p.strip()]
    if len(parts) < 2:
        return (
            "❌ Неверный формат.\n"
            "Введи: <code>Расход | Доход | Клики | Лиды</code>\n"
            "Пример: <code>500 | 820 | 1200 | 35</code> (клики и лиды можно пропустить)"
        )
    try:
        spend = float(parts[0])
        revenue = float(parts[1])
        clicks = int(float(parts[2])) if len(parts) > 2 else 0
        leads = int(float(parts[3])) if len(parts) > 3 else 0
        if spend <= 0:
            return "❌ Расход должен быть больше 0."
    except ValueError:
        return "❌ Все значения должны быть числами. Пример: <code>500 | 820 | 1200 | 35</code>"

    profit = revenue - spend
    roi = (profit / spend) * 100
    roas = revenue / spend

    lines = [
        "📊 <b>Калькулятор связки</b>\n",
        f"💸 Расход: <b>${spend:,.2f}</b>",
        f"💰 Доход: <b>${revenue:,.2f}</b>",
        f"{'🟢' if profit >= 0 else '🔴'} Профит: <b>${profit:+,.2f}</b>",
        f"📈 ROI: <b>{roi:+.1f}%</b> | ROAS: <b>{roas:.2f}x</b>",
    ]

    if clicks > 0:
        cpc = spend / clicks
        epc = revenue / clicks
        lines.append(f"🖱️ CPC: <b>${cpc:.3f}</b> | EPC: <b>${epc:.3f}</b>")
    if leads > 0:
        cpl = spend / leads
        payout = revenue / leads
        lines.append(f"🎯 CPL: <b>${cpl:.2f}</b> | Средний апрув/чек: <b>${payout:.2f}</b>")
        if clicks > 0:
            cr = (leads / clicks) * 100
            lines.append(f"⚡ CR (клик → лид): <b>{cr:.2f}%</b>")

    if roi >= 50:
        verdict = "🚀 <b>Вердикт:</b> Огненная связка — можно смело масштабировать бюджет!"
    elif roi >= 15:
        verdict = "✅ <b>Вердикт:</b> Плюсовая связка — тестируй новые креативы и масштабируй аккуратно."
    elif roi >= 0:
        verdict = "🟡 <b>Вердикт:</b> Около нуля — нужно докрутить CTR креатива или конверсию лендинга."
    else:
        verdict = "🛑 <b>Вердикт:</b> Минусовая связка — проверяй воронку, оффер или стопай кампанию."

    lines.append(f"\n{verdict}")
    return "\n".join(lines)


# ---------- ГЕНЕРАТОР WHITE PAGE (ПОЛНОЦЕННЫЙ ZIP-САЙТ) ----------

def generate_whitepage_zip(niche: str, lang: str = "EN") -> io.BytesIO:
    """Генерирует чистый, комплаенсный многостраничный White Page сайт в ZIP (index + privacy + terms)."""
    prompt = (
        f"Create clean, realistic corporate website copy for a legitimate business in the niche: '{niche}'. "
        f"Language: {lang}. Strictly output 6 fields separated by '|||':\n"
        f"BRAND_NAME ||| HERO_TITLE ||| HERO_SUBTITLE ||| ABOUT_PARAGRAPH ||| SERVICE_1;SERVICE_2;SERVICE_3 ||| CONTACT_EMAIL"
    )
    raw = ask_pollinations(prompt, max_tokens=450, temperature=0.7)
    parts = [p.strip() for p in raw.split("|||")] if not raw.startswith("ERROR") else []

    brand = html_lib.escape(parts[0] if len(parts) > 0 and parts[0] else f"{niche.title()} Studio")
    hero_title = html_lib.escape(parts[1] if len(parts) > 1 and parts[1] else f"Modern {niche} solutions for everyday life")
    hero_sub = html_lib.escape(parts[2] if len(parts) > 2 and parts[2] else "Quality service, transparent pricing, and experienced specialists.")
    about = html_lib.escape(parts[3] if len(parts) > 3 and parts[3] else "We combine years of experience with modern tools to deliver reliable results for our clients.")
    services_raw = parts[4].split(";") if len(parts) > 4 and parts[4] else ["Consultation", "Custom Planning", "Ongoing Support"]
    services = [html_lib.escape(s.strip()) for s in services_raw if s.strip()][:3]
    while len(services) < 3:
        services.append("Client Care")
    email = html_lib.escape(parts[5] if len(parts) > 5 and "@" in parts[5] else "contact@company-info.org")

    html_lang = lang.lower()[:2]
    year = datetime.now().year
    bg_url = f"https://image.pollinations.ai/prompt/{urllib.parse.quote(f'minimalist bright clean corporate photography {niche}, professional, daylight, no text')}?width=1600&height=900&nologo=true"

    index_html = f"""<!DOCTYPE html>
<html lang="{html_lang}">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{brand}</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #1f2937; background: #f9fafb; line-height: 1.6; }}
    header {{ background: #ffffff; border-bottom: 1px solid #e5e7eb; padding: 18px 8%; display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 10; }}
    .logo {{ font-size: 22px; font-weight: 800; color: #111827; }}
    nav a {{ margin-left: 24px; text-decoration: none; color: #4b5563; font-weight: 500; }}
    nav a:hover {{ color: #2563eb; }}
    .hero {{ background: linear-gradient(rgba(17,24,39,.62), rgba(17,24,39,.62)), url('{bg_url}') center/cover; color: white; padding: 120px 8%; text-align: center; }}
    .hero h1 {{ font-size: clamp(30px, 5vw, 52px); max-width: 820px; margin: 0 auto 20px; }}
    .hero p {{ font-size: 19px; max-width: 640px; margin: 0 auto 32px; opacity: .92; }}
    .btn {{ display: inline-block; background: #2563eb; color: white; padding: 14px 32px; border-radius: 10px; text-decoration: none; font-weight: 600; }}
    section {{ padding: 72px 8%; max-width: 1180px; margin: 0 auto; }}
    h2 {{ font-size: 30px; margin-bottom: 24px; color: #111827; text-align: center; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 24px; margin-top: 28px; }}
    .card {{ background: white; border: 1px solid #e5e7eb; border-radius: 16px; padding: 28px; box-shadow: 0 4px 16px rgba(0,0,0,.04); }}
    .card h3 {{ margin-bottom: 10px; color: #2563eb; }}
    form {{ max-width: 560px; margin: 0 auto; display: flex; flex-direction: column; gap: 14px; }}
    input, textarea {{ padding: 14px; border: 1px solid #d1d5db; border-radius: 10px; font-size: 16px; }}
    button {{ background: #2563eb; color: white; border: none; padding: 15px; border-radius: 10px; font-size: 16px; font-weight: 600; cursor: pointer; }}
    footer {{ background: #111827; color: #9ca3af; padding: 40px 8%; text-align: center; margin-top: 60px; }}
    footer a {{ color: #d1d5db; margin: 0 12px; text-decoration: none; }}
  </style>
</head>
<body>
  <header>
    <div class="logo">{brand}</div>
    <nav><a href="#about">About</a><a href="#services">Services</a><a href="#contact">Contact</a></nav>
  </header>
  <div class="hero">
    <h1>{hero_title}</h1>
    <p>{hero_sub}</p>
    <a href="#contact" class="btn">Contact Us</a>
  </div>
  <section id="about">
    <h2>About {brand}</h2>
    <p style="max-width:760px;margin:0 auto;text-align:center;color:#4b5563;font-size:18px;">{about}</p>
  </section>
  <section id="services">
    <h2>Our Services</h2>
    <div class="grid">
      <div class="card"><h3>{services[0]}</h3><p>Tailored approach focused on quality, clarity, and measurable comfort.</p></div>
      <div class="card"><h3>{services[1]}</h3><p>Dedicated guidance from certified specialists at every stage.</p></div>
      <div class="card"><h3>{services[2]}</h3><p>Long-term reliability and responsive customer assistance.</p></div>
    </div>
  </section>
  <section id="contact">
    <h2>Get in Touch</h2>
    <form onsubmit="event.preventDefault(); alert('Thank you! We will get back to you shortly.');">
      <input type="text" placeholder="Your Name" required>
      <input type="email" placeholder="Your Email" required>
      <textarea rows="4" placeholder="Message" required></textarea>
      <button type="submit">Send Message</button>
    </form>
  </section>
  <footer>
    <p>&copy; {year} {brand}. All rights reserved. | {email}</p>
    <p style="margin-top:12px;"><a href="privacy.html">Privacy Policy</a><a href="terms.html">Terms of Service</a></p>
  </footer>
</body>
</html>"""

    privacy_html = f"""<!DOCTYPE html><html lang="{html_lang}"><head><meta charset="UTF-8"><title>Privacy Policy — {brand}</title>
<style>body{{font-family:sans-serif;max-width:800px;margin:48px auto;padding:0 20px;line-height:1.7;color:#1f2937}}</style></head>
<body><h1>Privacy Policy</h1><p>{brand} respects your privacy. Information submitted through our contact form is used solely to respond to your inquiry and is never sold to third parties. For questions, contact {email}.</p><p><a href="index.html">&larr; Back to Home</a></p></body></html>"""

    terms_html = f"""<!DOCTYPE html><html lang="{html_lang}"><head><meta charset="UTF-8"><title>Terms of Service — {brand}</title>
<style>body{{font-family:sans-serif;max-width:800px;margin:48px auto;padding:0 20px;line-height:1.7;color:#1f2937}}</style></head>
<body><h1>Terms of Service</h1><p>By accessing the website of {brand}, you agree to use its content for lawful informational purposes only. Contact: {email}.</p><p><a href="index.html">&larr; Back to Home</a></p></body></html>"""

    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("index.html", index_html)
        zf.writestr("privacy.html", privacy_html)
        zf.writestr("terms.html", terms_html)
    bio.seek(0)
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", niche)[:24].strip("_") or "site"
    bio.name = f"whitepage_{safe_slug}.zip"
    return bio


# ---------- СКАЧИВАТЕЛЬ ЛЕНДИНГОВ (LANDING PAGE DOWNLOADER -> ZIP) ----------

def _is_safe_public_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(socket.gethostbyname(host))
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except Exception:
        return False
    return True


def download_landing_zip(raw_url: str, msg_id: int) -> tuple[str, int]:
    """Скачивает HTML + CSS + картинки лендинга (с защитой SSRF и лимитами) в ZIP-архив."""
    url = raw_url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if not _is_safe_public_url(url):
        raise ValueError("URL недоступен или ведёт на локальный/приватный адрес.")

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}
    resp = requests.get(url, headers=headers, timeout=15)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"

    soup = BeautifulSoup(resp.text, "html.parser")
    zip_path = temp_path(f"landing_{msg_id}.zip")
    assets_saved = 0
    total_bytes = 0
    max_assets = 25
    max_total_bytes = 12 * 1024 * 1024

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # Скачиваем CSS и изображения
        targets = []
        for tag in soup.find_all("link", rel=lambda r: r and "stylesheet" in str(r).lower()):
            if tag.get("href"):
                targets.append((tag, "href", "css"))
        for tag in soup.find_all("img"):
            if tag.get("src"):
                targets.append((tag, "src", "img"))

        for idx, (tag, attr, folder) in enumerate(targets, 1):
            if assets_saved >= max_assets or total_bytes >= max_total_bytes:
                break
            raw_ref = tag.get(attr, "").strip()
            if not raw_ref or raw_ref.startswith(("data:", "javascript:", "#")):
                continue
            full_url = urllib.parse.urljoin(resp.url, raw_ref)
            if not full_url.startswith(("http://", "https://")):
                continue
            try:
                ar = requests.get(full_url, headers=headers, timeout=6)
                if ar.status_code == 200 and len(ar.content) < 2 * 1024 * 1024:
                    ext = os.path.splitext(urllib.parse.urlparse(full_url).path)[1][:6]
                    if not ext or "/" in ext:
                        ext = ".css" if folder == "css" else ".png"
                    local_rel = f"assets/{folder}_{idx}{ext}"
                    zf.writestr(local_rel, ar.content)
                    tag[attr] = local_rel
                    assets_saved += 1
                    total_bytes += len(ar.content)
            except Exception:
                continue

        zf.writestr("index.html", str(soup))

    return zip_path, assets_saved
