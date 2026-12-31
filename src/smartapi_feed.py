
import logging
import os
import time
from datetime import datetime, timedelta
from threading import RLock
from zoneinfo import ZoneInfo

import pandas as pd
import pyotp
import requests

from SmartApi import SmartConnect

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

SCRIP_MASTER_URL = (
    "https://margincalculator.angelbroking.com/"
    "OpenAPI_File/files/OpenAPIScripMaster.json"
)

INTERVAL_MAP = {
    "5m": "FIVE_MINUTE",
    "1h": "ONE_HOUR",
    "1d": "ONE_DAY",
}

# Successful data is cached. Failed downloads are NOT cached.
_SCRIP_MAP = None
_SCRIP_MAP_LOCK = RLock()

# A failed login is never cached as a permanent None.
_SMART_CLIENT = None
_SMART_CLIENT_LOCK = RLock()


def env_value(*names):
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def _resolve_api_key():
    return env_value("ANGEL_API_KEY", "SMARTAPI_API_KEY")


def _resolve_client_code():
    return env_value(
        "ANGELONE_CLIENT_CODE",
        "SMARTAPI_CLIENT_ID"
    )


def _resolve_mpin():
    return env_value(
        "ANGELONE_MPIN",
        "SMARTAPI_MPIN"
    )


def _resolve_totp_secret():
    return env_value(
        "ANGELONE_TOTP_SECRET",
        "SMARTAPI_TOTP_SECRET"
    )


def has_smartapi_credentials():
    return all((
        _resolve_api_key(),
        _resolve_client_code(),
        _resolve_mpin(),
        _resolve_totp_secret(),
    ))


def _login_smart_client():
    if not has_smartapi_credentials():
        logger.error(
            "Angel One credentials are missing. "
            "Check repository secrets."
        )
        return None

    try:
        client = SmartConnect(
            api_key=_resolve_api_key()
        )

        totp = pyotp.TOTP(
            _resolve_totp_secret()
        ).now()

        response = client.generateSession(
            _resolve_client_code(),
            _resolve_mpin(),
            totp
        )

        if not isinstance(response, dict):
            logger.error(
                "Angel One login returned an invalid response."
            )
            return None

        if not response.get("status"):
            # Never print credentials or TOTP values.
            logger.error(
                "Angel One login failed: %s",
                response.get("message", "Unknown login error")
            )
            return None

        logger.info(
            "Angel One SmartAPI login successful."
        )
        return client

    except Exception:
        logger.exception(
            "Angel One authentication failed."
        )
        return None


def get_smart_client():
    global _SMART_CLIENT

    with _SMART_CLIENT_LOCK:
        if _SMART_CLIENT is not None:
            return _SMART_CLIENT

        _SMART_CLIENT = _login_smart_client()
        return _SMART_CLIENT


def clear_smartapi_session():
    global _SMART_CLIENT

    with _SMART_CLIENT_LOCK:
        _SMART_CLIENT = None

    logger.warning(
        "Angel One session cache cleared."
    )


def _load_nse_scrip_map():
    global _SCRIP_MAP

    with _SCRIP_MAP_LOCK:
        if _SCRIP_MAP:
            return _SCRIP_MAP

        for attempt in range(1, 4):
            try:
                response = requests.get(
                    SCRIP_MASTER_URL,
                    timeout=(10, 30),
                    headers={
                        "User-Agent": "Mozilla/5.0"
                    }
                )
                response.raise_for_status()

                records = response.json()

                if not isinstance(records, list):
                    raise ValueError(
                        "Invalid scrip master response format"
                    )

                mapping = {}

                for item in records:
                    if not isinstance(item, dict):
                        continue

                    if item.get("exch_seg") != "NSE":
                        continue

                    symbol = str(
                        item.get("symbol", "")
                    ).strip().upper()

                    token = str(
                        item.get("token", "")
                    ).strip()

                    if not symbol or not token:
                        continue

                    mapping[symbol] = token

                    if symbol.endswith("-EQ"):
                        mapping[symbol[:-3]] = token

                if not mapping:
                    raise ValueError(
                        "Scrip master contained no NSE tokens"
                    )

                _SCRIP_MAP = mapping

                logger.info(
                    "Angel One NSE token map loaded: %s entries",
                    len(mapping)
                )

                return _SCRIP_MAP

            except Exception:
                logger.exception(
                    "Scrip master download failed "
                    "(attempt %s/3).",
                    attempt
                )

                if attempt < 3:
                    time.sleep(attempt * 2)

        # Do not cache failure. A later call can retry.
        return {}


def resolve_nse_token(symbol):
    clean = (
        str(symbol)
        .upper()
        .replace(".NS", "")
        .replace("-EQ", "")
        .strip()
    )

    if not clean:
        return None

    mapping = _load_nse_scrip_map()

    return (
        mapping.get(clean)
        or mapping.get(f"{clean}-EQ")
    )


