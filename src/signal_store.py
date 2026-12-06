
import csv
import json
from pathlib import Path
from datetime import datetime, timezone

STATE_FILE = Path("data/signal_state.json")
SIGNAL_FILE = Path("data/signals_log.csv")

FIELDS = [
    "timestamp_utc", "symbol", "timeframe", "side",
    "score", "price", "stop_loss", "target",
    "rr_ratio", "reason", "status",
    "exit_price", "closed_at_utc"
]


def _read_state():
    if not STATE_FILE.exists():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def _write_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE_FILE.with_suffix(".tmp")
    temp.write_text(
        json.dumps(state, indent=2),
        encoding="utf-8"
    )
    temp.replace(STATE_FILE)


def is_duplicate(signal, cooldown_minutes=60):
    state = _read_state()
    key = f"{signal['symbol']}:{signal['timeframe']}:{signal['side']}"

    previous = state.get(key)
    if not previous:
        return False

    try:
        old = datetime.fromisoformat(previous)
        now = datetime.now(timezone.utc)
        if old.tzinfo is None:
            old = old.replace(tzinfo=timezone.utc)
        age = (now - old).total_seconds() / 60
        return 0 <= age < cooldown_minutes
    except ValueError:
        return False


def record_signal(signal):
    if is_duplicate(signal):
        return False

    now = datetime.now(timezone.utc).isoformat()
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    SIGNAL_FILE.parent.mkdir(parents=True, exist_ok=True)

    new_file = not SIGNAL_FILE.exists()

    with SIGNAL_FILE.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            writer.writeheader()

        writer.writerow({
            "timestamp_utc": now,
            "symbol": signal["symbol"],
            "timeframe": signal["timeframe"],
            "side": signal["side"],
            "score": f"{signal['score']}/{signal['max_score']}",
            "price": signal["entry_reference"],
            "stop_loss": signal["stop_loss_reference"],
            "target": signal["target_reference"],
            "rr_ratio": signal["rr_ratio"],
            "reason": " | ".join(signal["reasons"]),
            "status": "OPEN",
            "exit_price": "",
            "closed_at_utc": ""
        })

    state = _read_state()
    key = f"{signal['symbol']}:{signal['timeframe']}:{signal['side']}"
    state[key] = now
    _write_state(state)

    return True
