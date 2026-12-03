import csv
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from src.strategy import evaluate_multi_tf_signals, get_latest_price_and_range
from src.telegram_alert import send_telegram_message

# ---------- Config ----------
WATCHLIST = [
    # Large-cap NSE (SmartAPI)
    "RELIANCE.NS",
    "TCS.NS",
    "INFY.NS",
    "HDFCBANK.NS",
    "ICICIBANK.NS",
    "SBIN.NS",
    "BHARTIARTL.NS",
    "LT.NS",
    "ITC.NS",
    "AXISBANK.NS",
    # Crypto fallback (24x7)
    "BTC-USD",
    "ETH-USD",
]

TIMEFRAMES = ["5m", "20m", "1h"]

STATE_FILE = Path("data/signal_state.json")
LOG_FILE = Path("data/signals_log.csv")
COOLDOWN_HOURS = 3
IST = ZoneInfo("Asia/Kolkata")

FIELDNAMES = [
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
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("fenix")


def _is_market_open(symbol: str, now_ist: datetime) -> bool:
    """NSE cash market hours (Mon-Fri 09:15-15:30 IST). Crypto always open."""
    if symbol.endswith(".NS") or symbol.startswith("^NSE"):
        if now_ist.weekday() >= 5:
            return False
        mins = now_ist.hour * 60 + now_ist.minute
        return (9 * 60 + 15) <= mins <= (15 * 60 + 30)
    return True


def _load_json(file: Path) -> dict:
    if not file.exists():
        return {}
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_json(file: Path, data: dict) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _read_csv() -> list[dict]:
    if not LOG_FILE.exists():
        return []
    with LOG_FILE.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_csv(rows: list[dict]) -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in FIELDNAMES})


def check_open_positions(rows: list[dict], now_str: str) -> bool:
    """Checks active trades for TP/SL hits and sends Telegram Exit Alerts."""
    updated = False
    for r in rows:
        if r.get("status") != "OPEN":
            continue

        sym = r["symbol"]
        tf = r.get("timeframe", "1h")
        side = r["side"]
        entry = float(r["price"])
        sl = float(r["stop_loss"])
        tp = float(r["target"])

        price_data = get_latest_price_and_range(sym)
        if price_data is None:
            logger.warning("Could not fetch price range for open position %s", sym)
            continue

        ltp, high_p, low_p = price_data
        status = None
        exit_price = ltp

        if side == "BUY":
            if high_p >= tp:
                status = "TARGET HIT 🎯"
                exit_price = tp
            elif low_p <= sl:
                status = "STOP LOSS HIT 🛑"
                exit_price = sl
        elif side == "SELL":
            if low_p <= tp:
                status = "TARGET HIT 🎯"
                exit_price = tp
            elif high_p >= sl:
                status = "STOP LOSS HIT 🛑"
                exit_price = sl

        if status:
            r["status"] = status
            r["exit_price"] = f"{exit_price:.2f}"
            r["closed_at_utc"] = now_str
            updated = True

            pnl_pct = (
                ((exit_price - entry) / entry * 100)
                if side == "BUY"
                else ((entry - exit_price) / entry * 100)
            )
            emoji = "🟢 PROFIT" if pnl_pct > 0 else "🔴 LOSS"

            msg = (
                f"<b>📢 EXIT ALERT ▸ {sym} ({tf})</b>\n\n"
                f"<b>Result:</b> {status}\n"
                f"<b>Side:</b> {side}\n"
                f"<b>Entry Price:</b> {entry:.2f}\n"
                f"<b>Exit Price:</b> {exit_price:.2f}\n"
                f"<b>PnL:</b> {emoji} {pnl_pct:+.2f}%\n\n"
                f"⏰ <i>Time: {now_str}</i>"
            )
            send_telegram_message(msg)
            logger.info("Exit alert sent for %s (%s) → %s (%.2f%%)", sym, tf, status, pnl_pct)

    return updated


def main() -> None:
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    now_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")

    logger.info("=== FENIX SmartAPI Multi-TF (5m/20m/1h) @ %s (IST %s) ===", now_str, now_ist.strftime("%H:%M"))

    rows = _read_csv()
    state = _load_json(STATE_FILE)

    log_changed = check_open_positions(rows, now_str)
    state_changed = False
    signals_sent = 0

    for sym in WATCHLIST:
        if not _is_market_open(sym, now_ist):
            logger.info("%s → market closed, skip", sym)
            continue

        sigs = evaluate_multi_tf_signals(sym, TIMEFRAMES)
        for sig in sigs:
            cooldown_key = f"{sig.symbol}:{sig.timeframe}:{sig.side}"
            last_time = state.get(cooldown_key)

            if last_time:
                try:
                    last_dt = datetime.fromisoformat(last_time)
                    if now_utc - last_dt < timedelta(hours=COOLDOWN_HOURS):
                        logger.info("%s (%s) %s in cooldown", sig.symbol, sig.timeframe, sig.side)
                        continue
                except Exception:
                    pass

            emoji_side = "🟢 BUY" if sig.side == "BUY" else "🔴 SELL"
            msg = (
                f"<b>🔥 SIGNAL ▸ {sig.symbol} [{sig.timeframe}]</b>\n\n"
                f"<b>Action:</b> {emoji_side}\n"
                f"<b>Confluence Score:</b> {sig.score}/{sig.max_score}\n"
                f"<b>Entry Price:</b> {sig.price:.2f}\n"
                f"<b>Stop Loss:</b> {sig.stop_loss:.2f}\n"
                f"<b>Target:</b> {sig.target:.2f}\n"
                f"<b>R:R Ratio:</b> 1:{sig.rr_ratio:.2f}\n\n"
                f"<b>Key Reasons:</b>\n{sig.reason}\n\n"
                f"⏰ <i>Time: {now_str}</i>"
            )

            ok = send_telegram_message(msg)
            if ok:
                signals_sent += 1
                logger.info(
                    "SIGNAL SENT → %s [%s] %s score=%d",
                    sig.symbol, sig.timeframe, sig.side, sig.score,
                )
                rows.append(
                    {
                        "timestamp_utc": now_utc.isoformat(),
                        "symbol": sig.symbol,
                        "timeframe": sig.timeframe,
                        "side": sig.side,
                        "score": f"{sig.score}/{sig.max_score}",
                        "price": f"{sig.price:.2f}",
                        "stop_loss": f"{sig.stop_loss:.2f}",
                        "target": f"{sig.target:.2f}",
                        "rr_ratio": f"{sig.rr_ratio:.2f}",
                        "reason": sig.reason,
                        "status": "OPEN",
                        "exit_price": "",
                        "closed_at_utc": "",
                    }
                )
                state[cooldown_key] = now_utc.isoformat()
                log_changed = True
                state_changed = True
            else:
                logger.error("Failed to send Telegram for %s [%s]", sig.symbol, sig.timeframe)

    if log_changed:
        _write_csv(rows)
        logger.info("CSV log updated")
    if state_changed:
        _save_json(STATE_FILE, state)
        logger.info("State file updated")

    logger.info("=== Run finished. Signals sent: %d ===", signals_sent)


if __name__ == "__main__":
    main()
