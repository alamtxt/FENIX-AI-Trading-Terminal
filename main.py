
import csv
import io
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from src.strategy import evaluate_multi_tf_signals
from src.telegram_alert import send_telegram_message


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

NSE_HOME_URL = "https://www.nseindia.com/"
NSE_NIFTY200_API = (
    "https://www.nseindia.com/api/equity-stockIndices"
    "?index=NIFTY%20200"
)

NIFTY_CSV_URLS = [
    "https://www.niftyindices.com/Index_Constituent/ind_nifty200list.csv",
    "https://www.niftyindices.com/IndexConstituent/ind_nifty200list.csv",
    "https://niftyindices.com/Index_Constituent/ind_nifty200list.csv",
    "https://niftyindices.com/IndexConstituent/ind_nifty200list.csv",
]

CSV_FIELDS = [
    "timestamp_utc", "symbol", "timeframe", "side",
    "score", "price", "stop_loss", "target",
    "rr_ratio", "reason", "status", "exit_price",
    "closed_at_utc"
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger("FENIX")


def safe_float(value, default=None):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def atomic_json_write(path, data):
    temp = path.with_suffix(path.suffix + ".tmp")

    with temp.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=2, ensure_ascii=False)

    os.replace(temp, path)


def normalize_symbol(value):
    if value is None:
        return None

    symbol = str(value).strip().upper()
    symbol = symbol.replace("\ufeff", "").replace('"', "")
    symbol = symbol.replace("'", "")

    if symbol.endswith(".NS"):
        symbol = symbol[:-3]

    if symbol.endswith(".BO"):
        return None

    if not re.fullmatch(r"[A-Z0-9&_-]{1,30}", symbol):
        return None

    if symbol in {
        "SYMBOL", "TICKER", "COMPANY", "NAME", "SECURITY",
        "NIFTY 200", "NIFTY200"
    }:
        return None

    return symbol + ".NS"


def validate_official_symbols(symbols, source_name):
    unique = sorted({
        normalized
        for value in symbols
        if (normalized := normalize_symbol(value))
    })

    if not 150 <= len(unique) <= 200:
        raise ValueError(
            f"{source_name}: expected 150-200 unique symbols, "
            f"received {len(unique)}"
        )

    return unique


def parse_nifty_csv(content):
    if isinstance(content, bytes):
        content = content.decode(
            "utf-8-sig",
            errors="replace"
        )

    content = content.lstrip("\ufeff")

    if not content.strip():
        raise ValueError("CSV response is empty")

    beginning = content[:2000].lower()

    if (
        "<html" in beginning
        or "<!doctype html" in beginning
        or beginning.strip().startswith("<")
    ):
        raise ValueError("HTML response received instead of CSV")

    try:
        dialect = csv.Sniffer().sniff(
            content[:4096],
            delimiters=",;\t|"
        )
    except csv.Error:
        dialect = csv.excel

    reader = csv.DictReader(
        io.StringIO(content),
        dialect=dialect
    )

    if not reader.fieldnames:
        raise ValueError("CSV headers missing")

    headers = {
        str(name).strip().replace("\ufeff", "").lower(): name
        for name in reader.fieldnames if name
    }

    symbol_column = None

    for candidate in (
        "symbol",
        "ticker",
        "security symbol",
        "tradingsymbol"
    ):
        if candidate in headers:
            symbol_column = headers[candidate]
            break

    if not symbol_column:
        raise ValueError(
            f"Symbol column missing. Headers: {reader.fieldnames}"
        )

    raw_symbols = [
        row.get(symbol_column)
        for row in reader
        if row.get(symbol_column)
    ]

    return validate_official_symbols(
        raw_symbols,
        "NIFTY Indices CSV"
    )


def parse_nse_index_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("NSE response is not a JSON object")

    records = payload.get("data")

    if not isinstance(records, list):
        raise ValueError("NSE response has no data list")

    raw_symbols = []

    for record in records:
        if not isinstance(record, dict):
            continue

        symbol = (
            record.get("symbol")
            or record.get("identifier")
        )

        if symbol:
            raw_symbols.append(symbol)

    raw_symbols = [
        value for value in raw_symbols
        if str(value).strip().upper() not in {
            "NIFTY 200",
            "NIFTY200"
        }
    ]

    return validate_official_symbols(
        raw_symbols,
        "NSE NIFTY 200 API"
    )


def save_official_cache(symbols, source):
    atomic_json_write(
        NIFTY200_CACHE,
        {
            "updated_at": datetime.now(UTC).isoformat(),
            "source": source,
            "universe_type": "OFFICIAL_NIFTY200",
            "count": len(symbols),
            "symbols": symbols
        }
    )


