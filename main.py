
import csv
import io
import json
import logging
import math
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from src.strategy import (
    evaluate_multi_tf_signals,
    get_latest_price_and_range,
)
from src.telegram_alert import send_telegram_message


# =========================================================
# FENIX PAPER RESEARCH SCANNER - V2
# =========================================================

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

CSV_FILE = DATA_DIR / "signals_log.csv"
STATE_FILE = DATA_DIR / "signal_state.json"
NIFTY200_CACHE = DATA_DIR / "nifty200_symbols.json"
DIAGNOSTICS_FILE = DATA_DIR / "scanner_diagnostics.json"

IST = timezone(timedelta(hours=5, minutes=30))
UTC = timezone.utc

TIMEFRAMES = ["5m", "20m", "1h"]
COOLDOWN_HOURS = 2
CACHE_MAX_AGE_DAYS = 30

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
# GENERAL HELPERS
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


def atomic_json_write(path, data):
    temp = path.with_suffix(".tmp")

    with temp.open("w", encoding="utf-8") as file:
        json.dump(
            data,
            file,
            indent=2,
            ensure_ascii=False,
        )

    os.replace(temp, path)


# =========================================================
# STOCK SYMBOL NORMALIZATION
# =========================================================

def normalize_symbol(value):
    if not value:
        return None

    symbol = str(value).strip().upper()

    symbol = symbol.replace("\ufeff", "")
    symbol = symbol.replace('"', "")
    symbol = symbol.replace("'", "")

    if not symbol:
        return None

    if symbol.endswith(".NS"):
        symbol = symbol[:-3]

    if symbol.endswith(".BO"):
        return None

    if not re.fullmatch(r"[A-Z0-9&_-]{1,30}", symbol):
        return None

    # Ignore accidental header values.
    if symbol in (
        "SYMBOL",
        "TICKER",
        "COMPANY",
        "NAME",
        "SECURITY",
    ):
        return None

    return symbol + ".NS"


# =========================================================
# NIFTY 200 CSV PARSER
# =========================================================

def parse_nifty_csv(content):

    if isinstance(content, bytes):
        content = content.decode(
            "utf-8-sig",
            errors="replace",
        )

    content = content.lstrip("\ufeff")

    if not content.strip():
        raise ValueError("Empty CSV response")

    # Reject HTML error pages.
    if "<html" in content[:1000].lower():
        raise ValueError("Server returned HTML instead of CSV")

    sample = content[:4096]

    try:
        dialect = csv.Sniffer().sniff(
            sample,
            delimiters=",;\t|",
        )
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(
        io.StringIO(content),
        dialect=dialect,
    )

    if not reader.fieldnames:
        raise ValueError("CSV headers missing")

    headers = {
        str(name).strip().replace("\ufeff", "").lower(): name
        for name in reader.fieldnames
        if name
    }

    possible_columns = [
        "symbol",
        "ticker",
        "security symbol",
        "tradingsymbol",
    ]

    symbol_column = None

    for candidate in possible_columns:
        if candidate in headers:
            symbol_column = headers[candidate]
            break

    if symbol_column is None:
        raise ValueError(
            f"Symbol column not found: {reader.fieldnames}"
        )

    symbols = set()

    for row in reader:
        symbol = normalize_symbol(
            row.get(symbol_column)
        )

        if symbol:
            symbols.add(symbol)

    result = sorted(symbols)

    if not 150 <= len(result) <= 200:
        raise ValueError(
            f"Unexpected NIFTY 200 count: {len(result)}"
        )

    return result


# =========================================================
# CACHE VALIDATION
# =========================================================

def load_valid_cache():

    if not NIFTY200_CACHE.exists():
        logger.warning("NIFTY 200 cache does not exist")
        return None

    try:
        with NIFTY200_CACHE.open(
            "r",
            encoding="utf-8",
        ) as file:
            data = json.load(file)

        symbols = data.get("symbols", [])
        updated = datetime.fromisoformat(
            data["updated_at"]
        )

        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)

        age = datetime.now(UTC) - updated

        if not 150 <= len(symbols) <= 200:
            raise ValueError("Invalid cached symbol count")

        if age < timedelta(0):
            raise ValueError("Cache timestamp is in the future")

        if age > timedelta(days=CACHE_MAX_AGE_DAYS):
            raise ValueError("NIFTY cache expired")

        normalized = sorted({
            normalize_symbol(x)
            for x in symbols
            if normalize_symbol(x)
        })

        if not 150 <= len(normalized) <= 200:
            raise ValueError("Invalid normalized cache")

        logger.warning(
            "Using cached NIFTY 200 list: %d stocks",
            len(normalized),
        )

        return normalized

    except Exception:
        logger.exception("Cache validation failed")
        return None


