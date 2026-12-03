"""
Angel One SmartAPI feed helper for NSE equity OHLCV data.
Supports dynamic scrip token resolution, TOTP session login, and 20m candle resampling.
Developer: ashfak arya
"""

import logging
import os
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import pandas as pd
import pyotp
import requests
from SmartApi import SmartConnect

logger = logging.getLogger(__name__)

SCRIP_MASTER_URL = (
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/"
    "OpenAPIScripMaster.json"
)

IST = timezone(timedelta(hours=5, minutes=30))

INTERVAL_MAP = {
    "5m": "FIVE_MINUTE",
    "1h": "ONE_HOUR",
    "1d": "ONE_DAY",
}


def _resolve_api_key() -> str:
    return (
        os.environ.get("ANGEL_API_KEY")
        or os.environ.get("SMARTAPI_API_KEY")
        or ""
    ).strip()


def has_smartapi_credentials() -> bool:
    return all(
        [
            bool(_resolve_api_key()),
            bool(os.environ.get("SMARTAPI_CLIENT_ID", "").strip()),
            bool(os.environ.get("SMARTAPI_MPIN", "").strip()),
            bool(os.environ.get("SMARTAPI_TOTP_SECRET", "").strip()),
        ]
    )


@lru_cache(maxsize=1)
def _load_nse_scrip_map() -> dict[str, str]:
    """Download and index NSE equity tradingsymbol -> token map."""
    try:
        resp = requests.get(SCRIP_MASTER_URL, timeout=25)
        resp.raise_for_status()
        data = resp.json()
        mapping: dict[str, str] = {}
        for item in data:
            if item.get("exch_seg") == "NSE":
                sym = str(item.get("symbol", "")).strip().upper()
                token = str(item.get("token", "")).strip()
                if sym and token:
                    mapping[sym] = token
                    if sym.endswith("-EQ"):
                        mapping[sym[:-3]] = token
        logger.info("Loaded %d NSE scrip mappings from SmartAPI.", len(mapping))
        return mapping
    except Exception as exc:
        logger.warning("Failed to load SmartAPI scrip master: %s", exc)
        return {}


def resolve_nse_token(symbol: str) -> str | None:
    clean = symbol.upper().replace(".NS", "").replace("-EQ", "").strip()
    scrip_map = _load_nse_scrip_map()
    if clean in scrip_map:
        return scrip_map[clean]
    if f"{clean}-EQ" in scrip_map:
        return scrip_map[f"{clean}-EQ"]
    return None


@lru_cache(maxsize=1)
def get_smart_client() -> SmartConnect | None:
    """Create and authenticate a cached SmartConnect session."""
    if not has_smartapi_credentials():
        return None

    api_key = _resolve_api_key()
    client_id = os.environ.get("SMARTAPI_CLIENT_ID", "").strip()
    mpin = os.environ.get("SMARTAPI_MPIN", "").strip()
    totp_secret = os.environ.get("SMARTAPI_TOTP_SECRET", "").strip()

    try:
        totp_code = pyotp.TOTP(totp_secret).now()
        client = SmartConnect(api_key=api_key)
        session = client.generateSession(client_id, mpin, totp_code)
        if not session or not session.get("status"):
            logger.warning("SmartAPI session failed: %s", session)
            return None
        logger.info("SmartAPI session authenticated for %s", client_id)
        return client
    except Exception as exc:
        logger.warning("SmartAPI authentication error: %s", exc)
        return None


def _candles_to_df(candles: list) -> pd.DataFrame:
    """Convert SmartAPI candle list [ts, open, high, low, close, volume] to DataFrame."""
    if not candles:
        return pd.DataFrame()

    rows = []
    for c in candles:
        if len(c) < 6:
            continue
        rows.append(
            {
                "Datetime": pd.to_datetime(c[0]),
                "Open": float(c[1]),
                "High": float(c[2]),
                "Low": float(c[3]),
                "Close": float(c[4]),
                "Volume": float(c[5]),
            }
        )

    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows).drop_duplicates(subset=["Datetime"]).sort_values("Datetime")
    df.set_index("Datetime", inplace=True)
    return df[["Open", "High", "Low", "Close", "Volume"]]


def _resample_20m(df_5m: pd.DataFrame) -> pd.DataFrame:
    """Resample 5-minute OHLCV candles into 20-minute candles."""
    if df_5m.empty:
        return pd.DataFrame()

    agg = {
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    }
    df_20m = df_5m.resample("20min").agg(agg).dropna(subset=["Open", "Close"])
    return df_20m


def fetch_smartapi_ohlcv(
    symbol: str,
    interval: str,
    lookback_days: int = 10,
) -> pd.DataFrame | None:
    """
    Fetch OHLCV data for NSE symbols (.NS) via Angel One SmartAPI.
    Supports '5m', '20m' (resampled from '5m'), '1h', and '1d'.
    """
    if not symbol.upper().endswith(".NS"):
        return None

    client = get_smart_client()
    if client is None:
        return None

    token = resolve_nse_token(symbol)
    if not token:
        logger.warning("No SmartAPI token found for %s", symbol)
        return None

    smart_interval = INTERVAL_MAP["5m"] if interval == "20m" else INTERVAL_MAP.get(interval)
    if not smart_interval:
        return None

    now_ist = datetime.now(IST)
    from_ist = now_ist - timedelta(days=max(lookback_days, 2))

    params = {
        "exchange": "NSE",
        "symboltoken": token,
        "interval": smart_interval,
        "fromdate": from_ist.strftime("%Y-%m-%d %H:%M"),
        "todate": now_ist.strftime("%Y-%m-%d %H:%M"),
    }

    try:
        res = client.getCandleData(params)
        if not res or not res.get("status"):
            logger.warning("SmartAPI getCandleData failed for %s (%s): %s", symbol, interval, res)
            return None

        df = _candles_to_df(res.get("data", []))
        if df.empty:
            return None

        if interval == "20m":
            df = _resample_20m(df)

        return df if not df.empty else None
    except Exception as exc:
        logger.warning("SmartAPI fetch error for %s (%s): %s", symbol, interval, exc)
        return None
