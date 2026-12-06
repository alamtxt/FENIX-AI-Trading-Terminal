
from datetime import datetime, timezone, timedelta

import src.reporting as reporting


IST = timezone(timedelta(hours=5, minutes=30))


def test_parse_utc_timestamp():
    result = reporting.parse_timestamp(
        "2026-12-04 06:48 UTC"
    )
    assert result is not None
    assert result.hour == 12
    assert result.minute == 18


def test_parse_iso_timestamp():
    result = reporting.parse_timestamp(
        "2026-12-04T06:48:00Z"
    )
    assert result is not None
    assert result.hour == 12
    assert result.minute == 18


def test_invalid_timestamp():
    assert reporting.parse_timestamp("not-a-date") is None


def test_daily_period_start():
    now = datetime(2026, 12, 7, 14, 30, tzinfo=IST)
    start = reporting.get_period_start("daily", now)

    assert start.day == 7
    assert start.hour == 0


def test_weekly_period_start():
    now = datetime(2026, 12, 7, 14, 30, tzinfo=IST)
    start = reporting.get_period_start("weekly", now)

    assert start.weekday() == 0
    assert start.hour == 0


def test_monthly_period_start():
    now = datetime(2026, 12, 7, 14, 30, tzinfo=IST)
    start = reporting.get_period_start("monthly", now)

    assert start.day == 1
    assert start.hour == 0


def test_buy_return():
    row = {
        "side": "BUY",
        "price": "100",
        "exit_price": "110"
    }
    assert reporting.calculate_trade_return(row) == 10.0


def test_sell_return():
    row = {
        "side": "SELL",
        "price": "100",
        "exit_price": "90"
    }
    assert reporting.calculate_trade_return(row) == 10.0


def test_invalid_trade_return():
    row = {
        "side": "BUY",
        "price": "0",
        "exit_price": "100"
    }
    assert reporting.calculate_trade_return(row) is None


def test_report_has_research_disclaimer(monkeypatch):
    monkeypatch.setattr(reporting, "load_signals", lambda: [])

    now = datetime(2026, 12, 7, 14, 30, tzinfo=IST)
    report = reporting.build_report("daily", now)

    assert "PAPER" in report or "paper" in report.lower()
    assert "Win rate" in report
    assert "guaranteed" in report.lower()
