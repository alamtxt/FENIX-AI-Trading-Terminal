import os
import requests
import logging

logger = logging.getLogger(__name__)


def send_telegram_message(text: str) -> bool:
    """Send HTML formatted message to Telegram."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        logger.error("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing.")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    try:
        resp = requests.post(url, json=payload, timeout=20)
        if resp.status_code == 200 and resp.json().get("ok"):
            logger.info("Telegram notification delivered successfully.")
            return True
        logger.error("Telegram API Error %s: %s", resp.status_code, resp.text)
        return False
    except Exception as e:
        logger.exception("Failed to dispatch Telegram alert: %s", e)
        return False
