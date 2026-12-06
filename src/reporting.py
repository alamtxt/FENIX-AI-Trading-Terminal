
import csv
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.telegram_alert import send_telegram_message

logger = logging.getLogger(__name__)

SIGNAL_FILE = Path("data/signals_log.csv")
IST = timezone(timedelta(hours=5, minutes=30))


def parse_timestamp(value):
    """Parse UTC/ISO timestamps and older UTC timestamp formats."""
    if not value:
        return None

    value = str(value).strip()

    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST)
    except (ValueError, TypeError):
        pass

    for fmt in (
        "%Y-%m-%d %H:%M UTC",
        "%Y-%m-%d %H:%M:%S UTC",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(value, fmt)
            return dt.replace(tzinfo=timezone.utc).astimezone(IST)
        except ValueError:
            continue

    return None


def load_signals():
    if not SIGNAL_FILE.exists():
        return []

    try:
        with SIGNAL_FILE.open(
            "r", newline="", encoding="utf-8"
        ) as file:
            return list(csv.DictReader(file))
    except (OSError, csv.Error):
        logger.exception("Could not read signal history")
        return []


def get_period_start(period, now):
    if period == "daily":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)

    if period == "weekly":
        start = now - timedelta(days=now.weekday())
        return start.replace(hour=0, minute=0, second=0, microsecond=0)

    if period == "monthly":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    raise ValueError("Period must be daily, weekly or monthly")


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

    except (TypeError, ValueError):
        return None

    return None


def build_report(period, now=None):
    if period not in ("daily", "weekly", "monthly"):
        raise ValueError("Invalid report period")

    now = now or datetime.now(IST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST)
    else:
        now = now.astimezone(IST)

    start = get_period_start(period, now)
    all_rows = load_signals()

    selected = []

    for row in all_rows:
        timestamp = parse_timestamp(row.get("timestamp_utc"))
        if timestamp and start <= timestamp <= now:
            selected.append(row)

    closed = [
        row for row in selected
        if str(row.get("status", "")).upper() != "OPEN"
        and row.get("exit_price")
    ]

    open_count = sum(
        1 for row in selected
        if str(row.get("status", "")).upper() == "OPEN"
    )

    returns = [
        result for row in closed
        if (result := calculate_trade_return(row)) is not None
    ]

    wins = sum(1 for result in returns if result > 0)
    losses = sum(1 for result in returns if result <= 0)

    win_rate = (
        wins / len(returns) * 100
        if returns else 0
    )

    total_return = sum(returns)

    best = max(returns) if returns else None
    worst = min(returns) if returns else None

    lines = [
        "📊 <b>FENIX PERFORMANCE REPORT</b>",
        "",
        f"<b>Period:</b> {period.upper()}",
        f"<b>From:</b> {start.strftime('%d-%m-%Y %H:%M IST')}",
        f"<b>To:</b> {now.strftime('%d-%m-%Y %H:%M IST')}",
        "",
        "━━━━━━━━━━━━━━━━━━",
        "<b>SIGNAL SUMMARY</b>",
        f"Total signals: {len(selected)}",
        f"Closed signals: {len(closed)}",
        f"Open signals: {open_count}",
        "",
        "<b>RESULT SUMMARY</b>",
        f"Winning outcomes: {wins}",
        f"Losing outcomes: {losses}",
        f"Win rate: {win_rate:.2f}%",
        f"Sum of trade returns: {total_return:+.2f}%",
    ]

    if best is not None:
        lines.append(f"Best trade return: {best:+.2f}%")

    if worst is not None:
        lines.append(f"Worst trade return: {worst:+.2f}%")

    lines.extend([
        "",
        "━━━━━━━━━━━━━━━━━━",
        "<i>Returns are simple per-trade percentages, not compounded portfolio returns.</i>",
        "<i>Fees, slippage and position sizing may not be included.</i>",
        "<i>Historical paper research only. No guaranteed results.</i>",
    ])

    return "\n".join(lines)


def send_report(period, now=None):
    try:
        message = build_report(period, now)
        return send_telegram_message(message)
    except Exception:
        logger.exception("Report generation failed: %s", period)
        return False


if __name__ == "__main__":
    import sys

    selected_period = (
        sys.argv[1].lower()
        if len(sys.argv) > 1 else "daily"
    )

    if selected_period not in ("daily", "weekly", "monthly"):
        raise SystemExit("Usage: python -m src.reporting daily|weekly|monthly")

    success = send_report(selected_period)

    if not success:
        raise SystemExit("Report delivery failed")

    print(f"{selected_period.title()} report sent")
