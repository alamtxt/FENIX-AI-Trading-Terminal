import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo
from src.strategy import evaluate_ultra_signal, get_latest_price
from src.telegram_alert import send_telegram_message

WATCHLIST = ["RELIANCE.NS", "TCS.NS", "INFY.NS", "BTC-USD", "ETH-USD"]
STATE_FILE = Path("data/signal_state.json")
LOG_FILE = Path("data/signals_log.csv")
COOLDOWN_HOURS = 4
IST = ZoneInfo("Asia/Kolkata")

FIELDNAMES = [
    "timestamp_utc",
    "symbol",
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


def _is_market_open(symbol: str, now_ist: datetime) -> bool:
    if symbol.endswith(".NS") or symbol.startswith("^NSE"):
        if now_ist.weekday() >= 5:
            return False
        mins = now_ist.hour * 60 + now_ist.minute
        return (9 * 60 + 15) <= mins <= (15 * 60 + 30)
    return True


def _load_json(file: Path) -> dict:
    if not file.exists():
        return {}
    return json.loads(file.read_text(encoding="utf-8"))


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
    updated = False
    for r in rows:
        if r.get("status") != "OPEN":
            continue

        sym = r["symbol"]
        side = r["side"]
        entry = float(r["price"])
        sl = float(r["stop_loss"])
        tp = float(r["target"])

        ltp = get_latest_price(sym)
        if ltp is None:
            continue

        status = None
        if side == "BUY":
            if ltp >= tp:
                status = "TARGET HIT"
            elif ltp <= sl:
                status = "STOP LOSS HIT"
        elif side == "SELL":
            if ltp <= tp:
                status = "TARGET HIT"
            elif ltp >= sl:
                status = "STOP LOSS HIT"

        if status:
            r["status"] = status
            r["exit_price"] = f"{ltp:.2f}"
            r["closed_at_utc"] = now_str
            updated = True

            pnl_pct = (
                ((ltp - entry) / entry * 100)
                if side == "BUY"
                else ((entry - ltp) / entry * 100)
            )

            msg = (
                f"<b>EXIT ALERT: {sym}</b>\n\n"
                f"<b>Status:</b> {status}\n"
                f"<b>Side:</b> {side}\n"
                f"<b>Entry Price:</b> {entry:.2f}\n"
                f"<b>Exit Price:</b> {ltp:.2f}\n"
                f"<b>PnL:</b> {pnl_pct:+.2f}%\n"
                f"<b>Time:</b> {now_str}"
            )
            send_telegram_message(msg)
    return updated


def main() -> None:
    now_utc = datetime.now(timezone.utc)
    now_ist = now_utc.astimezone(IST)
    now_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")

    rows = _read_csv()
    state = _load_json(STATE_FILE)

    log_changed = check_open_positions(rows, now_str)
    state_changed = False

    for sym in WATCHLIST:
        if not _is_market_open(sym, now_ist):
            continue

        sig = evaluate_ultra_signal(sym)
        if not sig:
            continue

        cooldown_key = f"{sig.symbol}:{sig.side}"
        last_time = state.get(cooldown_key)

        if last_time:
            last_dt = datetime.fromisoformat(last_time)
            if now_utc - last_dt < timedelta(hours=COOLDOWN_HOURS):
                continue

        msg = (
            f"<b>HIGH CONFIDENCE SIGNAL</b>\n\n"
            f"<b>Symbol:</b> {sig.symbol}\n"
            f"<b>Action:</b> {sig.side}\n"
            f"<b>Confidence Score:</b> {sig.score}/{sig.max_score}\n"
            f"<b>Entry Price:</b> {sig.price:.2f}\n"
            f"<b>Stop Loss (SL):</b> {sig.stop_loss:.2f}\n"
            f"<b>Target (TP):</b> {sig.target:.2f}\n"
            f"<b>Risk/Reward:</b> 1:{sig.rr_ratio:.1f}\n\n"
            f"<b>Confluence Reasons:</b>\n{sig.reason}\n\n"
            f"<i>Time: {now_str}</i>"
        )
        send_telegram_message(msg)

        rows.append(
            {
                "timestamp_utc": now_utc.isoformat(),
                "symbol": sig.symbol,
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

    if log_changed:
        _write_csv(rows)
    if state_changed:
        _save_json(STATE_FILE, state)


if __name__ == "__main__":
    main()
