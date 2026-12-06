
import os
import html
import logging
import requests

logger = logging.getLogger(__name__)


def send_telegram_message(message):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        logger.error("Telegram secrets are missing")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"

    try:
        response = requests.post(
            url,
            json={
                "chat_id": chat_id,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            },
            timeout=20
        )

        if response.status_code != 200:
            logger.error("Telegram error: %s", response.text)
            return False

        return bool(response.json().get("ok"))

    except requests.RequestException:
        logger.exception("Telegram request failed")
        return False


def format_signal(signal):
    side = html.escape(str(signal["side"]))
    symbol = html.escape(str(signal["symbol"]))
    timeframe = html.escape(str(signal["timeframe"]))
    quality = html.escape(str(signal["quality"]))

    reasons = "\n".join(
        "• " + html.escape(str(reason))
        for reason in signal.get("reasons", [])
    )

    return (
        "<b>FENIX PAPER RESEARCH SIGNAL</b>\n\n"
        f"<b>Symbol:</b> {symbol}\n"
        f"<b>Timeframe:</b> {timeframe}\n"
        f"<b>Direction:</b> {side}\n"
        f"<b>Quality:</b> {quality}\n"
        f"<b>Score:</b> {signal['score']}/{signal['max_score']}\n"
        f"<b>Reference:</b> {signal['entry_reference']}\n"
        f"<b>Stop reference:</b> {signal['stop_loss_reference']}\n"
        f"<b>Target reference:</b> {signal['target_reference']}\n"
        f"<b>R:R:</b> {signal['rr_ratio']}\n\n"
        f"<b>Confirmations:</b>\n{reasons}\n\n"
        "<i>Research only. Not a guaranteed prediction or order instruction.</i>"
    )


def send_signal(signal):
    return send_telegram_message(format_signal(signal))
