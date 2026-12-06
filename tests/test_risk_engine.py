
from src.risk_engine import build_paper_setup, calculate_paper_pnl


def test_buy_setup():
    result = build_paper_setup(
        "BUY", 100, 0.2,
        max_risk_pct=1
    )
    assert result["valid"]
    assert result["stop_loss"] < result["entry"]
    assert result["target"] > result["entry"]


def test_sell_setup():
    result = build_paper_setup(
        "SELL", 100, 0.2,
        max_risk_pct=1
    )
    assert result["valid"]
    assert result["stop_loss"] > result["entry"]
    assert result["target"] < result["entry"]


def test_reject_large_risk():
    result = build_paper_setup(
        "BUY", 100, 5,
        max_risk_pct=1
    )
    assert not result["valid"]


def test_paper_pnl():
    assert calculate_paper_pnl("BUY", 100, 110) == 10
    assert calculate_paper_pnl("SELL", 100, 90) == 10
