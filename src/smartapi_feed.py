import logging
import os
from datetime import datetime, timedelta
from functools import lru_cache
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
    "1d": "ONE_DAY"
}


def env_value(*names):
    for name in names:
        value = os.getenv(name, "").strip()

        if value:
            return value

    return ""


def _resolve_api_key():
    return env_value(
        "ANGEL_API_KEY",
        "SMARTAPI_API_KEY"
    )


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
    return all([
        _resolve_api_key(),
        _resolve_client_code(),
        _resolve_mpin(),
        _resolve_totp_secret()
    ])


@lru_cache(maxsize=1)
def _load_nse_scrip_map():
    try:
        response = requests.get(
            SCRIP_MASTER_URL,
            timeout=30
        )

        response.raise_for_status()

        records = response.json()

        mapping = {}

        for item in records:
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

        logger.info(
            "Angel One NSE token map loaded: %s entries",
            len(mapping)
        )

        return mapping

    except Exception:
        logger.exception(
            "Unable to download Angel One scrip master"
        )

        return {}


def resolve_nse_token(symbol):
    clean = (
        str(symbol)
        .upper()
        .replace(".NS", "")
        .replace("-EQ", "")
        .strip()
    )

    mapping = _load_nse_scrip_map()

    return (
        mapping.get(clean)
        or mapping.get(f"{clean}-EQ")
    )


@lru_cache(maxsize=1)
def get_smart_client():
    if not has_smartapi_credentials():
        logger.error(
            "Angel One credentials are not configured"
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

        if not response or not response.get("status"):
            logger.error(
                "Angel One login failed: %s",
                response
            )
            return None

        logger.info(
            "Angel One SmartAPI session authenticated"
        )

        return client

    except Exception:
        logger.exception(
            "Angel One authentication error"
        )
        return None


def clear_smartapi_session():
    get_smart_client.cache_clear()


def _candles_to_df(candles):
    if not candles:
        return pd.DataFrame()

    rows = []

    for candle in candles:
        if not isinstance(candle, (list, tuple)):
            continue

        if len(candle) < 6:
            continue

        try:
            rows.append({
                "Datetime": pd.to_datetime(
                    candle[0],
                    errors="raise"
                ),
                "Open": float(candle[1]),
                "High": float(candle[2]),
                "Low": float(candle[3]),
                "Close": float(candle[4]),
                "Volume": float(candle[5])
            })

        except (TypeError, ValueError):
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

    if data.index.tz is None:
        data.index = data.index.tz_localize(IST)
    else:
        data.index = data.index.tz_convert(IST)

    # NSE session begins at 09:15 IST.
    # Four 5-minute candles form one 20-minute candle.
    result = data.resample(
        "20min",
        origin="start_day",
        offset="15min",
        label="left",
        closed="left"
    ).agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum"
    })

    counts = data["Close"].resample(
        "20min",
        origin="start_day",
        offset="15min",
        label="left",
        closed="left"
    ).count()

    # Reject incomplete intervals rather than creating
    # misleading 20-minute candles.
    result = result[counts == 4]

    return result.dropna()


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

    client = get_smart_client()

    if client is None:
        return None

    token = resolve_nse_token(symbol)

    if not token:
        logger.warning(
            "Angel One token not found: %s",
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
        days=max(int(lookback_days), 2)
    )

    params = {
        "exchange": "NSE",
        "symboltoken": token,
        "interval": smart_interval,
        "fromdate": start.strftime("%Y-%m-%d %H:%M"),
        "todate": now.strftime("%Y-%m-%d %H:%M")
    }

    try:
        response = client.getCandleData(params)

        if not response:
            logger.warning(
                "Empty Angel One response: %s",
                symbol
            )
            return None

        if not response.get("status"):
            logger.warning(
                "Angel One candle request failed for %s: %s",
                symbol,
                response.get("message")
            )
            return None

        df = _candles_to_df(
            response.get("data") or []
        )

        if df.empty:
            return None

        if interval == "20m":
            df = _resample_20m(df)

        if df.empty:
            return None

        df = df[
            ~df.index.duplicated(keep="last")
        ].sort_index()

        return df

    except Exception:
        logger.exception(
            "Angel One candle fetch failed: %s %s",
            symbol,
            interval
        )
        return None
