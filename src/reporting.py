
import csv
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.telegram_alert import send_telegram_message

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
SIGNAL_FILE = BASE_DIR / "data" / "signals_log.csv"

IST = timezone(timedelta(hours=5, minutes=30))
UTC = timezone.utc

VALID_PERIODS = ("daily", "weekly", "monthly")
CLOSED_STATUSES = {"CLOSED", "EXITED", "COMPLETED"}


def parse_timestamp(value):
    if not value:
        return None

    value = str(value).strip()

    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(IST)
    except (ValueError, TypeError):
        pass

    formats = (
        "%Y-%m-%d %H:%M UTC",
        "%Y-%m-%d %H:%M:%S UTC",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    )

    for fmt in formats:
        try:
            dt = datetime.strptime(value, fmt)
            return dt.replace(tzinfo=UTC).astimezone(IST)
        except ValueError:
            continue

    return None


def load_signals():
    if not SIGNAL_FILE.exists():
        return []

    try:
        with SIGNAL_FILE.open(
            "r",
            newline="",
            encoding="utf-8-sig"
        ) as file:
            return list(csv.DictReader(file))

    except (OSError, csv.Error):
        logger.exception("Could not read signal history")
        return []


def get_period_start(period, now):
    if period == "daily":
        return now.replace(
            hour=0, minute=0, second=0, microsecond=0
        )

    if period == "weekly":
        start = now - timedelta(days=now.weekday())
        return start.replace(
            hour=0, minute=0, second=0, microsecond=0
        )

    if period == "monthly":
        return now.replace(
            day=1, hour=0, minute=0, second=0, microsecond=0
        )

    raise ValueError("Invalid report period")


def in_period(value, start, end):
    timestamp = parse_timestamp(value)
    return timestamp is not None and start <= timestamp <= end


def calculate_trade_return(row):
    try:
        entry = float(row.get("price", 0))
        exit_price = float(row.get("exit_price", 0))
        side = str(row.get("side", "")).upper()

        if entry <= 0 or exit_price <= 0:
            return None

        if side == "BUY":
            return (exit_price - entry) / entry * 100

        if side == "SELL":
            return (entry - exit_price) / entry * 100

    except (TypeError, ValueError, OverflowError):
        return None

    return None


def build_report(period, now=None):
    period = str(period).lower().strip()

    if period not in VALID_PERIODS:
        raise ValueError(
            "Period must be daily, weekly or monthly"
        )

    now = now or datetime.now(IST)

    if now.tzinfo is None:
        now = now.replace(tzinfo=IST)
    else:
        now = now.astimezone(IST)

    start = get_period_start(period, now)
    all_rows = load_signals()

    # Research signals generated during this period.
    generated = [
        row for row in all_rows
        if in_period(row.get("timestamp_utc"), start, now)
    ]

    # Only explicitly recorded open positions.
    tracked_open = [
        row for row in all_rows
        if (
            str(row.get("status", "")).upper() == "OPEN"
            and in_period(row.get("timestamp_utc"), start, now)
        )
    ]

    # Only explicitly recorded closed outcomes.
    closed = [
        row for row in all_rows
        if (
            str(row.get("status", "")).upper() in CLOSED_STATUSES
            and row.get("exit_price")
            and in_period(row.get("closed_at_utc"), start, now)
        )
    ]

    returns = [
        result
        for row in closed
        if (result := calculate_trade_return(row)) is not None
    ]

    wins = sum(1 for result in returns if result > 0)
    losses = sum(1 for result in returns if result <= 0)

    win_rate = (
        wins / len(returns) * 100
        if returns else None
    )

    total_return = sum(returns)

    lines = [
        "📊 <b>FENIX PERFORMANCE REPORT</b>",
        "",
        f"<b>Period:</b> {period.upper()}",
        f"<b>From:</b> {start.strftime('%d-%m-%Y %H:%M IST')}",
        f"<b>To:</b> {now.strftime('%d-%m-%Y %H:%M IST')}",
        "",
        "━━━━━━━━━━━━━━━━━━",
        "<b>RESEARCH SIGNAL ACTIVITY</b>",
        f"New research signals: {len(generated)}",
        f"Tracked open records: {len(tracked_open)}",
        "",
        "━━━━━━━━━━━━━━━━━━",
        "<b>RECORDED OUTCOMES</b>",
        f"Closed records: {len(closed)}",
        f"Valid outcome calculations: {len(returns)}",
    ]

    if returns:
        lines.extend([
            f"Winning outcomes: {wins}",
            f"Losing outcomes: {losses}",
            f"Win rate: {win_rate:.2f}%",
            f"Sum of trade returns: {total_return:+.2f}%",
            f"Best recorded outcome: {max(returns):+.2f}%",
            f"Worst recorded outcome: {min(returns):+.2f}%",
        ])
    else:
        lines.extend([
            "Win rate: N/A",
            "No valid closed outcomes recorded.",
        ])

    lines.extend([
        "",
        "━━━━━━━━━━━━━━━━━━",
        "<i>The scanner currently records paper research signals.</i>",
        "<i>Open-position and exit tracking require recorded "
        "OPEN/CLOSED status and exit data.</i>",
        "<i>Returns exclude fees, slippage and position sizing.</i>",
        "<i>Historical research only. No guaranteed results.</i>",
    ])

    return "\n".join(lines)


def send_report(period, now=None):
    try:
        message = build_report(period, now)
        sent = send_telegram_message(message)

        if not sent:
            logger.error(
                "Telegram report delivery failed: %s",
                period
            )

        return sent

    except Exception:
        logger.exception(
            "Report generation failed: %s",
            period
        )
        return False


if __name__ == "__main__":
    import sys

    period = (
        sys.argv[1].lower()
        if len(sys.argv) > 1 else "daily"
    )

    if period not in VALID_PERIODS:
        raise SystemExit(
            "Usage: python -m src.reporting daily|weekly|monthly"
        )

    if not send_report(period):
        raise SystemExit("Report delivery failed")

    print(f"{period.title()} report sent successfully")
