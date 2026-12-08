
import csv
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.strategy import (
    evaluate_multi_tf_signals,
    get_latest_price_and_range,
)
from src.telegram_alert import send_telegram_message


# =========================================================
# FENIX PAPER RESEARCH SCANNER
# =========================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

DATA_DIR.mkdir(parents=True, exist_ok=True)

CSV_FILE = DATA_DIR / "signals_log.csv"
STATE_FILE = DATA_DIR / "signal_state.json"

IST = timezone(timedelta(hours=5, minutes=30))
UTC = timezone.utc

TIMEFRAMES = ["5m", "20m", "1h"]
COOLDOWN_HOURS = 2

CSV_FIELDS = [
    "timestamp_utc",
    "symbol",
    "timeframe",
    "side",
    "score",
    "price",
    "stop_loss",
    "target",
    "rr_ratio",
    "reason",
    "status",
    "exit_price",
    "closed_at_utc",
]

WATCHLIST = [
    "RELIANCE.NS",
    "HDFCBANK.NS",
    "ICICIBANK.NS",
    "SBIN.NS",
    "AXISBANK.NS",
    "KOTAKBANK.NS",
    "INFY.NS",
    "TCS.NS",
    "WIPRO.NS",
    "HCLTECH.NS",
    "LT.NS",
    "ITC.NS",
    "TATAMOTORS.NS",
    "TATASTEEL.NS",
    "BHARTIARTL.NS",
    "MARUTI.NS",
    "SUNPHARMA.NS",
    "NTPC.NS",
    "POWERGRID.NS",
    "ONGC.NS",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("FENIX")


# =========================================================
# VALIDATION HELPERS
# =========================================================

def valid_price(value):
    try:
        number = float(value)
        return number > 0 and number < float("inf")
    except (TypeError, ValueError, OverflowError):
        return False


def safe_float(value, default=None):
    try:
        number = float(value)
        if number != number or abs(number) == float("inf"):
            return default
        return number
    except (TypeError, ValueError, OverflowError):
        return default


# =========================================================
# CSV HELPERS
# =========================================================

def read_csv():
    if not CSV_FILE.exists():
        return []

    try:
        with CSV_FILE.open(
            "r",
            newline="",
            encoding="utf-8",
        ) as file:
            reader = csv.DictReader(file)
            return list(reader)

    except (OSError, csv.Error):
        logger.exception("Signal CSV read failed")
        return []


def write_csv(rows):
    temp_file = CSV_FILE.with_suffix(".tmp")

    try:
        with temp_file.open(
            "w",
            newline="",
            encoding="utf-8",
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=CSV_FIELDS,
                extrasaction="ignore",
            )

            writer.writeheader()

            for row in rows:
                writer.writerow({
                    field: row.get(field, "")
                    for field in CSV_FIELDS
                })

        os.replace(temp_file, CSV_FILE)
        logger.info("Signal history saved")

    except OSError:
        logger.exception("Signal CSV write failed")
        raise


# =========================================================
# STATE HELPERS
# =========================================================

def load_state():
    if not STATE_FILE.exists():
        return {}

    try:
        with STATE_FILE.open(
            "r",
            encoding="utf-8",
        ) as file:
            data = json.load(file)

        return data if isinstance(data, dict) else {}

    except (OSError, json.JSONDecodeError):
        logger.exception("Signal state could not be read")
        return {}


def save_state(state):
    temp_file = STATE_FILE.with_suffix(".tmp")

    try:
        with temp_file.open(
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                state,
                file,
                indent=2,
                ensure_ascii=False,
            )

        os.replace(temp_file, STATE_FILE)

    except OSError:
        logger.exception("Signal state save failed")
        raise


# =========================================================
# MARKET SESSION
# =========================================================

def is_market_open(symbol, now_ist):
    """
    NSE cash-market session check.
    Exchange holidays are not included in this basic check.
    """

    if not str(symbol).endswith(".NS"):
        return False

    if now_ist.weekday() >= 5:
        return False

    market_start = now_ist.replace(
        hour=9,
        minute=15,
        second=0,
        microsecond=0,
    )

    market_end = now_ist.replace(
        hour=15,
        minute=30,
        second=0,
        microsecond=0,
    )

    return market_start <= now_ist <= market_end


# =========================================================
# TELEGRAM HELPERS
# =========================================================

def notify_telegram(message):
    try:
        result = send_telegram_message(message)

        if result is True:
            return True

        logger.error("Telegram did not confirm delivery")
        return False

    except Exception:
        logger.exception("Telegram notification exception")
        return False


# =========================================================
# SIGNAL COOLDOWN
# =========================================================

def in_cooldown(state, key, now_utc):
    last_time = state.get(key)

    if not last_time:
        return False

    try:
        last_dt = datetime.fromisoformat(
            str(last_time).replace("Z", "+00:00")
        )

        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=UTC)

        last_dt = last_dt.astimezone(UTC)

        return (
            now_utc - last_dt
        ) < timedelta(hours=COOLDOWN_HOURS)

    except (ValueError, TypeError):
        logger.warning("Invalid cooldown timestamp: %s", key)
        return False