def load_valid_cache():
    if not NIFTY200_CACHE.exists():
        return None

    try:
        with NIFTY200_CACHE.open(
            "r",
            encoding="utf-8"
        ) as file:
            data = json.load(file)

        if not isinstance(data, dict):
            return None

        if data.get("universe_type") != "OFFICIAL_NIFTY200":
            logger.warning("Cache is not an official NIFTY 200 cache")
            return None

        updated = datetime.fromisoformat(data["updated_at"])

        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)

        age = datetime.now(UTC) - updated

        if age < timedelta(0):
            return None

        if age > timedelta(days=CACHE_MAX_AGE_DAYS):
            logger.warning("NIFTY 200 cache expired")
            return None

        symbols = validate_official_symbols(
            data.get("symbols", []),
            "Cached NIFTY 200"
        )

        if data.get("count") != len(symbols):
            logger.warning("Cache count mismatch")
            return None

        logger.info(
            "Official NIFTY cache loaded: %d stocks",
            len(symbols)
        )

        return symbols

    except Exception:
        logger.exception("Cache validation failed")
        return None


def create_session():
    session = requests.Session()

    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": (
            "text/html,application/json,text/csv,"
            "application/xhtml+xml,*/*"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Connection": "keep-alive"
    })

    return session


def request_with_retry(
    session,
    url,
    headers=None,
    timeout=(10, 30),
    attempts=3
):
    last_error = None

    for attempt in range(1, attempts + 1):
        try:
            response = session.get(
                url,
                headers=headers or {},
                timeout=timeout
            )

            response.raise_for_status()
            return response

        except requests.RequestException as exc:
            last_error = exc

            logger.warning(
                "Request attempt %d/%d failed: %s | %s",
                attempt,
                attempts,
                url,
                str(exc)[:180]
            )

            if attempt < attempts:
                time.sleep(attempt * 2)

    raise RuntimeError(
        f"Request failed after {attempts} attempts: {last_error}"
    )


def fetch_niftyindices_csv(session):
    failures = []

    for url in NIFTY_CSV_URLS:
        try:
            home_url = (
                "https://www.niftyindices.com/"
                if "niftyindices.com" in url
                else "https://niftyindices.com/"
            )

            try:
                request_with_retry(
                    session,
                    home_url,
                    headers={
                        "Accept": "text/html,*/*"
                    },
                    timeout=(10, 20),
                    attempts=2
                )
            except Exception as exc:
                logger.warning(
                    "NIFTY homepage bootstrap failed: %s",
                    str(exc)[:150]
                )

            response = request_with_retry(
                session,
                url,
                headers={
                    "Referer": home_url,
                    "Origin": home_url.rstrip("/"),
                    "Accept": "text/csv,text/plain,*/*",
                    "User-Agent": USER_AGENT
                },
                timeout=(10, 30),
                attempts=2
            )

            symbols = parse_nifty_csv(response.content)

            logger.info(
                "Official NIFTY CSV accepted: %d stocks | %s",
                len(symbols),
                url
            )

            return symbols

        except Exception as exc:
            message = f"{url}: {str(exc)[:200]}"
            failures.append(message)

            logger.warning(
                "NIFTY CSV endpoint failed: %s",
                message
            )

    raise RuntimeError(
        "All NIFTY CSV endpoints failed. "
        + " | ".join(failures)
    )


def fetch_nse_api(session):
    request_with_retry(
        session,
        NSE_HOME_URL,
        headers={
            "Accept": "text/html,*/*"
        },
        timeout=(10, 20),
        attempts=2
    )

    response = request_with_retry(
        session,
        NSE_NIFTY200_API,
        headers={
            "Referer": NSE_HOME_URL,
            "Accept": "application/json,text/plain,*/*",
            "X-Requested-With": "XMLHttpRequest",
            "User-Agent": USER_AGENT
        },
        timeout=(10, 30),
        attempts=2
    )

    content_type = response.headers.get(
        "Content-Type",
        ""
    ).lower()

    if (
        "json" not in content_type
        and not response.text.lstrip().startswith("{")
    ):
        raise ValueError("NSE returned non-JSON response")

    return parse_nse_index_payload(response.json())


def load_nifty200_watchlist():
    session = create_session()
    failures = []

    try:
        symbols = fetch_niftyindices_csv(session)

        save_official_cache(
            symbols,
            "NIFTY_INDICES_CSV"
        )

        return symbols, "OFFICIAL_NIFTY_INDICES_CSV"

    except Exception as exc:
        failures.append(
            f"NIFTY Indices CSV: {str(exc)[:300]}"
        )

        logger.warning(
            "NIFTY Indices CSV failed: %s",
            exc
        )

    try:
        symbols = fetch_nse_api(session)

        save_official_cache(
            symbols,
            "NSE_NIFTY200_API"
        )

        return symbols, "OFFICIAL_NSE_API"

    except Exception as exc:
        failures.append(
            f"NSE API: {str(exc)[:300]}"
        )

        logger.warning(
            "NSE API failed: %s",
            exc
        )

    cached = load_valid_cache()

    if cached:
        return cached, "OFFICIAL_CACHE"

    raise RuntimeError(
        "NIFTY 200 data unavailable. Both official sources "
        "failed and no valid official cache exists. "
        "Scanner stopped safely. "
        + " | ".join(failures)
    )


