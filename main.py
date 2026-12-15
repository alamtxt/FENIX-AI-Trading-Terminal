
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
NIFTY200_CACHE = DATA_DIR / "nifty200_symbols.json"
TEST_WATCHLIST_FILE = DATA_DIR / "test_watchlist.json"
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
    "timestamp_utc", "symbol", "timeframe", "side",
    "score", "price", "stop_loss", "target",
    "rr_ratio", "reason", "status", "exit_price",
    "closed_at_utc"
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("FENIX")


# =========================================================
# GENERAL HELPERS
# =========================================================

def safe_float(value, default=None):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def atomic_json_write(path, data):
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)
    os.replace(temp, path)


def normalize_symbol(value):
    if not value:
        return None

    symbol = str(value).strip().upper()
    symbol = symbol.replace("\ufeff", "").replace('"', "").replace("'", "")

    if symbol.endswith(".NS"):
        symbol = symbol[:-3]

    if symbol.endswith(".BO"):
        return None

    if not re.fullmatch(r"[A-Z0-9&_-]{1,30}", symbol):
        return None

    if symbol in {
        "SYMBOL", "TICKER", "COMPANY", "NAME", "SECURITY"
    }:
        return None

    return symbol + ".NS"


# =========================================================
# OFFICIAL NIFTY 200 CSV PARSER
# =========================================================

def parse_nifty_csv(content):
    if isinstance(content, bytes):
        content = content.decode("utf-8-sig", errors="replace")

    content = content.lstrip("\ufeff")

    if not content.strip() or "<html" in content[:1000].lower():
        raise ValueError("Empty or HTML response instead of CSV")

    try:
        dialect = csv.Sniffer().sniff(
            content[:4096], delimiters=",;\t|"
        )
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(io.StringIO(content), dialect=dialect)

    if not reader.fieldnames:
        raise ValueError("CSV headers missing")

    headers = {
        str(name).strip().replace("\ufeff", "").lower(): name
        for name in reader.fieldnames if name
    }

    symbol_column = None
    for candidate in (
        "symbol", "ticker", "security symbol", "tradingsymbol"
    ):
        if candidate in headers:
            symbol_column = headers[candidate]
            break

    if not symbol_column:
        raise ValueError("Symbol column not found")

    symbols = sorted({
        symbol
        for row in reader
        if (symbol := normalize_symbol(row.get(symbol_column)))
    })

    if not 150 <= len(symbols) <= 200:
        raise ValueError(f"Unexpected NIFTY 200 count: {len(symbols)}")

    return symbols


# =========================================================
# OFFICIAL CACHE
# =========================================================

def load_valid_cache():
    if not NIFTY200_CACHE.exists():
        return None

    try:
        with NIFTY200_CACHE.open("r", encoding="utf-8") as file:
            data = json.load(file)

        updated = datetime.fromisoformat(data["updated_at"])
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)

        age = datetime.now(UTC) - updated
        symbols = sorted({
            normalize_symbol(x)
            for x in data.get("symbols", [])
            if normalize_symbol(x)
        })

        if age < timedelta(0) or age > timedelta(days=CACHE_MAX_AGE_DAYS):
            return None

        if not 150 <= len(symbols) <= 200:
            return None

        logger.info("Official NIFTY cache loaded: %d stocks", len(symbols))
        return symbols

    except Exception:
        logger.exception("Official cache validation failed")
        return None


# =========================================================
# LIMITED TEST WATCHLIST
# =========================================================

def load_test_watchlist():
    if not TEST_WATCHLIST_FILE.exists():
        return None

    with TEST_WATCHLIST_FILE.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if data.get("universe_type") != (
        "LIMITED_TEST_WATCHLIST_NOT_OFFICIAL_NIFTY200"
    ):
        raise ValueError("Test watchlist type is not explicitly identified")

    raw_symbols = data.get("symbols", [])

    if not isinstance(raw_symbols, list):
        raise ValueError("Test watchlist symbols must be a list")

    symbols = sorted({
        symbol
        for symbol in raw_symbols
        if (symbol := normalize_symbol(symbol))
    })

    if not 1 <= len(symbols) <= 100:
        raise ValueError("Test watchlist must contain 1 to 100 valid symbols")

    declared_count = data.get("count")
    if declared_count != len(symbols):
        logger.warning(
            "Test watchlist count mismatch: declared=%s actual=%d",
            declared_count, len(symbols)
        )

    logger.warning(
        "LIMITED TEST MODE: using %d symbols. "
        "This is NOT the official NIFTY 200 list.",
        len(symbols)
    )
    return symbols