# =========================================================
# OFFICIAL NIFTY 200 WATCHLIST
# =========================================================

def load_nifty200_watchlist():

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/120 Safari/537.36"
        ),
        "Accept": "text/csv,text/plain,*/*",
        "Referer": "https://www.niftyindices.com/",
        "Origin": "https://www.niftyindices.com",
    }

    try:
        response = requests.get(
            NIFTY200_URL,
            headers=headers,
            timeout=(10, 30),
        )

        response.raise_for_status()

        symbols = parse_nifty_csv(
            response.content
        )

        cache_data = {
            "updated_at": datetime.now(UTC).isoformat(),
            "source": NIFTY200_URL,
            "symbols": symbols,
        }

        atomic_json_write(
            NIFTY200_CACHE,
            cache_data,
        )

        logger.info(
            "Official NIFTY 200 loaded: %d stocks",
            len(symbols),
        )

        return symbols

    except Exception:
        logger.exception(
            "Official NIFTY 200 download or parsing failed"
        )

    cached = load_valid_cache()

    if cached:
        return cached

    raise RuntimeError(
        "NIFTY 200 unavailable: official download failed "
        "and no valid cache exists. Scanner cannot continue."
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
            encoding="utf-8-sig",
        ) as file:
            return list(csv.DictReader(file))

    except Exception:
        logger.exception("Signal CSV read failed")
        raise


