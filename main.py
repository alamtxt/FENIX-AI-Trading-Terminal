
import csv
import json
import logging
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from src.strategy import (
    evaluate_multi_tf_signals,
    get_latest_price_and_range,
)
from src.telegram_alert import send_telegram_message


# =========================================================
# FENIX NIFTY 200 PAPER RESEARCH SCANNER
# =========================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

CSV_FILE = DATA_DIR / "signals_log.csv"
STATE_FILE = DATA_DIR / "signal_state.json"
NIFTY200_CACHE = DATA_DIR / "nifty200_symbols.json"

IST = timezone(timedelta(hours=5, minutes=30))
UTC = timezone.utc

TIMEFRAMES = ["5m", "20m", "1h"]
COOLDOWN_HOURS = 2

NIFTY200_URL = (
    "https://www.niftyindices.com/Index_Constituent/"
    "ind_nifty200list.csv"
)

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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("FENIX")


# =========================================================
# NUMBER VALIDATION
# =========================================================

def safe_float(value, default=None):
    try:
        number = float(value)

        if not math.isfinite(number):
            return default

        return number

    except (TypeError, ValueError, OverflowError):
        return default


def valid_price(value):
    number = safe_float(value)
    return number is not None and number > 0


# =========================================================
# NIFTY 200 STOCK LIST
# =========================================================

