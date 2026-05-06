from __future__ import annotations

import pytest

from polymarket.bankroll_tiers import BankrollTier, calculate_base_risk_pct, get_bankroll_tier, get_tier_config
from polymarket.position_sizing import PositionSizingInput, calculate_position_size


@pytest.mark.parametrize(
    ("bankroll", "tier"),
    [
        (0.0, BankrollTier.SEED_TEST),
        (24.99, BankrollTier.SEED_TEST),
        (25.0, BankrollTier.MICRO),
        (50.0, BankrollTier.MICRO_PLUS),
        (100.0, BankrollTier.SMALL),
        (250.0, BankrollTier.SMALL_PLUS),
        (500.0, BankrollTier.BUILDER),
        (1_000.0, BankrollTier.GROWTH),
        (2_500.0, BankrollTier.GROWTH_PLUS),
        (5_000.0, BankrollTier.SERIOUS),
        (10_000.0, BankrollTier.CAPITAL_BASE),
        (25_000.0, BankrollTier.CAPITAL_PLUS),
        (50_000.0, BankrollTier.ADVANCED),
        (100_000.0, BankrollTier.PROFESSIONAL),
    ],
)
def test_get_bankroll_tier_boundaries(bankroll: float, tier: BankrollTier) -> None:
    assert get_bankroll_tier(bankroll) == tier


def test_base_risk_interpolates_inside_tier() -> None:
    assert calculate_base_risk_pct(100.0) == pytest.approx(0.04)
    assert calculate_base_risk_pct(175.0) == pytest.approx(0.035)
    assert calculate_base_risk_pct(249.99) == pytest.approx(0.03, abs=0.00001)


def test_base_risk_stays_inside_configured_tier_range() -> None:
    for bankroll in [10, 40, 75, 200, 400, 750, 2_000, 4_000, 7_500, 20_000, 40_000, 80_000, 250_000]:
        config = get_tier_config(bankroll)
        risk = calculate_base_risk_pct(bankroll)
        assert config.min_risk_pct <= risk <= config.max_risk_pct


def test_position_sizing_uses_all_multipliers() -> None:
    sizing_input = PositionSizingInput(
        bankroll=1_000.0,
        confidence=0.75,
        ev=0.08,
        entry_price=0.50,
        drawdown_pct=0.0,
        spread=0.0,
        liquidity_usd=1_000.0,
        delta=1.0,
        time_remaining_seconds=300,
        trades_last_hour=0,
        min_position_size_usd=1.0,
    )

    result = calculate_position_size(sizing_input)

    assert result.approved
    assert result.tier == BankrollTier.GROWTH
    assert result.tier_base_risk_pct == pytest.approx(0.025)
    assert result.final_size_usd == pytest.approx(25.0)
    assert result.shares == pytest.approx(50.0)


def test_position_size_reduces_when_market_quality_is_bad() -> None:
    good = calculate_position_size(
        PositionSizingInput(
            bankroll=1_000.0,
            confidence=0.75,
            ev=0.08,
            spread=0.01,
            liquidity_usd=2_000.0,
            delta=1.0,
            time_remaining_seconds=300,
            min_position_size_usd=1.0,
        )
    )
    weak = calculate_position_size(
        PositionSizingInput(
            bankroll=1_000.0,
            confidence=0.56,
            ev=0.01,
            spread=0.08,
            liquidity_usd=50.0,
            delta=0.1,
            drawdown_pct=0.04,
            time_remaining_seconds=120,
            trades_last_hour=5,
            min_position_size_usd=0.001,
        )
    )

    assert good.approved
    assert weak.approved
    assert weak.final_size_usd < good.final_size_usd


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"daily_loss_limit_reached": True}, "daily_loss_limit_reached"),
        ({"hard_drawdown_reached": True}, "hard_drawdown_reached"),
        ({"time_remaining_seconds": 90}, "time_remaining_le_90s"),
        ({"confidence": 0.50}, "confidence_too_low"),
        ({"ev": 0.0}, "ev_not_positive"),
        ({"spread": 0.11}, "spread_too_wide"),
        ({"liquidity_usd": 5.0}, "liquidity_too_low"),
    ],
)
def test_blocking_guards(overrides: dict[str, object], reason: str) -> None:
    values = {
        "bankroll": 1_000.0,
        "confidence": 0.70,
        "ev": 0.04,
        "spread": 0.01,
        "liquidity_usd": 1_000.0,
        "delta": 1.0,
        "time_remaining_seconds": 180,
        "min_position_size_usd": 1.0,
    }
    values.update(overrides)

    result = calculate_position_size(PositionSizingInput(**values))

    assert not result.approved
    assert reason in result.blocked_reasons


def test_blocks_below_min_position_size() -> None:
    result = calculate_position_size(
        PositionSizingInput(
            bankroll=20.0,
            confidence=0.70,
            ev=0.02,
            spread=0.01,
            liquidity_usd=1_000.0,
            delta=1.0,
            time_remaining_seconds=180,
            min_position_size_usd=5.0,
        )
    )

    assert not result.approved
    assert result.final_size_usd > 0
    assert "below_min_position_size" in result.blocked_reasons