def write_csv(rows):

    temp = CSV_FILE.with_suffix(".tmp")

    with temp.open(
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

    os.replace(temp, CSV_FILE)

    logger.info("Signal history saved")


# =========================================================
# STATE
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

        if not isinstance(data, dict):
            raise ValueError("Invalid state format")

        return data

    except Exception:
        logger.exception("State file read failed")
        raise


def save_state(state):
    atomic_json_write(STATE_FILE, state)


# =========================================================
# MARKET HOURS
# =========================================================

def is_market_open(symbol, now_ist):

    if not symbol.endswith(".NS"):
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
            logger.info("Telegram delivery confirmed")
            return True

        logger.error(
            "Telegram delivery was not confirmed"
        )

        return False

    except Exception:
        logger.exception("Telegram delivery failed")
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

    return rr > 0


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
# OPEN POSITION MONITOR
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
                for x in (last_price, high_price, low_price)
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

        # Conservative rule: SL has priority
        # when both levels are touched in one candle.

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

        message = (
            "<b>FENIX PAPER EXIT REPORT</b>\n\n"
            f"<b>Stock:</b> {symbol}\n"
            f"<b>Side:</b> {side}\n"
            f"<b>Result:</b> {status}\n"
            f"<b>Entry:</b> {entry:.2f}\n"
            f"<b>Exit:</b> {exit_price:.2f}\n"
            f"<b>Price movement:</b> {pnl_pct:+.2f}%\n\n"
            "<i>Paper research only. "
            "Fees and slippage excluded.</i>"
        )

        notify_telegram(message)

        logger.info(
            "Paper position closed: %s | %s | %.2f%%",
            symbol,
            status,
            pnl_pct,
        )

    return updated


# =========================================================
# DIAGNOSTICS
# =========================================================

def save_diagnostics(data):

    data["updated_at_utc"] = datetime.now(
        UTC
    ).isoformat()

    atomic_json_write(
        DIAGNOSTICS_FILE,
        data,
    )


# =========================================================
# MAIN SCANNER
# =========================================================

def main():

    now_utc = datetime.now(UTC)
    now_ist = now_utc.astimezone(IST)

    diagnostics = {
        "status": "STARTED",
        "stocks_in_watchlist": 0,
        "stocks_scanned": 0,
        "stocks_skipped_market_closed": 0,
        "evaluation_errors": 0,
        "empty_signal_results": 0,
        "signals_generated": 0,
        "signals_rejected": 0,
        "cooldown_skipped": 0,
        "telegram_failed": 0,
        "telegram_sent": 0,
        "positions_closed": 0,
        "errors": [],
    }

    logger.info(
        "FENIX scanner started | IST: %s",
        now_ist.strftime("%Y-%m-%d %H:%M:%S"),
    )

    try:

        # 1. Load watchlist.
        watchlist = load_nifty200_watchlist()

        diagnostics["stocks_in_watchlist"] = len(
            watchlist
        )

        logger.info(
            "Total stocks selected: %d",
            len(watchlist),
        )

        # 2. Load history and state.
        rows = read_csv()
        state = load_state()

        # 3. Check existing paper positions.
        closed_before = sum(
            1 for row in rows
            if str(row.get("status", "")).upper()
            in ("STOP LOSS HIT", "TARGET HIT")
        )

        log_changed = check_open_positions(
            rows,
            now_utc,
            now_ist,
        )

        closed_after = sum(
            1 for row in rows
            if str(row.get("status", "")).upper()
            in ("STOP LOSS HIT", "TARGET HIT")
        )

        diagnostics["positions_closed"] = (
            closed_after - closed_before
        )

        # 4. Market status.
        if not any(
            is_market_open(symbol, now_ist)
            for symbol in watchlist
        ):

            diagnostics["status"] = "MARKET_CLOSED"

            logger.info(
                "Market closed or outside NSE session. "
                "No new signals evaluated."
            )

            if log_changed:
                write_csv(rows)

            save_state(state)
            save_diagnostics(diagnostics)
            return

        # 5. Scan stocks.
        for index, symbol in enumerate(
            watchlist,
            start=1,
        ):

            if not is_market_open(symbol, now_ist):

                diagnostics[
                    "stocks_skipped_market_closed"
                ] += 1

                continue

            diagnostics["stocks_scanned"] += 1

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

                if not signals:

                    diagnostics[
                        "empty_signal_results"
                    ] += 1

                    continue

            except Exception as exc:

                diagnostics[
                    "evaluation_errors"
                ] += 1

                diagnostics["errors"].append(
                    f"{symbol}: {str(exc)[:300]}"
                )

                logger.exception(
                    "Signal evaluation failed: %s",
                    symbol,
                )

                continue

            # 6. Validate signals.
            for sig in signals:

                diagnostics[
                    "signals_generated"
                ] += 1

                if not validate_signal(sig):

                    diagnostics[
                        "signals_rejected"
                    ] += 1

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

                    diagnostics[
                        "cooldown_skipped"
                    ] += 1

                    continue

                # 7. Telegram delivery.
                message = format_signal_message(
                    sig,
                    now_utc,
                )

                if not notify_telegram(message):

                    diagnostics[
                        "telegram_failed"
                    ] += 1

                    continue

                diagnostics[
                    "telegram_sent"
                ] += 1

                # 8. Save confirmed signal.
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

        # 9. Save records.
        if log_changed:
            write_csv(rows)

        save_state(state)

        diagnostics["status"] = "COMPLETED"

        logger.info(
            "FENIX SCAN SUMMARY | "
            "Watchlist: %d | "
            "Scanned: %d | "
            "No signal: %d | "
            "Errors: %d | "
            "Generated: %d | "
            "Rejected: %d | "
            "Cooldown: %d | "
            "Telegram sent: %d | "
            "Telegram failed: %d",
            diagnostics["stocks_in_watchlist"],
            diagnostics["stocks_scanned"],
            diagnostics["empty_signal_results"],
            diagnostics["evaluation_errors"],
            diagnostics["signals_generated"],
            diagnostics["signals_rejected"],
            diagnostics["cooldown_skipped"],
            diagnostics["telegram_sent"],
            diagnostics["telegram_failed"],
        )

        save_diagnostics(diagnostics)

        # Do not silently mark a completely failed scan
        # as a successful GitHub Actions run.
        if diagnostics["stocks_scanned"] == 0:
            raise RuntimeError(
                "Scanner completed without scanning any stocks"
            )

        if (
            diagnostics["evaluation_errors"]
            == diagnostics["stocks_scanned"]
        ):
            raise RuntimeError(
                "All stock evaluations failed"
            )

    except Exception as exc:

        diagnostics["status"] = "FAILED"
        diagnostics["errors"].append(str(exc)[:500])

        try:
            save_diagnostics(diagnostics)
        except Exception:
            logger.exception(
                "Could not save failure diagnostics"
            )

        logger.exception("FENIX scanner failed")

        raise


if __name__ == "__main__":
    main()
