
# =========================================================
# NSE SYMBOL NORMALIZATION
# =========================================================

def _normalize_nse_symbol(symbol):
    """
    Convert NIFTY watchlist symbols into Angel One format.
    Example: RELIANCE -> RELIANCE.NS
    """

    clean = str(symbol).strip().upper()

    if clean.endswith(".NS"):
        return clean

    if clean.endswith("-EQ"):
        return clean

    if not clean:
        raise ValueError("Empty stock symbol")

    return clean + ".NS"


def _to_yfinance_symbol(symbol):
    """
    Convert NSE symbols into Yahoo Finance format.
    Example: RELIANCE or RELIANCE-EQ -> RELIANCE.NS
    """

    clean = str(symbol).strip().upper()

    if clean.endswith("-EQ"):
        clean = clean[:-3]

    if clean.endswith(".NS"):
        return clean

    if not clean:
        raise ValueError("Empty Yahoo Finance symbol")

    return clean + ".NS"


# =========================================================
# YAHOO FINANCE FALLBACK
# =========================================================

def _fetch_yfinance_ohlcv(
    symbol,
    interval,
    period
):
    yahoo_symbol = _to_yfinance_symbol(symbol)

    try:
        logger.info(
            "Yahoo Finance request: %s %s %s",
            yahoo_symbol,
            interval,
            period
        )

        df = yf.download(
            yahoo_symbol,
            interval=interval,
            period=period,
            progress=False,
            auto_adjust=True,
            threads=False,
            timeout=20
        )

        normalized = normalize_ohlcv(df)

        if normalized is None or normalized.empty:
            logger.warning(
                "Yahoo returned no usable OHLCV data: %s",
                yahoo_symbol
            )
            return None

        logger.info(
            "Yahoo data received: %s | interval=%s | rows=%s",
            yahoo_symbol,
            interval,
            len(normalized)
        )

        return normalized

    except Exception as exc:
        logger.warning(
            "Yahoo fetch failed %s %s: %s",
            yahoo_symbol,
            interval,
            exc
        )

        return None


# =========================================================
# SMARTAPI + YAHOO DATA FETCH
# =========================================================

def _fetch_ohlcv(
    symbol,
    interval,
    period,
    lookback_days
):
    smart_symbol = _normalize_nse_symbol(symbol)

    # First try Angel One SmartAPI.
    try:
        logger.info(
            "SmartAPI request: %s | interval=%s",
            smart_symbol,
            interval
        )

        smart_df = fetch_smartapi_ohlcv(
            smart_symbol,
            interval=interval,
            lookback_days=lookback_days
        )

        smart_df = normalize_ohlcv(smart_df)

        if smart_df is not None and not smart_df.empty:
            logger.info(
                "SmartAPI data received: %s | interval=%s | rows=%s",
                smart_symbol,
                interval,
                len(smart_df)
            )

            return smart_df

    except Exception as exc:
        logger.warning(
            "SmartAPI fetch failed %s %s: %s",
            smart_symbol,
            interval,
            exc
        )

    # Yahoo Finance does not provide native 20-minute candles.
    # Never label 15-minute or 5-minute candles as native 20m.
    if interval == "20m":
        logger.warning(
            "%s: Correct 20m data unavailable. "
            "Skipping this timeframe.",
            smart_symbol
        )
        return None

    # Yahoo fallback for supported intervals.
    return _fetch_yfinance_ohlcv(
        smart_symbol,
        interval,
        period
    )