# =========================================================
# SIGNAL FORMATTING
# =========================================================

def format_signal_message(sig, now_utc):
    side = str(sig.side).upper()

    emoji = "🟢" if side == "BUY" else "🔴"

    return (
        "<b>FENIX PAPER RESEARCH SIGNAL</b>\n\n"
        f"<b>Symbol:</b> {sig.symbol}\n"
        f"<b>Timeframe:</b> {sig.timeframe}\n"
        f"<b>Direction:</b> {emoji} {side}\n"
        f"<b>Confluence score:</b> "
        f"{sig.score}/{sig.max_score}\n\n"
        f"<b>Reference price:</b> {sig.price:.2f}\n"
        f"<b>Research stop:</b> {sig.stop_loss:.2f}\n"
        f"<b>Research target:</b> {sig.target:.2f}\n"
        f"<b>Reward/risk:</b> 1:{sig.rr_ratio:.2f}\n\n"
        f"<b>Reasons:</b>\n{sig.reason}\n\n"
        f"<b>Time UTC:</b> "
        f"{now_utc.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        "<i>Educational paper research only. "
        "Score is not a probability or guaranteed outcome.</i>"
    )


# =========================================================
# PAPER POSITION EXIT CHECK
# =========================================================

def check_open_positions(rows, now_utc, now_ist):
    """
    Do not evaluate exits outside the NSE session.
    Use the latest completed candle supplied by strategy.py.
    """

    updated = False

    for row in rows:

        if str(row.get("status", "")).upper() != "OPEN":
            continue

        symbol = str(row.get("symbol", "")).strip()
        side = str(row.get("side", "")).upper()

        # Important: do not use stale candles after market close.
        if not is_market_open(symbol, now_ist):
            logger.info(
                "Exit check skipped outside market session: %s",
                symbol,
            )
            continue

        if side not in ("BUY", "SELL"):
            logger.warning(
                "Invalid position side: %s",
                symbol,
            )
            continue

        entry = safe_float(row.get("price"))
        sl = safe_float(row.get("stop_loss"))
        tp = safe_float(row.get("target"))

        if not all(valid_price(x) for x in (entry, sl, tp)):
            logger.warning(
                "Invalid position prices: %s",
                symbol,
            )
            continue

        try:
            latest = get_latest_price_and_range(symbol)

            if latest is None:
                logger.warning(
                    "No completed candle available: %s",
                    symbol,
                )
                continue

            last_price, high_price, low_price = latest

            if not all(
                valid_price(x)
                for x in (last_price, high_price, low_price)
            ):
                logger.warning(
                    "Invalid candle values: %s",
                    symbol,
                )
                continue

            if high_price < low_price:
                logger.warning(
                    "Invalid candle range: %s",
                    symbol,
                )
                continue

        except Exception:
            logger.exception(
                "Exit price fetch failed: %s",
                symbol,
            )
            continue

        status = None
        exit_price = None

        # Conservative rule:
        # If SL and target are both touched in the same candle,
        # count the paper result as Stop Loss first.

        if side == "BUY":

            if low_price <= sl:
                status = "STOP LOSS HIT"
                exit_price = sl

            elif high_price >= tp:
                status = "TARGET HIT"
                exit_price = tp

        else:

            if high_price >= sl:
                status = "STOP LOSS HIT"
                exit_price = sl

            elif low_price <= tp:
                status = "TARGET HIT"
                exit_price = tp

        if status is None:
            continue

        if side == "BUY":
            pnl_pct = ((exit_price - entry) / entry) * 100
        else:
            pnl_pct = ((entry - exit_price) / entry) * 100

        row["status"] = status
        row["exit_price"] = f"{exit_price:.2f}"
        row["closed_at_utc"] = now_utc.isoformat()

        updated = True

        emoji = "🟢" if pnl_pct > 0 else "🔴"

        message = (
            "<b>FENIX PAPER EXIT REPORT</b>\n\n"
            f"<b>Symbol:</b> {symbol}\n"
            f"<b>Timeframe:</b> {row.get('timeframe', '')}\n"
            f"<b>Side:</b> {side}\n"
            f"<b>Result:</b> {status}\n"
            f"<b>Entry reference:</b> {entry:.2f}\n"
            f"<b>Exit reference:</b> {exit_price:.2f}\n"
            f"<b>Price movement:</b> {emoji} {pnl_pct:+.2f}%\n\n"
            "<i>Paper research result only. "
            "Fees and slippage are excluded.</i>"
        )

        if not notify_telegram(message):
            logger.error(
                "Paper exit Telegram notification failed: %s",
                symbol,
            )

        logger.info(
            "Paper position closed: %s | %s | %s",
            symbol,
            side,
            status,
        )

    return updated