def load_nifty200_watchlist():

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/csv,*/*",
        "Referer": "https://www.niftyindices.com/",
    }

    try:
        response = requests.get(
            NIFTY200_URL,
            headers=headers,
            timeout=25,
        )

        response.raise_for_status()

        reader = csv.DictReader(response.text.splitlines())

        symbols = []

        for row in reader:
            symbol = str(
                row.get("Symbol", "")
            ).strip().upper()

            if symbol and symbol.isalnum():
                symbols.append(symbol + ".NS")

        symbols = sorted(set(symbols))

        if not 150 <= len(symbols) <= 200:
            raise ValueError(
                f"Unexpected NIFTY 200 count: {len(symbols)}"
            )

        cache_data = {
            "updated_at": datetime.now(UTC).isoformat(),
            "symbols": symbols,
        }

        temp_file = NIFTY200_CACHE.with_suffix(".tmp")

        with temp_file.open(
            "w",
            encoding="utf-8",
        ) as file:
            json.dump(
                cache_data,
                file,
                indent=2,
            )

        os.replace(temp_file, NIFTY200_CACHE)

        logger.info(
            "Official NIFTY 200 list loaded: %d stocks",
            len(symbols),
        )

        return symbols

    except Exception:
        logger.exception(
            "Official NIFTY 200 download failed"
        )

        if not NIFTY200_CACHE.exists():
            raise RuntimeError(
                "NIFTY 200 list unavailable and no cache exists"
            )

        try:
            with NIFTY200_CACHE.open(
                "r",
                encoding="utf-8",
            ) as file:
                cached = json.load(file)

            updated_at = datetime.fromisoformat(
                cached["updated_at"]
            )

            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=UTC)

            age = datetime.now(UTC) - updated_at

            symbols = cached.get("symbols", [])

            if (
                age <= timedelta(days=7)
                and 150 <= len(symbols) <= 200
            ):
                logger.warning(
                    "Using cached NIFTY 200 list: %d stocks",
                    len(symbols),
                )

                return symbols

        except Exception:
            logger.exception(
                "NIFTY 200 cache read failed"
            )

        raise RuntimeError(
            "No valid NIFTY 200 list available"
        )


# =========================================================
# CSV HISTORY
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

            return list(csv.DictReader(file))

    except (OSError, csv.Error):
        logger.exception("CSV read failed")
        return []


def write_csv(rows):

    temp_file = CSV_FILE.with_suffix(".tmp")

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


# =========================================================
# STATE MANAGEMENT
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
        logger.exception("State file read failed")
        return {}


def save_state(state):

    temp_file = STATE_FILE.with_suffix(".tmp")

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


# =========================================================
# MARKET HOURS
# =========================================================

def is_market_open(symbol, now_ist):

    if not str(symbol).endswith(".NS"):
        return False

    if now_ist.weekday() >= 5:
        return False

    start = now_ist.replace(
        hour=9,
        minute=15,
        second=0,
        microsecond=0,
    )

    end = now_ist.replace(
        hour=15,
        minute=30,
        second=0,
        microsecond=0,
    )

    return start <= now_ist <= end


# =========================================================
# TELEGRAM
# =========================================================

def notify_telegram(message):

    try:
        result = send_telegram_message(message)

        if result is True:
            return True

        logger.error(
            "Telegram delivery not confirmed"
        )

        return False

    except Exception:
        logger.exception(
            "Telegram send failed"
        )

        return False


# =========================================================
# COOLDOWN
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
        logger.warning(
            "Invalid cooldown timestamp: %s",
            key,
        )

        return False


# =========================================================
# SIGNAL VALIDATION
# =========================================================

def validate_signal(sig):

    side = str(
        getattr(sig, "side", "")
    ).upper()

    if side not in ("BUY", "SELL"):
        return False

    price = safe_float(
        getattr(sig, "price", None)
    )

    stop = safe_float(
        getattr(sig, "stop_loss", None)
    )

    target = safe_float(
        getattr(sig, "target", None)
    )

    rr = safe_float(
        getattr(sig, "rr_ratio", None)
    )

    if not all(
        valid_price(x)
        for x in (price, stop, target, rr)
    ):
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
# SIGNAL MESSAGE
# =========================================================

def format_signal_message(sig, now_utc):

    side = str(sig.side).upper()

    emoji = "🟢" if side == "BUY" else "🔴"

    return (
        "<b>FENIX NIFTY 200 PAPER RESEARCH</b>\n\n"
        f"<b>Stock:</b> {sig.symbol}\n"
        f"<b>Timeframe:</b> {sig.timeframe}\n"
        f"<b>Direction:</b> {emoji} {side}\n"
        f"<b>Score:</b> {sig.score}/{sig.max_score}\n\n"
        f"<b>Reference price:</b> {sig.price:.2f}\n"
        f"<b>Research stop:</b> {sig.stop_loss:.2f}\n"
        f"<b>Research target:</b> {sig.target:.2f}\n"
        f"<b>Reward/Risk:</b> 1:{sig.rr_ratio:.2f}\n\n"
        f"<b>Reason:</b>\n{sig.reason}\n\n"
        f"<b>Time UTC:</b> "
        f"{now_utc.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        "<i>Educational paper research only. "
        "Score is not a probability or guarantee.</i>"
    )


# =========================================================
# PAPER POSITION MONITOR
# =========================================================

def check_open_positions(rows, now_utc, now_ist):

    updated = False

    for row in rows:

        if str(
            row.get("status", "")
        ).upper() != "OPEN":
            continue

        symbol = str(
            row.get("symbol", "")
        ).strip()

        side = str(
            row.get("side", "")
        ).upper()

        if not is_market_open(symbol, now_ist):
            continue

        if side not in ("BUY", "SELL"):
            continue

        entry = safe_float(row.get("price"))
        sl = safe_float(row.get("stop_loss"))
        tp = safe_float(row.get("target"))

        if not all(
            valid_price(x)
            for x in (entry, sl, tp)
        ):
            continue

        try:
            latest = get_latest_price_and_range(symbol)

            if latest is None:
                continue

            last_price, high_price, low_price = latest

            if not all(
                valid_price(x)
                for x in (
                    last_price,
                    high_price,
                    low_price,
                )
            ):
                continue

            if high_price < low_price:
                continue

        except Exception:
            logger.exception(
                "Position price check failed: %s",
                symbol,
            )

            continue

        status = None
        exit_price = None

        # Conservative same-candle rule:
        # stop loss takes priority if both levels are touched.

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
            pnl_pct = (
                (exit_price - entry) / entry
            ) * 100

        else:
            pnl_pct = (
                (entry - exit_price) / entry
            ) * 100

        row["status"] = status
        row["exit_price"] = f"{exit_price:.2f}"
        row["closed_at_utc"] = now_utc.isoformat()

        updated = True

        emoji = "🟢" if pnl_pct > 0 else "🔴"

        message = (
            "<b>FENIX PAPER EXIT REPORT</b>\n\n"
            f"<b>Stock:</b> {symbol}\n"
            f"<b>Side:</b> {side}\n"
            f"<b>Result:</b> {status}\n"
            f"<b>Entry reference:</b> {entry:.2f}\n"
            f"<b>Exit reference:</b> {exit_price:.2f}\n"
            f"<b>Price movement:</b> "
            f"{emoji} {pnl_pct:+.2f}%\n\n"
            "<i>Paper research only. "
            "Fees and slippage excluded.</i>"
        )

        notify_telegram(message)

        logger.info(
            "Paper position closed: %s | %s",
            symbol,
            status,
        )

    return updated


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

    # Load official NIFTY 200 list.
    try:
        watchlist = load_nifty200_watchlist()

    except Exception:
        logger.exception(
            "NIFTY 200 list unavailable; scanner stopped"
        )
        return

    logger.info(
        "Total stocks selected: %d",
        len(watchlist),
    )

    rows = read_csv()
    state = load_state()

    log_changed = check_open_positions(
        rows,
        now_utc,
        now_ist,
    )

    signals_sent = 0
    signals_rejected = 0
    stocks_scanned = 0

    # Scan all NIFTY 200 stocks.
    for index, symbol in enumerate(
        watchlist,
        start=1,
    ):

        if not is_market_open(symbol, now_ist):
            continue

        stocks_scanned += 1

        logger.info(
            "[%d/%d] Scanning %s",
            index,
            len(watchlist),
            symbol,
        )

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
                signals_rejected += 1

                logger.warning(
                    "Invalid signal rejected: %s",
                    symbol,
                )

                continue

            key = (
                f"{sig.symbol}:"
                f"{sig.timeframe}:"
                f"{str(sig.side).upper()}"
            )

            if in_cooldown(
                state,
                key,
                now_utc,
            ):
                continue

            message = format_signal_message(
                sig,
                now_utc,
            )

            if not notify_telegram(message):
                logger.warning(
                    "Signal delivery failed: %s",
                    symbol,
                )
                continue

            signals_sent += 1

            rows.append({
                "timestamp_utc": now_utc.isoformat(),
                "symbol": sig.symbol,
                "timeframe": sig.timeframe,
                "side": str(sig.side).upper(),
                "score": (
                    f"{sig.score}/{sig.max_score}"
                ),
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

    if log_changed:
        write_csv(rows)

    save_state(state)

    logger.info(
        "FENIX scan completed | "
        "Stocks scanned: %d | "
        "Alerts sent: %d | "
        "Rejected: %d",
        stocks_scanned,
        signals_sent,
        signals_rejected,
    )


if __name__ == "__main__":
    main()
