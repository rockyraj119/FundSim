from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import time
import unittest

import numpy as np
import pandas as pd

import data.db as db_module
from data.db import init_db
from data.repositories import PortfoliosRepo, TransactionsRepo, UsersRepo
from services.analytics_service import AnalyticsService, TYPE_EFFECTS


class DeterministicAnalyticsService(AnalyticsService):
    """Analytics service with deterministic prices so performance tests are stable."""

    def _download_prices(self, tickers: list[str], start: date, end: date) -> pd.DataFrame:
        tickers = sorted({t.upper() for t in tickers if t and t.upper() != "CASH"})
        if not tickers:
            return pd.DataFrame()

        idx = pd.date_range(start=start, end=end, freq="D")
        ordinals = np.array([ts.date().toordinal() for ts in idx], dtype=float)
        anchor = date(2020, 1, 1).toordinal()

        data: dict[str, np.ndarray] = {}
        for i, ticker in enumerate(tickers):
            base = 100.0 + (i * 50.0)
            data[ticker] = base + ((ordinals - anchor) * 0.08)
        return pd.DataFrame(data, index=idx)


class EquityCurvePerformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db_module.DB_PATH
        db_module.DB_PATH = Path(self._tmpdir.name) / "portfolios.db"
        init_db()

        self.users = UsersRepo()
        self.portfolios = PortfoliosRepo()
        self.txns = TransactionsRepo()
        self.analytics = DeterministicAnalyticsService()
        self.user_id = self.users.create_user("perf_user", "hash")

    def tearDown(self) -> None:
        db_module.DB_PATH = self._old_db_path
        self._tmpdir.cleanup()

    def _seed_large_portfolio(self) -> int:
        creation = date(2015, 1, 1)
        end_date = date(2025, 12, 31)
        initial_cash = 50_000.0

        pid = self.portfolios.create_portfolio(self.user_id, "Perf Portfolio", creation, initial_cash)
        cash = float(initial_cash)

        cursor = creation + timedelta(days=7)
        week = 0
        while cursor <= end_date:
            tx_specs: list[tuple[str, str, float, float]] = [
                ("CASH", "DEPOSIT", 1.0, 40.0),
                ("AAPL", "BUY", 100.0 + (week % 20), 0.3),
            ]
            if week % 3 == 0:
                tx_specs.append(("AAPL", "SELL", 101.0 + (week % 20), 0.1))
            if week % 10 == 0:
                tx_specs.append(("MSFT", "BUY", 200.0 + (week % 15), 0.2))
            if week % 15 == 0:
                tx_specs.append(("GOOGL", "BUY", 150.0 + (week % 10), 0.15))

            for ticker, tx_type, price, qty in tx_specs:
                self.txns.insert_transaction(
                    portfolio_id=pid,
                    ticker=ticker,
                    type_=tx_type,
                    dt=datetime.combine(cursor, datetime.min.time(), tzinfo=timezone.utc),
                    price=float(price),
                    quantity=float(qty),
                )
                sign_cash, _ = TYPE_EFFECTS[tx_type]
                if ticker == "CASH":
                    cash += sign_cash * qty
                else:
                    cash += sign_cash * (price * qty)

            cursor += timedelta(days=7)
            week += 1

        self.portfolios.set_cash(pid, cash)
        return pid

    @staticmethod
    def _best_time(fn, repeats: int = 3) -> float:
        samples: list[float] = []
        for _ in range(repeats):
            t0 = time.perf_counter()
            fn()
            samples.append(time.perf_counter() - t0)
        return min(samples)

    def test_window_curve_is_faster_than_full_history_slice(self) -> None:
        pid = self._seed_large_portfolio()
        start_date = date(2025, 10, 1)
        end_date = date(2025, 12, 31)

        full_curve = self.analytics.build_equity_curve(pid, end=end_date)
        expected = full_curve.loc[full_curve.index >= pd.Timestamp(start_date)].copy()
        window_curve = self.analytics.build_equity_curve(pid, start=start_date, end=end_date)
        pd.testing.assert_frame_equal(window_curve, expected, check_exact=False, atol=1e-9, rtol=1e-9)

        def compute_full_then_slice() -> None:
            curve = self.analytics.build_equity_curve(pid, end=end_date)
            _ = curve.loc[curve.index >= pd.Timestamp(start_date)]

        def compute_window_direct() -> None:
            _ = self.analytics.build_equity_curve(pid, start=start_date, end=end_date)

        # Warm up once to avoid including first-call setup overhead.
        compute_full_then_slice()
        compute_window_direct()

        full_time = self._best_time(compute_full_then_slice)
        window_time = self._best_time(compute_window_direct)

        self.assertLess(
            window_time,
            full_time,
            msg=f"Expected direct window build to be faster (full={full_time:.4f}s, window={window_time:.4f}s).",
        )

        if full_time >= 0.01:
            self.assertLessEqual(
                window_time / full_time,
                0.75,
                msg=(
                    "Expected meaningful speedup for short windows "
                    f"(full={full_time:.4f}s, window={window_time:.4f}s)."
                ),
            )


if __name__ == "__main__":
    unittest.main()