# =========================================================
# WATCHLIST LOADER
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
            timeout=(10, 30)
        )
        response.raise_for_status()

        symbols = parse_nifty_csv(response.content)

        atomic_json_write(NIFTY200_CACHE, {
            "updated_at": datetime.now(UTC).isoformat(),
            "source": NIFTY200_URL,
            "symbols": symbols
        })

        logger.info("Official NIFTY 200 loaded: %d stocks", len(symbols))
        return symbols

    except Exception:
        logger.exception("Official NIFTY 200 download failed")

    cached = load_valid_cache()
    if cached:
        return cached

    test_symbols = load_test_watchlist()
    if test_symbols:
        return test_symbols

    raise RuntimeError(
        "No usable watchlist: official download failed, "
        "no valid cache and no valid test watchlist."
    )


# =========================================================
# CSV HISTORY
# =========================================================

def read_csv():
    if not CSV_FILE.exists():
        return []

    with CSV_FILE.open(
        "r", newline="", encoding="utf-8-sig"
    ) as file:
        return list(csv.DictReader(file))


def write_csv(rows):
    temp = CSV_FILE.with_suffix(".tmp")

    with temp.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file, fieldnames=CSV_FIELDS, extrasaction="ignore"
        )
        writer.writeheader()

        for row in rows:
            writer.writerow({
                field: row.get(field, "")
                for field in CSV_FIELDS
            })

    os.replace(temp, CSV_FILE)


# =========================================================
# STATE AND COOLDOWN
# =========================================================

def load_state():
    if not STATE_FILE.exists():
        return {}

    with STATE_FILE.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Invalid signal state")

    return data


def save_state(state):
    atomic_json_write(STATE_FILE, state)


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

        return (
            now_utc - last_dt.astimezone(UTC)
        ) < timedelta(hours=COOLDOWN_HOURS)

    except (ValueError, TypeError):
        return False


# =========================================================
# MARKET HOURS
# =========================================================

def is_market_open(now_ist):
    if now_ist.weekday() >= 5:
        return False

    start = now_ist.replace(
        hour=9, minute=15, second=0, microsecond=0
    )
    end = now_ist.replace(
        hour=15, minute=30, second=0, microsecond=0
    )

    return start <= now_ist <= end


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

    if not all(
        x is not None and x > 0
        for x in (price, stop, target, rr)
    ):
        return False

    if side == "BUY" and not stop < price < target:
        return False

    if side == "SELL" and not target < price < stop:
        return False

    return rr > 0


# =========================================================
# TELEGRAM
# =========================================================

def notify_telegram(message):
    try:
        result = send_telegram_message(message)
        if result is True:
            logger.info("Telegram delivery confirmed")
            return True

        logger.error("Telegram delivery not confirmed")
        return False

    except Exception:
        logger.exception("Telegram delivery failed")
        return False


def format_signal_message(sig, now_utc):
    side = str(sig.side).upper()
    emoji = "🟢" if side == "BUY" else "🔴"

    return (
        "<b>FENIX PAPER RESEARCH SIGNAL</b>\n\n"
        f"<b>Stock:</b> {sig.symbol}\n"
        f"<b>Timeframe:</b> {sig.timeframe}\n"
        f"<b>Direction:</b> {emoji} {side}\n"
        f"<b>Score:</b> {sig.score}/{sig.max_score}\n"
        f"<b>Reference price:</b> {sig.price:.2f}\n"
        f"<b>Research stop:</b> {sig.stop_loss:.2f}\n"
        f"<b>Research target:</b> {sig.target:.2f}\n"
        f"<b>Reward/Risk:</b> 1:{sig.rr_ratio:.2f}\n\n"
        f"<b>Reason:</b>\n{sig.reason}\n"
        f"<b>Time UTC:</b> {now_utc.isoformat()}\n\n"
        "<i>Educational paper research only. "
        "Score is not a probability or guarantee.</i>"
    )


# =========================================================
# DIAGNOSTICS
# =========================================================

def save_diagnostics(data):
    data["updated_at_utc"] = datetime.now(UTC).isoformat()
    atomic_json_write(DIAGNOSTICS_FILE, data)


# =========================================================
# MAIN
# =========================================================