def read_csv():
    if not CSV_FILE.exists():
        return []

    with CSV_FILE.open(
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as file:
        return list(csv.DictReader(file))


def write_csv(rows):
    temp = CSV_FILE.with_suffix(".tmp")

    with temp.open(
        "w",
        newline="",
        encoding="utf-8"
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=CSV_FIELDS,
            extrasaction="ignore"
        )

        writer.writeheader()

        for row in rows:
            writer.writerow({
                field: row.get(field, "")
                for field in CSV_FIELDS
            })

    os.replace(temp, CSV_FILE)


def load_state():
    if not STATE_FILE.exists():
        return {}

    with STATE_FILE.open(
        "r",
        encoding="utf-8"
    ) as file:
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


def is_market_open(now_ist):
    if now_ist.weekday() >= 5:
        return False

    start = now_ist.replace(
        hour=9,
        minute=15,
        second=0,
        microsecond=0
    )

    end = now_ist.replace(
        hour=15,
        minute=30,
        second=0,
        microsecond=0
    )

    return start <= now_ist <= end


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
        value is not None and value > 0
        for value in (price, stop, target, rr)
    ):
        return False

    if side == "BUY" and not stop < price < target:
        return False

    if side == "SELL" and not target < price < stop:
        return False

    return rr > 0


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


def save_diagnostics(data):
    data["updated_at_utc"] = datetime.now(UTC).isoformat()
    atomic_json_write(DIAGNOSTICS_FILE, data)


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
        "timeframe_summary": {},
        "stock_details": {},
        "errors": []
    }

    try:
        logger.info(
            "FENIX scanner started | IST: %s",
            now_ist.strftime("%Y-%m-%d %H:%M:%S")
        )

        watchlist, watchlist_type = load_nifty200_watchlist()

        diagnostics["stocks_in_watchlist"] = len(watchlist)
        diagnostics["watchlist_type"] = watchlist_type

        logger.info(
            "Watchlist: %d | Type: %s",
            len(watchlist),
            watchlist_type
        )

        rows = read_csv()
        state = load_state()

        if not is_market_open(now_ist):
            diagnostics["status"] = "MARKET_CLOSED"

            logger.info(
                "Market closed. No new signals evaluated."
            )

            save_state(state)
            save_diagnostics(diagnostics)
            return

        for index, symbol in enumerate(
            watchlist,
            start=1
        ):
            diagnostics["stocks_scanned"] += 1

            logger.info(
                "[%d/%d] Scanning %s",
                index,
                len(watchlist),
                symbol
            )

            stock_diag = {}

            try:
                signals = evaluate_multi_tf_signals(
                    symbol,
                    TIMEFRAMES,
                    diagnostics=stock_diag
                )

                diagnostics["stock_details"][symbol] = stock_diag

            except Exception as exc:
                diagnostics["evaluation_errors"] += 1

                diagnostics["errors"].append(
                    f"{symbol}: {str(exc)[:250]}"
                )

                diagnostics["stock_details"][symbol] = {
                    "symbol": symbol,
                    "status": "ERROR",
                    "reason": str(exc)[:300]
                }

                logger.exception(
                    "Evaluation failed: %s",
                    symbol
                )

                continue

            timeframe_results = stock_diag.get(
                "timeframes",
                {}
            )

            for timeframe, result in timeframe_results.items():
                status = result.get(
                    "status",
                    "UNKNOWN"
                )

                summary = diagnostics[
                    "timeframe_summary"
                ].setdefault(timeframe, {})

                summary[status] = (
                    summary.get(status, 0) + 1
                )

            if not signals:
                diagnostics["empty_signal_results"] += 1
                continue

            for sig in signals:
                diagnostics["signals_generated"] += 1

                if not validate_signal(sig):
                    diagnostics["signals_rejected"] += 1

                    logger.warning(
                        "Invalid signal rejected: %s",
                        symbol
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
                    now_utc
                ):
                    diagnostics["cooldown_skipped"] += 1
                    continue

                message = format_signal_message(
                    sig,
                    now_utc
                )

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

        logger.info(
            "TIMEFRAME DIAGNOSTICS: %s",
            json.dumps(
                diagnostics["timeframe_summary"],
                ensure_ascii=False
            )
        )

        save_diagnostics(diagnostics)

        if diagnostics["stocks_scanned"] == 0:
            raise RuntimeError("No stocks were scanned")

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
                "Could not save diagnostics"
            )

        logger.exception("FENIX scanner failed")
        raise


if __name__ == "__main__":
    main()
