
import csv
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.strategy import evaluate_multi_tf_signals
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
# FILE HELPERS
# =========================================================

def read_csv():
    if not CSV_FILE.exists():
        return []

    try:
        with CSV_FILE.open(
            "r",
            newline="",
            encoding="utf-8"
        ) as file:
            return list(csv.DictReader(file))

    except Exception as exc:
        logger.exception("CSV read failed: %s", exc)
        return []


def write_csv(rows):
    temp_file = CSV_FILE.with_suffix(".tmp")

    try:
        with temp_file.open(
            "w",
            newline="",
            encoding="utf-8"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=CSV_FIELDS
            )

            writer.writeheader()

            for row in rows:
                writer.writerow({
                    field: row.get(field, "")
                    for field in CSV_FIELDS
                })

        os.replace(temp_file, CSV_FILE)

    except Exception:
        logger.exception("CSV write failed")
        raise


def load_state():
    if not STATE_FILE.exists():
        return {}

    try:
        with STATE_FILE.open(
            "r",
            encoding="utf-8"
        ) as file:
            data = json.load(file)

        return data if isinstance(data, dict) else {}

    except Exception as exc:
        logger.warning("State file read failed: %s", exc)
        return {}


def save_state(state):
    temp_file = STATE_FILE.with_suffix(".tmp")

    with temp_file.open(
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(state, file, indent=2)

    os.replace(temp_file, STATE_FILE)


# =========================================================
# MARKET SESSION CHECK
# =========================================================

def is_market_open(symbol, now_ist):
    if not symbol.endswith(".NS"):
        return False

    if now_ist.weekday() >= 5:
        return False

    market_start = now_ist.replace(
        hour=9,
        minute=15,
        second=0,
        microsecond=0
    )

    market_end = now_ist.replace(
        hour=15,
        minute=30,
        second=0,
        microsecond=0
    )

    return market_start <= now_ist <= market_end


# =========================================================
# PRICE VALIDATION
# =========================================================

def valid_price(value):
    try:
        number = float(value)
        return number > 0
    except (TypeError, ValueError):
        return False


# =========================================================
# EXIT CHECK
# =========================================================

def check_open_positions(rows, now_utc):
    updated = False

    for row in rows:

        if row.get("status") != "OPEN":
            continue

        symbol = row.get("symbol", "")
        side = row.get("side", "").upper()

        try:
            entry = float(row["price"])
            sl = float(row["stop_loss"])
            tp = float(row["target"])
        except (KeyError, TypeError, ValueError):
            logger.warning(
                "Invalid position record: %s",
                symbol
            )
            continue

        if entry <= 0 or sl <= 0 or tp <= 0:
            continue

        try:
            from src.strategy import get_latest_price_and_range

            latest = get_latest_price_and_range(symbol)

            if latest is None:
                continue

            last_price, high_price, low_price = latest

            if not all(
                valid_price(x)
                for x in [last_price, high_price, low_price]
            ):
                continue

        except Exception as exc:
            logger.warning(
                "Exit price fetch failed %s: %s",
                symbol,
                exc
            )
            continue

        status = None
        exit_price = None

        # Conservative same-candle rule:
        # Stop loss gets priority if both levels are touched.

        if side == "BUY":

            if low_price <= sl:
                status = "STOP LOSS HIT 🛑"
                exit_price = sl

            elif high_price >= tp:
                status = "TARGET HIT 🎯"
                exit_price = tp

        elif side == "SELL":

            if high_price >= sl:
                status = "STOP LOSS HIT 🛑"
                exit_price = sl

            elif low_price <= tp:
                status = "TARGET HIT 🎯"
                exit_price = tp

        if status is None:
            continue

        if side == "BUY":
            pnl_pct = ((exit_price - entry) / entry) * 100
        else:
            pnl_pct = ((entry - exit_price) / entry) * 100

        closed_at = now_utc.isoformat()

        row["status"] = status
        row["exit_price"] = f"{exit_price:.2f}"
        row["closed_at_utc"] = closed_at

        updated = True

        emoji = "🟢" if pnl_pct > 0 else "🔴"

        message = (
            f"<b>FENIX PAPER EXIT REPORT</b>\n\n"
            f"<b>Symbol:</b> {symbol}\n"
            f"<b>Timeframe:</b> {row.get('timeframe', '')}\n"
            f"<b>Side:</b> {side}\n"
            f"<b>Result:</b> {status}\n"
            f"<b>Entry:</b> {entry:.2f}\n"
            f"<b>Exit:</b> {exit_price:.2f}\n"
            f"<b>Price movement:</b> {emoji} {pnl_pct:+.2f}%\n\n"
            f"<i>Paper research result only. "
            f"Excludes fees and slippage.</i>"
        )

        send_telegram_message(message)

        logger.info(
            "Position closed: %s %s %s",
            symbol,
            side,
            status
        )

    return updated


# =========================================================
# SIGNAL COOLDOWN
# =========================================================

def in_cooldown(state, key, now_utc):
    last_time = state.get(key)

    if not last_time:
        return False

    try:
        last_dt = datetime.fromisoformat(
            last_time.replace("Z", "+00:00")
        )

        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=UTC)

        return (
            now_utc - last_dt
        ) < timedelta(hours=COOLDOWN_HOURS)

    except (ValueError, TypeError):
        return False


