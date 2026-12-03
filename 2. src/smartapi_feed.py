import logging
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pyotp
import requests
from SmartApi import SmartConnect

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
SCRIP_MASTER_URL = (
    "https://margincalculator.angelbroking.com/OpenAPI_File/files/"
    "OpenAPIScripMaster.json"
)

_SMART_CLIENT: SmartConnect | None = None
_SMART_FAILED = False
_TOKEN_CACHE: dict[str, str] = {}
_SCRIP_LOADED = False


def get_smart_client() -> SmartConnect | None:
    """Authenticates and returns a cached Angel One SmartConnect session."""
    global _SMART_CLIENT, _SMART_FAILED
    if _SMART_CLIENT is not None:
        return _SMART_CLIENT
    if _SMART_FAILED:
        return None

    api_key = os.environ.get("SMARTAPI_API_KEY", "").strip()
    client_id = os.environ.get("SMARTAPI_CLIENT_ID", "").strip()
    mpin = os.environ.get("SMARTAPI_MPIN", "").strip()
    totp_secret = os.environ.get("SMARTAPI_TOTP_SECRET", "").strip()

    if not all([api_key, client_id, mpin, totp_secret]):
        logger.info("SmartAPI credentials not set; using fallback feed where needed.")
        _SMART_FAILED = True
        return None

    try:
        totp_code = pyotp.TOTP(totp_secret).now()
        smart = SmartConnect(api_key=api_key)
        data = smart.generateSession(client_id, mpin, totp_code)
        if not data or not data.get("status"):
            logger.error("SmartAPI login failed: %s", data)
            _SMART_FAILED = True
            return None
        _SMART_CLIENT = smart
        logger.info("Angel One SmartAPI session authenticated successfully.")
        return _SMART_CLIENT
    except Exception as e:
        logger.exception("SmartAPI authentication error: %s", e)
        _SMART_FAILED = True
        return None


def _load_nse_tokens() -> None:
    global _SCRIP_LOADED
    if _SCRIP_LOADED:
        return
    try:
        resp = requests.get(SCRIP_MASTER_URL, timeout=25)
        resp.raise_for_status()
        items = resp.json()
        for row in items:
            if row.get("exch_seg") == "NSE" and str(row.get("symbol", "")).endswith("-EQ"):
                base_sym = row["symbol"][:-3].upper()
                token = str(row.get("token", "")).strip()
                if base_sym and token:
                    _TOKEN_CACHE[base_sym] = token
        _SCRIP_LOADED = True
        logger.info("Loaded %d NSE equity tokens from Angel One scrip master.", len(_TOKEN_CACHE))
    except Exception as e:
        logger.warning("Failed to load SmartAPI scrip master: %s", e)


def resolve_nse_token(symbol: str) -> str | None:
    """Resolves symbols like 'RELIANCE.NS' or 'RELIANCE' to Angel One NSE token."""
    if symbol.endswith("-USD") or symbol.startswith("^"):
        return None
    _load_nse_tokens()
    clean = symbol.replace(".NS", "").replace(".BO", "").replace("-EQ", "").upper().strip()
    return _TOKEN_CACHE.get(clean)


def _resample_20m(df_5m: pd.DataFrame) -> pd.DataFrame:
    if df_5m.empty:
        return pd.DataFrame()
    agg = {
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    }
    out = df_5m.resample("20min", label="left", closed="left").agg(agg).dropna(subset=["Close"])
    return out


def fetch_smartapi_ohlcv(symbol: str, interval: str, lookback_days: int) -> pd.DataFrame | None:
    """
    Fetches historical OHLCV data from Angel One SmartAPI for NSE equity symbols.
    Supports '5m', '20m' (resampled from 'FIVE_MINUTE'), '1h', and '1d'.
    """
    token = resolve_nse_token(symbol)
    if not token:
        return None

    smart = get_smart_client()
    if smart is None:
        return None

    api_interval_map = {
        "5m": "FIVE_MINUTE",
        "20m": "FIVE_MINUTE",
        "1h": "ONE_HOUR",
        "1d": "ONE_DAY",
    }
    api_interval = api_interval_map.get(interval)
    if not api_interval:
        return None

    now_ist = datetime.now(IST)
    from_dt = (now_ist - timedelta(days=lookback_days)).strftime("%Y-%m-%d %H:%M")
    to_dt = now_ist.strftime("%Y-%m-%d %H:%M")

    params = {
        "exchange": "NSE",
        "symboltoken": token,
        "interval": api_interval,
        "fromdate": from_dt,
        "todate": to_dt,
    }

    try:
        res = smart.getCandleData(params)
        candles = res.get("data") if isinstance(res, dict) else None
        if not candles:
            return None

        df = pd.DataFrame(
            candles,
            columns=["Datetime", "Open", "High", "Low", "Close", "Volume"],
        )
        df["Datetime"] = pd.to_datetime(df["Datetime"])
        df = df.set_index("Datetime").sort_index()
        for col in ["Open", "High", "Low", "Close", "Volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=["Open", "High", "Low", "Close"])

        if interval == "20m":
            df = _resample_20m(df)

        return df if not df.empty else None
    except Exception as e:
        logger.warning("SmartAPI candle fetch failed for %s (%s): %s", symbol, interval, e)
        return None
