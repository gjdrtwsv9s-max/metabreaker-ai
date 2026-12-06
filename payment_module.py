import random
from datetime import datetime
from PIL import Image, ImageDraw

from config import temp_path
from image_gen import load_font


def create_payment_receipt(platform: str, amount: str, sender_name: str, message_id: int) -> str:
    platform = platform.lower().strip()
    if platform not in ("stripe", "paypal"):
        raise ValueError("Платформа должна быть stripe или paypal")

    width, height = 1080, 1920
    img = Image.new("RGB", (width, height), color=(255, 255, 255) if platform == "stripe" else (0, 48, 135))
    draw = ImageDraw.Draw(img)

    font_big = load_font(70, True)
    font_reg = load_font(45, False)
    font_small = load_font(35, False)

    if platform == "stripe":
        draw.text((80, 150), "stripe", fill=(99, 91, 255), font=font_big)
        draw.ellipse([width // 2 - 100, 400, width // 2 + 100, 600], fill=(0, 200, 100))
        draw.line([(width // 2 - 40, 500), (width // 2 - 10, 530), (width // 2 + 50, 470)], fill="white", width=10)
        draw.text((width // 2, 700), "Payment successful", fill="black", font=font_reg, anchor="mm")
        draw.text((width // 2, 800), f"${amount}", fill="black", font=font_big, anchor="mm")
        draw.line([(80, 1000), (width - 80, 1000)], fill=(200, 200, 200), width=2)
        draw.text((80, 1050), "Paid by", fill=(100, 100, 100), font=font_small)
        draw.text((80, 1100), sender_name, fill="black", font=font_reg)
        draw.text((80, 1200), "Date", fill=(100, 100, 100), font=font_small)
        draw.text((80, 1250), datetime.now().strftime("%b %d, %Y %H:%M"), fill="black", font=font_reg)
    else:
        draw.text((80, 150), "PayPal", fill="white", font=font_big)
        draw.ellipse([width // 2 - 100, 400, width // 2 + 100, 600], fill=(0, 150, 50))
        draw.line([(width // 2 - 40, 500), (width // 2 - 10, 530), (width // 2 + 50, 470)], fill="white", width=10)
        draw.text((width // 2, 700), "You paid", fill="white", font=font_reg, anchor="mm")
        draw.text((width // 2, 800), f"${amount}", fill="white", font=font_big, anchor="mm")
        draw.line([(80, 1000), (width - 80, 1000)], fill=(100, 150, 200), width=2)
        draw.text((80, 1050), "Sent to", fill=(180, 200, 220), font=font_small)
        draw.text((80, 1100), sender_name, fill="white", font=font_reg)
        draw.text((80, 1200), "Transaction ID", fill=(180, 200, 220), font=font_small)
        draw.text((80, 1250), f"PAY-{random.randint(1000000, 9999999)}", fill="white", font=font_reg)

    out = temp_path(f"payment_{platform}_{message_id}.jpg")
    img.save(out, "JPEG", quality=95)
    return out