# =========================================================
# SIGNAL MESSAGE
# =========================================================

def format_signal_message(sig, now_utc):
    side = str(sig.side).upper()

    if side == "BUY":
        emoji = "🟢"
    else:
        emoji = "🔴"

    return (
        f"<b>FENIX PAPER RESEARCH SIGNAL</b>\n\n"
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
        f"<i>Educational paper research only. "
        f"Score is not a probability or guaranteed outcome.</i>"
    )


# =========================================================
# MAIN SCANNER
# =========================================================

def main():

    now_utc = datetime.now(UTC)
    now_ist = now_utc.astimezone(IST)

    logger.info(
        "FENIX scanner started | IST %s",
        now_ist.strftime("%Y-%m-%d %H:%M")
    )

    rows = read_csv()
    state = load_state()

    # First update already-open paper records.
    log_changed = check_open_positions(
        rows,
        now_utc
    )

    signals_sent = 0

    for symbol in WATCHLIST:

        if not is_market_open(symbol, now_ist):
            logger.info(
                "%s: market closed or outside session",
                symbol
            )
            continue

        try:
            signals = evaluate_multi_tf_signals(
                symbol,
                TIMEFRAMES
            )

        except Exception as exc:
            logger.exception(
                "Signal evaluation failed for %s: %s",
                symbol,
                exc
            )
            continue

        if not signals:
            continue

        for sig in signals:

            key = (
                f"{sig.symbol}:"
                f"{sig.timeframe}:"
                f"{sig.side}"
            )

            if in_cooldown(state, key, now_utc):
                logger.info(
                    "%s %s is in cooldown",
                    sig.symbol,
                    sig.timeframe
                )
                continue

            # Validate signal values before recording.
            if not all(
                valid_price(x)
                for x in [
                    sig.price,
                    sig.stop_loss,
                    sig.target
                ]
            ):
                logger.warning(
                    "Invalid signal values: %s",
                    sig.symbol
                )
                continue

            message = format_signal_message(
                sig,
                now_utc
            )

            sent = send_telegram_message(message)

            if not sent:
                logger.warning(
                    "Telegram send failed for %s",
                    sig.symbol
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
                "Paper signal recorded: %s %s %s",
                sig.symbol,
                sig.timeframe,
                sig.side
            )

    if log_changed:
        write_csv(rows)

    save_state(state)

    logger.info(
        "Scanner finished | Paper alerts sent: %d",
        signals_sent
    )


if __name__ == "__main__":
    main()
