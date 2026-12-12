import ios_mockups


def create_payment_receipt(platform: str, amount: str, sender_name: str, message_id: int) -> str:
    """Генерирует фотореалистичный iPhone 16 Pro / iOS 18 чек оплаты (Сбер, Т-Банк, Kaspi, Stripe, PayPal) без Chromium."""
    return ios_mockups.render_payment_receipt_pillow(platform, amount, sender_name, message_id)
