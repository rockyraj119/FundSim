from datetime import date
from types import MethodType
import unittest

import pandas as pd

from services.market_data_service import MarketDataService


class MarketDataServiceBatchTests(unittest.TestCase):
    def test_get_latest_prices_batches_deduplicates_and_reuses_cache(self) -> None:
        svc = MarketDataService(cache_ttl_seconds=60)

        call_counts = {"historical": 0, "fallback": 0}
        historical_args: list[tuple[str, ...]] = []

        def fake_historical(self, tickers, start, end, interval="1d"):
            call_counts["historical"] += 1
            historical_args.append(tuple(tickers))
            if not isinstance(start, date) or not isinstance(end, date) or interval != "1d":
                raise AssertionError("Unexpected historical fetch arguments")
            idx = pd.date_range(start="2025-01-09", end="2025-01-10", freq="D")
            return pd.DataFrame(
                {
                    "AAPL": [100.0, 101.0],
                    "MSFT": [float("nan"), float("nan")],
                },
                index=idx,
            )

        def fake_fallback(self, ticker: str) -> float:
            call_counts["fallback"] += 1
            if ticker == "MSFT":
                return 250.0
            raise AssertionError(f"Unexpected fallback ticker: {ticker}")

        svc.get_historical_prices = MethodType(fake_historical, svc)
        svc._fetch_uncached_latest_price = MethodType(fake_fallback, svc)

        prices_first = svc.get_latest_prices(["aapl", "AAPL", " msft ", ""])
        self.assertEqual(prices_first["AAPL"], 101.0)
        self.assertEqual(prices_first["MSFT"], 250.0)
        self.assertEqual(call_counts["historical"], 1)
        self.assertEqual(call_counts["fallback"], 1)
        self.assertEqual(historical_args, [("AAPL", "MSFT")])

        prices_second = svc.get_latest_prices(["MSFT", "AAPL"])
        self.assertEqual(prices_second["AAPL"], 101.0)
        self.assertEqual(prices_second["MSFT"], 250.0)
        self.assertEqual(call_counts["historical"], 1)
        self.assertEqual(call_counts["fallback"], 1)

    def test_get_latest_price_preserves_valueerror_for_unavailable_ticker(self) -> None:
        svc = MarketDataService(cache_ttl_seconds=60)

        def fake_historical_empty(self, tickers, start, end, interval="1d"):
            return pd.DataFrame()

        def fake_fallback_raises(self, ticker: str) -> float:
            raise ValueError("unavailable")

        svc.get_historical_prices = MethodType(fake_historical_empty, svc)
        svc._fetch_uncached_latest_price = MethodType(fake_fallback_raises, svc)

        with self.assertRaisesRegex(ValueError, "Could not fetch price for ticker 'ZZZZ'."):
            svc.get_latest_price("zzzz")


if __name__ == "__main__":
    unittest.main()
