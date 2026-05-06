from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from polymarket.client import BUY, SELL, PolymarketClient


def _settings(paper: bool = True):
    return SimpleNamespace(
        paper_trading=paper,
        api_retry_attempts=1,
        api_retry_backoff_base=0.0,
        api_circuit_breaker_threshold=99,
        api_circuit_breaker_cooldown=0,
    )


def _client(paper: bool = True) -> tuple[PolymarketClient, MagicMock]:
    client = PolymarketClient()
    client.settings = _settings(paper=paper)
    mock_clob = MagicMock()
    mock_clob.create_order.return_value = {"signed": True}
    mock_clob.post_order.return_value = {
        "orderID": "ord-1",
        "status": "open",
        "price": "0.42",
        "size": "5",
        "filled_size": "0",
    }
    client._client = mock_clob
    return client, mock_clob


class PolymarketClientV2OrderTests(unittest.TestCase):
    def test_place_limit_order_supports_all_declared_order_types(self) -> None:
        for order_type in ("GTC", "GTD", "FOK", "FAK"):
            client, mock_clob = _client()

            receipt = client.place_limit_order(
                token_id="token-1",
                price=0.42,
                size=5.0,
                side=BUY,
                order_type=order_type,
                check_balance=False,
            )

            self.assertEqual(receipt.order_id, "ord-1")
            self.assertEqual(receipt.order_type, order_type)
            mock_clob.post_order.assert_called_once()
            self.assertEqual(mock_clob.post_order.call_args.args[1], order_type)

    def test_post_only_rejected_for_immediate_order_types(self) -> None:
        client, _ = _client()

        with self.assertRaises(ValueError):
            client.place_limit_order(
                token_id="token-1",
                price=0.42,
                size=5.0,
                side=BUY,
                order_type="FOK",
                post_only=True,
                check_balance=False,
            )

    def test_get_order_status_normalizes_mock_response(self) -> None:
        client, mock_clob = _client()
        mock_clob.get_order.return_value = {
            "id": "ord-2",
            "status": "matched",
            "asset_id": "token-2",
            "side": SELL,
            "price": "0.61",
            "size": "7",
            "filled_size": "7",
            "remaining_size": "0",
            "order_type": "GTC",
        }

        receipt = client.get_order_status("ord-2")

        self.assertEqual(receipt.order_id, "ord-2")
        self.assertEqual(receipt.status, "matched")
        self.assertEqual(receipt.token_id, "token-2")
        self.assertEqual(receipt.side, SELL)
        self.assertEqual(receipt.filled_size, 7.0)
        self.assertEqual(receipt.remaining_size, 0.0)

    def test_wait_for_fill_cancels_gtc_on_timeout(self) -> None:
        client, mock_clob = _client()
        mock_clob.get_order.return_value = {
            "id": "ord-1",
            "status": "open",
            "asset_id": "token-1",
            "side": BUY,
            "price": "0.42",
            "size": "5",
            "filled_size": "0",
            "remaining_size": "5",
            "order_type": "GTC",
        }

        receipt = client.place_limit_order(
            token_id="token-1",
            price=0.42,
            size=5.0,
            side=BUY,
            order_type="GTC",
            timeout_sec=0.0,
            check_balance=False,
        )

        mock_clob.cancel.assert_called_once_with("ord-1")
        self.assertEqual(receipt.status, "timeout_cancelled")
        self.assertEqual(receipt.filled_size, 0.0)
        self.assertEqual(receipt.remaining_size, 5.0)

    def test_live_order_checks_balance_before_posting(self) -> None:
        client, mock_clob = _client(paper=False)

        with patch.object(client, "get_balance_allowance", return_value={"balance": 1.0, "allowance": 1.0}):
            with self.assertRaises(RuntimeError):
                client.place_limit_order(
                    token_id="token-1",
                    price=0.50,
                    size=5.0,
                    side=BUY,
                    order_type="GTC",
                )

        mock_clob.post_order.assert_not_called()


if __name__ == "__main__":
    unittest.main()
