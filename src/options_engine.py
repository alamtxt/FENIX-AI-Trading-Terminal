
import pandas as pd
import numpy as np


REQUIRED = [
    "option_type", "strike", "oi",
    "prev_oi", "volume", "iv", "ltp"
]


def analyze_option_chain(chain, underlying_price):
    if chain is None or not isinstance(chain, pd.DataFrame):
        return {"valid": False, "reason": "Option chain missing"}

    missing = [c for c in REQUIRED if c not in chain.columns]
    if missing:
        return {
            "valid": False,
            "reason": f"Missing columns: {missing}"
        }

    if underlying_price <= 0:
        return {"valid": False, "reason": "Invalid underlying price"}

    df = chain.copy()

    for col in REQUIRED[1:]:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df["option_type"] = df["option_type"].astype(str).str.upper()
    df = df.dropna(subset=REQUIRED)

    df = df[
        (df["strike"] > 0)
        & (df["oi"] >= 0)
        & (df["prev_oi"] >= 0)
        & (df["volume"] >= 0)
        & (df["ltp"] >= 0)
        & (df["iv"] >= 0)
    ]

    df = df[df["option_type"].isin(["CE", "PE"])]

    if df.empty:
        return {"valid": False, "reason": "No valid option rows"}

    df["oi_change"] = df["oi"] - df["prev_oi"]

    calls = df[df["option_type"] == "CE"]
    puts = df[df["option_type"] == "PE"]

    call_oi = float(calls["oi"].sum())
    put_oi = float(puts["oi"].sum())

    pcr = put_oi / call_oi if call_oi > 0 else None

    call_change = float(calls["oi_change"].sum())
    put_change = float(puts["oi_change"].sum())

    resistance_row = (
        calls.sort_values("oi", ascending=False).head(1)
    )
    support_row = (
        puts.sort_values("oi", ascending=False).head(1)
    )

    resistance = (
        float(resistance_row.iloc[0]["strike"])
        if not resistance_row.empty else None
    )
    support = (
        float(support_row.iloc[0]["strike"])
        if not support_row.empty else None
    )

    atm = df.iloc[
        (df["strike"] - underlying_price).abs().argsort()[:1]
    ]

    atm_iv = float(atm.iloc[0]["iv"]) if not atm.empty else None

    return {
        "valid": True,
        "underlying_price": float(underlying_price),
        "call_oi": call_oi,
        "put_oi": put_oi,
        "pcr": round(pcr, 3) if pcr is not None else None,
        "call_oi_change": call_change,
        "put_oi_change": put_change,
        "highest_call_oi_strike": resistance,
        "highest_put_oi_strike": support,
        "atm_iv": atm_iv,
        "interpretation": (
            "PCR and OI are contextual data, not standalone buy/sell signals"
        )
    }