# =========================================================
# SIGNAL VALIDATION
# =========================================================

def validate_signal(sig):
    side = str(getattr(sig, "side", "")).upper()

    if side not in ("BUY", "SELL"):
        return False

    price = safe_float(getattr(sig, "price", None))
    stop = safe_float(getattr(sig, "stop_loss", None))
    target = safe_float(getattr(sig, "target", None))
    rr = safe_float(getattr(sig, "rr_ratio", None))

    if not all(valid_price(x) for x in (price, stop, target, rr)):
        return False

    if side == "BUY":
        if not stop < price < target:
            return False
    else:
        if not target < price < stop:
            return False

    if rr <= 0:
        return False

    return True


# =========================================================
# MAIN SCANNER
# =========================================================

def main():

    now_utc = datetime.now(UTC)
    now_ist = now_utc.astimezone(IST)

    logger.info(
        "FENIX scanner started | IST: %s",
        now_ist.strftime("%Y-%m-%d %H:%M:%S"),
    )

    rows = read_csv()
    state = load_state()

    # First update existing paper positions.
    log_changed = check_open_positions(
        rows,
        now_utc,
        now_ist,
    )

    signals_sent = 0
    signals_rejected = 0

    for symbol in WATCHLIST:

        if not is_market_open(symbol, now_ist):
            logger.info(
                "%s: market closed or outside session",
                symbol,
            )
            continue

        try:
            signals = evaluate_multi_tf_signals(
                symbol,
                TIMEFRAMES,
            )

        except Exception:
            logger.exception(
                "Signal evaluation failed: %s",
                symbol,
            )
            continue

        if not signals:
            continue

        for sig in signals:

            if not validate_signal(sig):
                logger.warning(
                    "Signal rejected by validation: %s",
                    symbol,
                )
                signals_rejected += 1
                continue

            key = (
                f"{sig.symbol}:"
                f"{sig.timeframe}:"
                f"{sig.side}"
            )

            if in_cooldown(state, key, now_utc):
                logger.info(
                    "%s %s %s is in cooldown",
                    sig.symbol,
                    sig.timeframe,
                    sig.side,
                )
                continue

            message = format_signal_message(
                sig,
                now_utc,
            )

            sent = notify_telegram(message)

            # Only record the signal after successful delivery.
            if not sent:
                logger.warning(
                    "Signal not recorded because Telegram failed: %s",
                    sig.symbol,
                )
                continue

            signals_sent += 1

            rows.append({
                "timestamp_utc": now_utc.isoformat(),
                "symbol": sig.symbol,
                "timeframe": sig.timeframe,
                "side": sig.side,
                "score": f"{sig.score}/{sig.max_score}",
                "price": f"{sig.price:.2f}",
                "stop_loss": f"{sig.stop_loss:.2f}",
                "target": f"{sig.target:.2f}",
                "rr_ratio": f"{sig.rr_ratio:.2f}",
                "reason": sig.reason,
                "status": "OPEN",
                "exit_price": "",
                "closed_at_utc": "",
            })

            state[key] = now_utc.isoformat()
            log_changed = True

            logger.info(
                "Paper signal recorded: %s | %s | %s",
                sig.symbol,
                sig.timeframe,
                sig.side,
            )

    # Save updated paper history.
    if log_changed:
        write_csv(rows)

    save_state(state)

    logger.info(
        "FENIX scanner finished | "
        "Paper alerts sent: %d | "
        "Rejected signals: %d",
        signals_sent,
        signals_rejected,
    )


if __name__ == "__main__":
    main()
