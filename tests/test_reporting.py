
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
    assert reporting.parse_timestamp("invalid") is None


def test_period_starts():
    now = datetime(2026, 12, 7, 14, 30, tzinfo=IST)

    assert reporting.get_period_start("daily", now).day == 7
    assert reporting.get_period_start("weekly", now).weekday() == 0
    assert reporting.get_period_start("monthly", now).day == 1


def test_buy_return():
    assert reporting.calculate_trade_return({
        "side": "BUY",
        "price": "100",
        "exit_price": "110"
    }) == 10.0


def test_sell_return():
    assert reporting.calculate_trade_return({
        "side": "SELL",
        "price": "100",
        "exit_price": "90"
    }) == 10.0


def test_invalid_return():
    assert reporting.calculate_trade_return({
        "side": "BUY",
        "price": "0",
        "exit_price": "100"
    }) is None


def test_closed_trade_counted_by_close_date(monkeypatch):
    rows = [
        {
            "timestamp_utc": "2026-12-04T08:00:00Z",
            "closed_at_utc": "2026-12-07T08:00:00Z",
            "symbol": "TEST.NS",
            "side": "BUY",
            "price": "100",
            "exit_price": "110",
            "status": "CLOSED"
        }
    ]

    monkeypatch.setattr(
        reporting,
        "load_signals",
        lambda: rows
    )

    now = datetime(2026, 12, 7, 15, 0, tzinfo=IST)

    report = reporting.build_report("daily", now)

    assert "Closed records: 1" in report
    assert "Winning outcomes: 1" in report
    assert "Win rate: 100.00%" in report


def test_empty_report(monkeypatch):
    monkeypatch.setattr(
        reporting,
        "load_signals",
        lambda: []
    )

    now = datetime(2026, 12, 7, 15, 0, tzinfo=IST)

    report = reporting.build_report("daily", now)

    assert "Closed records: 0" in report
    assert "No valid closed outcomes recorded." in report


def test_invalid_period():
    try:
        reporting.build_report("yearly")
        assert False
    except ValueError:
        assert True


def test_report_disclaimer(monkeypatch):
    monkeypatch.setattr(
        reporting,
        "load_signals",
        lambda: []
    )

    report = reporting.build_report("daily")

    assert "paper research" in report.lower()
    assert "guaranteed" in report.lower()
