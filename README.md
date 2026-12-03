# FENIX – Angel One SmartAPI Multi-Timeframe Signal Bot (5m, 20m, 1h)

Scans NSE stocks via Angel One SmartAPI (with yfinance fallback) across **5m**, **20m**, and **1h** timeframes aligned with the **1D** trend, sending entry and target/stop-loss exit alerts to Telegram.

## Required GitHub Secrets
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `SMARTAPI_API_KEY`
- `SMARTAPI_CLIENT_ID`
- `SMARTAPI_MPIN`
- `SMARTAPI_TOTP_SECRET`
