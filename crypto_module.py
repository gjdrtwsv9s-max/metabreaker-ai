import os
import hashlib
from datetime import datetime
from PIL import Image, ImageDraw

from config import temp_path
from image_gen import load_font


def create_crypto_receipt(text_data: str, message_id: int) -> str:
    try:
        parts = [x.strip() for x in text_data.split("|")]
        if len(parts) < 4:
            return "ERROR: Неверный формат. Нужно: Тип | Сумма | Монета | Адрес | TxID"
        status_type = parts[0].lower()
        if status_type not in ("sent", "insufficient", "aml"):
            return "ERROR: Неверный тип. Допустимо: sent, insufficient или aml"

        amount = parts[1]
        coin = parts[2]
        address = parts[3]
        tx_id = parts[4] if len(parts) > 4 and parts[4] else hashlib.sha256(os.urandom(16)).hexdigest()

        width, height = 1080, 1920
        img = Image.new("RGB", (width, height), color=(13, 20, 28))
        draw = ImageDraw.Draw(img)

        font_bold = load_font(45, True)
        font_reg = load_font(35, False)
        font_small = load_font(28, False)
        font_icon = load_font(60, True)

        draw.text((width // 2, 80), datetime.now().strftime("%H:%M"), fill="white", font=font_small, anchor="mm")
        draw.arc([width - 180, 65, width - 140, 105], start=225, end=315, fill="white", width=5)
        draw.arc([width - 170, 75, width - 150, 95], start=225, end=315, fill="white", width=5)
        draw.ellipse([width - 157, 90, width - 153, 94], fill="white")
        draw.rounded_rectangle([width - 120, 70, width - 50, 95], radius=5, outline="white", width=3)
        draw.rounded_rectangle([width - 115, 75, width - 70, 90], radius=2, fill="#22C55E")
        draw.rounded_rectangle([width - 48, 78, width - 45, 87], radius=1, fill="white")

        draw.text((80, 150), "〈", fill="white", font=font_bold)
        draw.text((width // 2, 160), "History", fill="white", font=font_reg, anchor="mm")

        card_x, card_y, card_w, card_h = 60, 350, width - 120, 650
        draw.rounded_rectangle([card_x, card_y, card_x + card_w, card_y + card_h], radius=40, fill=(23, 33, 45))

        circle_center = (width // 2, card_y + 150)
        circle_radius = 70
        draw.ellipse(
            [
                circle_center[0] - circle_radius,
                circle_center[1] - circle_radius,
                circle_center[0] + circle_radius,
                circle_center[1] + circle_radius,
            ],
            fill=(34, 197, 94) if status_type == "sent" else (255, 59, 48),
        )

        if status_type == "sent":
            draw.text(circle_center, "T", fill="white", font=font_icon, anchor="mm")
        else:
            draw.line(
                [(circle_center[0] - 30, circle_center[1] - 30), (circle_center[0] + 30, circle_center[1] + 30)],
                fill="white",
                width=8,
            )
            draw.line(
                [(circle_center[0] + 30, circle_center[1] - 30), (circle_center[0] - 30, circle_center[1] + 30)],
                fill="white",
                width=8,
            )

        text_y = card_y + 260
        if status_type == "sent":
            draw.text((width // 2, text_y), f"-{amount} {coin}", fill="white", font=font_bold, anchor="mm")
            draw.text((width // 2, text_y + 80), "Sent", fill="white", font=font_reg, anchor="mm")
            draw.ellipse([width // 2 - 70, text_y + 75, width // 2 - 50, text_y + 95], fill="#22C55E")
        elif status_type == "insufficient":
            draw.text((width // 2, text_y), "Operation cancelled", fill="white", font=font_reg, anchor="mm")
            draw.text((width // 2, text_y + 80), "Insufficient balance", fill="#EF4444", font=font_reg, anchor="mm")
            draw.text(
                (width // 2, text_y + 150),
                "Your wallet balance is 0\nUSDT (TRC-20)",
                fill=(150, 150, 150),
                font=font_small,
                anchor="mm",
                align="center",
            )
        elif status_type == "aml":
            draw.text((width // 2, text_y), "Operation cancelled", fill="white", font=font_reg, anchor="mm")
            draw.text((width // 2, text_y + 80), "AML Check Failed", fill="#EF4444", font=font_reg, anchor="mm")
            draw.text(
                (width // 2, text_y + 150),
                "Recipient address flagged\nby compliance system",
                fill=(150, 150, 150),
                font=font_small,
                anchor="mm",
                align="center",
            )

        line_y = card_y + 500
        draw.line([(card_x + 40, line_y), (card_x + card_w - 40, line_y)], fill=(45, 55, 70), width=2)
        draw.text((width // 2, line_y + 40), "To address", fill=(120, 120, 120), font=font_small, anchor="mm")
        draw.text((width // 2, line_y + 90), address, fill="white", font=font_small, anchor="mm")

        bottom_y = card_y + card_h + 50
        draw.text((60, bottom_y), "To" if status_type == "sent" else "Date", fill=(120, 120, 120), font=font_small)
        draw.text(
            (60, bottom_y + 40),
            address if status_type == "sent" else datetime.now().strftime("%b %d, %Y %I:%M %p"),
            fill="white",
            font=font_reg,
        )
        draw.text(
            (60, bottom_y + 120), "Date" if status_type == "sent" else "Network", fill=(120, 120, 120), font=font_small
        )
        draw.text(
            (60, bottom_y + 160),
            datetime.now().strftime("%b %d, %Y %I:%M %p") if status_type == "sent" else "TRON (TRC-20)",
            fill="white",
            font=font_reg,
        )

        if status_type == "sent":
            draw.text((60, bottom_y + 240), "Network", fill=(120, 120, 120), font=font_small)
            draw.text((60, bottom_y + 280), "TRON (TRC-20)", fill="white", font=font_reg)
            draw.text((60, bottom_y + 360), "Transaction ID", fill=(120, 120, 120), font=font_small)
            draw.text((60, bottom_y + 400), tx_id[:36], fill="white", font=font_small)

        btn_y = height - 200
        draw.rounded_rectangle([60, btn_y, width - 60, btn_y + 120], radius=60, fill=(35, 45, 60))
        btn_text = "View on Tronscan" if status_type == "sent" else "Try Again"
        draw.text((width // 2, btn_y + 60), btn_text, fill="white", font=font_reg, anchor="mm")

        out_path = temp_path(f"crypto_check_{message_id}.jpg")
        img.save(out_path, "JPEG", quality=95)
        return out_path
    except Exception as e:
        return f"ERROR: {e}"
