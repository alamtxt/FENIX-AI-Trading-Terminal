# Market Signal Bot Ultra (GitHub Actions + Telegram)

Rule-based multi-timeframe signal scanner and exit alert monitor running on GitHub Actions with Telegram notifications, cooldown state, and CSV logging.

## Setup
1. Create a Telegram bot via `@BotFather` and copy `TELEGRAM_BOT_TOKEN`.
2. Get your `TELEGRAM_CHAT_ID` using `getUpdates`.
3. Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` under GitHub Repository Secrets (`Settings -> Secrets and variables -> Actions`).
4. Enable workflow write permissions (`contents: write`) so `data/signal_state.json` and `data/signals_log.csv` persist between runs.
