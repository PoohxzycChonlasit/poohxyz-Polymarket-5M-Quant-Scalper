from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from polymarket.client import OrderReceipt, OrderbookSnapshot
from polymarket.gamma_fetcher import GammaMarket
from polymarket.order_manager import PolymarketOrderManager
from polymarket.signal import SignalResult
from polymarket.trader import PolymarketTrader
from utils.position_tracker import PositionTracker


def _settings(**overrides):
    values = {
        "paper_trading": True,
        "account_balance": 100.0,
        "max_risk_per_trade": 0.01,
        "default_stop_loss_pct": 0.02,
        "default_take_profit_pct": 0.15,
        "kelly_fraction_cap": 0.25,
        "bankroll_floor": 5.0,
        "max_open_positions": 10,
        "max_total_exposure": 1.0,
        "max_daily_drawdown": 0.10,
        "execution_entry_cutoff_seconds": 90,
        "execution_force_exit_seconds": 60,
        "execution_take_profit_pct": 0.10,
        "execution_stop_loss_pct": 0.08,
        "max_active_positions_per_market": 1,
        "max_entries_per_market": 1,
        "max_risk_per_market": 0.20,
        "close_order_retry_attempts": 3,
        "close_order_retry_delay_seconds": 0.0,
        "entry_min_seconds_remaining": 30,
        "min_shares_per_order": 1,
        "strategy_mom_upper": 1.0,
        "snipe_min_edge": 0.30,
        "sniper_max_entry_price": 0.45,
        "tp_partial_pct": 0.05,
        "tp_full_pct": 0.10,
        "dynamic_tp_enabled": False,
        "dynamic_tp_boost_factor": 0.5,
        "let_profit_run": False,
        "let_profit_run_min_seconds": 60,
        "panic_sell_max_slippage": 0.08,
        "panic_sell_delta_threshold": 5.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _trader(settings=None) -> PolymarketTrader:
    trader = PolymarketTrader()
    trader.settings = settings or _settings()
    trader.tracker = PositionTracker(settings=trader.settings)
    trader.order_manager = PolymarketOrderManager(
        account_balance=trader.settings.account_balance,
        max_risk_per_trade=trader.settings.max_risk_per_trade,
        stop_loss_pct=trader.settings.default_stop_loss_pct,
        kelly_fraction_cap=trader.settings.kelly_fraction_cap,
    )
    trader.client = MagicMock()
    return trader


def _open_position(trader: PolymarketTrader, token_id: str = "yes-token"):
    return trader.tracker.open_position(
        symbol="pm-5m-btc",
        source="polymarket",
        side="BUY",
        entry_price=0.50,
        size=10.0,
        stop_loss=0.46,
        take_profit=0.55,
        order_id="entry-1",
        metadata={"token_id": token_id, "outcome": "YES"},
    )


def _market() -> GammaMarket:
    return GammaMarket(
        market_id="pm-5m-btc",
        question="Will BTC close above PTB?",
        volume=1000.0,
        liquidity=1000.0,
        end_date_iso="",
    )


class ExecutionRiskControlTests(unittest.TestCase):
    def test_forced_exit_closes_position_at_sixty_seconds(self) -> None:
        trader = _trader()
        _open_position(trader)
        trader.client.get_orderbook.return_value = OrderbookSnapshot("yes-token", 0.54, 0.56, 0.02, 10, 10)

        trader.enforce_pre_close_exits(countdown=60)

        self.assertEqual(trader.tracker.open_positions(), [])
        closed = trader.tracker.closed_positions()
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].exit_reason, "forced_exit")
        self.assertAlmostEqual(closed[0].exit_price, 0.54)

    def test_close_order_retries_three_times_before_success(self) -> None:
        trader = _trader()
        pos = _open_position(trader)
        receipt = OrderReceipt(
            order_id="close-1",
            status="paper",
            token_id="yes-token",
            side="SELL",
            price=0.54,
            size=10.0,
            filled_size=10.0,
            remaining_size=0.0,
        )
        trader._submit_order = MagicMock(side_effect=[None, None, receipt])

        ok = trader._close_position_with_retry(pos, reason="forced_exit", exit_price=0.54)

        self.assertTrue(ok)
        self.assertEqual(trader._submit_order.call_count, 3)
        self.assertEqual(trader.tracker.open_positions(), [])

    def test_take_profit_closes_at_ten_percent_unrealized_pnl(self) -> None:
        trader = _trader()
        _open_position(trader)
        trader.client.get_orderbook.return_value = OrderbookSnapshot("yes-token", 0.55, 0.57, 0.02, 10, 10)

        trader.check_take_profit(countdown=180)

        self.assertEqual(trader.tracker.open_positions(), [])
        self.assertEqual(trader.tracker.closed_positions()[0].exit_reason, "take_profit")

    def test_stop_loss_closes_at_minus_eight_percent_unrealized_pnl(self) -> None:
        trader = _trader()
        _open_position(trader)
        trader.client.get_orderbook.return_value = OrderbookSnapshot("yes-token", 0.459, 0.47, 0.011, 10, 10)

        trader.check_stop_loss(countdown=180)

        self.assertEqual(trader.tracker.open_positions(), [])
        self.assertEqual(trader.tracker.closed_positions()[0].exit_reason, "stop_loss")

    def test_entry_skips_when_time_to_close_under_ninety_seconds(self) -> None:
        trader = _trader()
        trader.ptb_tracker = MagicMock()
        trader.ptb_tracker.get_market_ptb.return_value = SimpleNamespace(
            is_above_ptb=True,
            price_to_beat=100.0,
            current_price=101.0,
            price_diff_pct=0.01,
            seconds_remaining=89,
            epoch_start_ts=123,
        )
        trader.client.get_orderbook.return_value = OrderbookSnapshot("yes-token", 0.49, 0.50, 0.01, 10, 10)
        signal = SignalResult(
            asset="BTC",
            side="YES",
            score=0.70,
            momentum_pct=0.4,
            rsi=50.0,
            vol_ratio=1.0,
            skip_reason="",
            strategy="reversion",
        )
        quant = SimpleNamespace(get_quant_data=lambda _ticker: {})

        with patch("polymarket.trader.compute_realtime_signal", return_value=signal), \
             patch("polymarket.trader.get_quant_feed", return_value=quant):
            outcome = trader._analyze_market(_market())

        self.assertTrue(outcome.skipped)
        self.assertIn("Entry cutoff", outcome.skip_reason)
        self.assertEqual(trader.tracker.open_positions(), [])

    def test_entry_skips_when_market_already_has_active_position(self) -> None:
        trader = _trader()
        _open_position(trader)
        trader.ptb_tracker = MagicMock()
        trader.ptb_tracker.get_market_ptb.return_value = SimpleNamespace(
            is_above_ptb=True,
            price_to_beat=100.0,
            current_price=101.0,
            price_diff_pct=0.01,
            seconds_remaining=200,
            epoch_start_ts=123,
        )
        trader.client.get_orderbook.return_value = OrderbookSnapshot("yes-token", 0.49, 0.50, 0.01, 10, 10)
        signal = SignalResult(
            asset="BTC",
            side="YES",
            score=0.70,
            momentum_pct=0.4,
            rsi=50.0,
            vol_ratio=1.0,
            skip_reason="",
            strategy="reversion",
        )
        quant = SimpleNamespace(get_quant_data=lambda _ticker: {})

        with patch("polymarket.trader.compute_realtime_signal", return_value=signal), \
             patch("polymarket.trader.get_quant_feed", return_value=quant):
            outcome = trader._analyze_market(_market())

        self.assertTrue(outcome.skipped)
        self.assertIn("Max active positions per market", outcome.skip_reason)
        self.assertEqual(len(trader.tracker.open_positions()), 1)


if __name__ == "__main__":
    unittest.main()