def main():
    now_utc = datetime.now(UTC)
    now_ist = now_utc.astimezone(IST)

    diagnostics = {
        "status": "STARTED",
        "watchlist_type": "UNKNOWN",
        "stocks_in_watchlist": 0,
        "stocks_scanned": 0,
        "empty_signal_results": 0,
        "evaluation_errors": 0,
        "signals_generated": 0,
        "signals_rejected": 0,
        "cooldown_skipped": 0,
        "telegram_sent": 0,
        "telegram_failed": 0,
        "errors": []
    }

    try:
        logger.info(
            "FENIX scanner started | IST: %s",
            now_ist.strftime("%Y-%m-%d %H:%M:%S")
        )

        watchlist = load_nifty200_watchlist()
        diagnostics["stocks_in_watchlist"] = len(watchlist)

        if TEST_WATCHLIST_FILE.exists():
            try:
                test_data = json.loads(
                    TEST_WATCHLIST_FILE.read_text(encoding="utf-8")
                )
                if (
                    test_data.get("universe_type")
                    == "LIMITED_TEST_WATCHLIST_NOT_OFFICIAL_NIFTY200"
                    and not load_valid_cache()
                ):
                    diagnostics["watchlist_type"] = "LIMITED_TEST"
            except Exception:
                pass

        if diagnostics["watchlist_type"] == "UNKNOWN":
            diagnostics["watchlist_type"] = "OFFICIAL_OR_CACHE"

        logger.info(
            "Watchlist: %d | Type: %s",
            len(watchlist), diagnostics["watchlist_type"]
        )

        rows = read_csv()
        state = load_state()

        if not is_market_open(now_ist):
            diagnostics["status"] = "MARKET_CLOSED"
            logger.info("Market closed. No new signals evaluated.")
            save_state(state)
            save_diagnostics(diagnostics)
            return

        for index, symbol in enumerate(watchlist, start=1):
            diagnostics["stocks_scanned"] += 1
            logger.info(
                "[%d/%d] Scanning %s",
                index, len(watchlist), symbol
            )

            try:
                signals = evaluate_multi_tf_signals(
                    symbol, TIMEFRAMES
                )
            except Exception as exc:
                diagnostics["evaluation_errors"] += 1
                diagnostics["errors"].append(
                    f"{symbol}: {str(exc)[:250]}"
                )
                logger.exception("Evaluation failed: %s", symbol)
                continue

            if not signals:
                diagnostics["empty_signal_results"] += 1
                continue

            for sig in signals:
                diagnostics["signals_generated"] += 1

                if not validate_signal(sig):
                    diagnostics["signals_rejected"] += 1
                    logger.warning("Invalid signal rejected: %s", symbol)
                    continue

                key = (
                    f"{sig.symbol}:"
                    f"{sig.timeframe}:"
                    f"{str(sig.side).upper()}"
                )

                if in_cooldown(state, key, now_utc):
                    diagnostics["cooldown_skipped"] += 1
                    continue

                message = format_signal_message(sig, now_utc)

                if not notify_telegram(message):
                    diagnostics["telegram_failed"] += 1
                    continue

                diagnostics["telegram_sent"] += 1

                rows.append({
                    "timestamp_utc": now_utc.isoformat(),
                    "symbol": sig.symbol,
                    "timeframe": sig.timeframe,
                    "side": str(sig.side).upper(),
                    "score": f"{sig.score}/{sig.max_score}",
                    "price": f"{sig.price:.2f}",
                    "stop_loss": f"{sig.stop_loss:.2f}",
                    "target": f"{sig.target:.2f}",
                    "rr_ratio": f"{sig.rr_ratio:.2f}",
                    "reason": sig.reason,
                    "status": "PAPER_RESEARCH",
                    "exit_price": "",
                    "closed_at_utc": ""
                })

                state[key] = now_utc.isoformat()

        write_csv(rows)
        save_state(state)

        diagnostics["status"] = "COMPLETED"

        logger.info(
            "FENIX SUMMARY | Watchlist=%d | Scanned=%d | "
            "NoSignal=%d | Errors=%d | Generated=%d | "
            "Rejected=%d | TelegramSent=%d | TelegramFailed=%d",
            diagnostics["stocks_in_watchlist"],
            diagnostics["stocks_scanned"],
            diagnostics["empty_signal_results"],
            diagnostics["evaluation_errors"],
            diagnostics["signals_generated"],
            diagnostics["signals_rejected"],
            diagnostics["telegram_sent"],
            diagnostics["telegram_failed"]
        )

        save_diagnostics(diagnostics)

        if diagnostics["stocks_scanned"] == 0:
            raise RuntimeError("No stocks were scanned")

        if (
            diagnostics["evaluation_errors"]
            == diagnostics["stocks_scanned"]
        ):
            raise RuntimeError("All stock evaluations failed")

    except Exception as exc:
        diagnostics["status"] = "FAILED"
        diagnostics["errors"].append(str(exc)[:500])

        try:
            save_diagnostics(diagnostics)
        except Exception:
            logger.exception("Could not save diagnostics")

        logger.exception("FENIX scanner failed")
        raise


if __name__ == "__main__":
    main()
