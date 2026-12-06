
import math


def build_paper_setup(
    side,
    entry,
    atr,
    risk_atr=1.5,
    reward_atr=3.0,
    max_risk_pct=1.0
):
    side = str(side).upper()

    values = [entry, atr, risk_atr, reward_atr, max_risk_pct]
    if not all(math.isfinite(float(v)) for v in values):
        return {"valid": False, "reason": "Non-finite input"}

    entry = float(entry)
    atr = float(atr)

    if side not in ("BUY", "SELL"):
        return {"valid": False, "reason": "Invalid side"}

    if entry <= 0 or atr <= 0:
        return {"valid": False, "reason": "Invalid entry or ATR"}

    if risk_atr <= 0 or reward_atr <= 0:
        return {"valid": False, "reason": "Invalid ATR multipliers"}

    if max_risk_pct <= 0:
        return {"valid": False, "reason": "Invalid risk threshold"}

    risk_distance = atr * risk_atr
    reward_distance = atr * reward_atr

    risk_pct = risk_distance / entry * 100

    if risk_pct > max_risk_pct:
        return {
            "valid": False,
            "reason": "Setup exceeds configured paper-risk threshold",
            "risk_pct": round(risk_pct, 3)
        }

    if side == "BUY":
        stop = entry - risk_distance
        target = entry + reward_distance
    else:
        stop = entry + risk_distance
        target = entry - reward_distance

    rr = reward_distance / risk_distance

    return {
        "valid": True,
        "side": side,
        "entry": round(entry, 2),
        "stop_loss": round(stop, 2),
        "target": round(target, 2),
        "risk_pct": round(risk_pct, 3),
        "reward_pct": round(reward_distance / entry * 100, 3),
        "rr_ratio": round(rr, 2),
        "mode": "PAPER_RESEARCH_ONLY"
    }


def calculate_paper_pnl(side, entry, exit_price):
    side = str(side).upper()
    entry = float(entry)
    exit_price = float(exit_price)

    if entry <= 0 or exit_price <= 0:
        raise ValueError("Prices must be positive")

    if side == "BUY":
        pnl_pct = (exit_price - entry) / entry * 100
    elif side == "SELL":
        pnl_pct = (entry - exit_price) / entry * 100
    else:
        raise ValueError("Side must be BUY or SELL")

    return round(pnl_pct, 4)