def _candles_to_df(candles):
    if not isinstance(candles, (list, tuple)) or not candles:
        return pd.DataFrame()

    rows = []

    for candle in candles:
        if not isinstance(candle, (list, tuple)):
            continue

        if len(candle) < 6:
            continue

        try:
            timestamp = pd.to_datetime(
                candle[0],
                errors="raise"
            )

            open_price = float(candle[1])
            high_price = float(candle[2])
            low_price = float(candle[3])
            close_price = float(candle[4])
            volume = float(candle[5])

            values = (
                open_price,
                high_price,
                low_price,
                close_price,
                volume,
            )

            if not all(pd.notna(v) for v in values):
                continue

            if min(
                open_price,
                high_price,
                low_price,
                close_price
            ) <= 0:
                continue

            if volume < 0:
                continue

            if high_price < max(
                open_price,
                low_price,
                close_price
            ):
                continue

            if low_price > min(
                open_price,
                high_price,
                close_price
            ):
                continue

            rows.append({
                "Datetime": timestamp,
                "Open": open_price,
                "High": high_price,
                "Low": low_price,
                "Close": close_price,
                "Volume": volume,
            })

        except (TypeError, ValueError, OverflowError):
            continue

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)

    df = df.drop_duplicates(
        subset=["Datetime"],
        keep="last"
    )

    df = df.sort_values("Datetime")
    df = df.set_index("Datetime")

    return df[
        ["Open", "High", "Low", "Close", "Volume"]
    ]


def _resample_20m(df):
    if df is None or df.empty:
        return pd.DataFrame()

    data = df.copy()

    try:
        if data.index.tz is None:
            data.index = data.index.tz_localize(IST)
        else:
            data.index = data.index.tz_convert(IST)
    except Exception:
        logger.exception(
            "Unable to normalize candle timestamps to IST."
        )
        return pd.DataFrame()

    rule_args = {
        "rule": "20min",
        "origin": "start_day",
        "offset": "15min",
        "label": "left",
        "closed": "left",
    }

    result = data.resample(**rule_args).agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    })

    counts = data["Close"].resample(
        "20min",
        origin="start_day",
        offset="15min",
        label="left",
        closed="left"
    ).count()

    # Keep only complete four-candle 20-minute intervals.
    result = result[counts == 4]

    return result.dropna()


def _is_auth_error(message):
    value = str(message or "").lower()

    keywords = (
        "token",
        "session",
        "unauthorized",
        "unauthorised",
        "jwt",
        "login",
        "authentication",
        "expired",
    )

    return any(word in value for word in keywords)


def _request_candles(client, params):
    try:
        response = client.getCandleData(params)
        return response, None

    except Exception as exc:
        return None, str(exc)


def fetch_smartapi_ohlcv(
    symbol,
    interval,
    lookback_days=10
):
    symbol = str(symbol).upper().strip()

    if not (
        symbol.endswith(".NS")
        or symbol.endswith("-EQ")
    ):
        logger.warning(
            "Unsupported NSE symbol format: %s",
            symbol
        )
        return None

    if interval not in (
        "5m",
        "20m",
        "1h",
        "1d"
    ):
        logger.error(
            "Unsupported interval: %s",
            interval
        )
        return None

    try:
        lookback_days = int(lookback_days)
    except (TypeError, ValueError):
        logger.error("Invalid lookback_days value.")
        return None

    if lookback_days < 1 or lookback_days > 365:
        logger.error(
            "lookback_days must be between 1 and 365."
        )
        return None

    token = resolve_nse_token(symbol)

    if not token:
        logger.warning(
            "Angel One NSE token not found: %s",
            symbol
        )
        return None

    requested_interval = (
        "5m" if interval == "20m" else interval
    )

    smart_interval = INTERVAL_MAP.get(
        requested_interval
    )

    if not smart_interval:
        return None

    now = datetime.now(IST)
    start = now - timedelta(
        days=max(lookback_days, 2)
    )

    params = {
        "exchange": "NSE",
        "symboltoken": token,
        "interval": smart_interval,
        "fromdate": start.strftime("%Y-%m-%d %H:%M"),
        "todate": now.strftime("%Y-%m-%d %H:%M"),
    }

    # First request, with one re-login attempt only if
    # the API reports an authentication/session problem.
    for attempt in range(2):
        client = get_smart_client()

        if client is None:
            return None

        response, exception_message = _request_candles(
            client,
            params
        )

        if exception_message:
            if attempt == 0 and _is_auth_error(
                exception_message
            ):
                logger.warning(
                    "Possible expired SmartAPI session. "
                    "Trying one fresh login."
                )
                clear_smartapi_session()
                continue

            logger.error(
                "Angel One candle request error for %s %s: %s",
                symbol,
                interval,
                exception_message
            )
            return None

        if not isinstance(response, dict):
            logger.warning(
                "Invalid Angel One candle response for %s.",
                symbol
            )
            return None

        if not response.get("status"):
            message = response.get(
                "message",
                "Unknown candle API error"
            )

            if attempt == 0 and _is_auth_error(message):
                logger.warning(
                    "Angel One session rejected. "
                    "Trying one fresh login."
                )
                clear_smartapi_session()
                continue

            logger.warning(
                "Angel One candle request failed for %s %s: %s",
                symbol,
                interval,
                message
            )
            return None

        df = _candles_to_df(
            response.get("data") or []
        )

        if df.empty:
            logger.warning(
                "No valid Angel One candles for %s %s.",
                symbol,
                interval
            )
            return None

        if interval == "20m":
            df = _resample_20m(df)

        if df.empty:
            logger.warning(
                "No complete candles after processing %s %s.",
                symbol,
                interval
            )
            return None

        df = df[
            ~df.index.duplicated(keep="last")
        ].sort_index()

        logger.info(
            "Angel One data received: %s %s, %s candles.",
            symbol,
            interval,
            len(df)
        )

        return df

    return None
