from datetime import date, datetime, timezone
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

import data.db as db_module
from data.db import init_db
from data.repositories import PortfoliosRepo, TransactionsRepo, UsersRepo
from services.analytics_service import AnalyticsService, TYPE_EFFECTS


class DeterministicAnalyticsService(AnalyticsService):
    """Analytics service with deterministic in-memory prices for repeatable tests."""

    def _download_prices(self, tickers: list[str], start: date, end: date) -> pd.DataFrame:
        tickers = sorted({t.upper() for t in tickers if t and t.upper() != "CASH"})
        if not tickers:
            return pd.DataFrame()

        idx = pd.date_range(start=start, end=end, freq="D")
        ordinals = np.array([ts.date().toordinal() for ts in idx], dtype=float)
        anchor = date(2020, 1, 1).toordinal()

        data: dict[str, np.ndarray] = {}
        for i, ticker in enumerate(tickers):
            base = 80.0 + (i * 35.0)
            data[ticker] = base + ((ordinals - anchor) * 0.15)
        return pd.DataFrame(data, index=idx)


class EquityCurveWindowParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db_module.DB_PATH
        db_module.DB_PATH = Path(self._tmpdir.name) / "portfolios.db"
        init_db()

        self.users = UsersRepo()
        self.portfolios = PortfoliosRepo()
        self.txns = TransactionsRepo()
        self.analytics = DeterministicAnalyticsService()

        self.user_id = self.users.create_user("tester", "hash")

    def tearDown(self) -> None:
        db_module.DB_PATH = self._old_db_path
        self._tmpdir.cleanup()

    def _seed_portfolio(
        self,
        *,
        name: str,
        creation: date,
        initial_cash: float,
        tx_specs: list[tuple[date, str, str, float, float]],
    ) -> int:
        portfolio_id = self.portfolios.create_portfolio(self.user_id, name, creation, initial_cash)
        cash = float(initial_cash)

        for tx_date, ticker, tx_type, price, qty in sorted(tx_specs, key=lambda row: row[0]):
            self.txns.insert_transaction(
                portfolio_id=portfolio_id,
                ticker=ticker,
                type_=tx_type,
                dt=datetime.combine(tx_date, datetime.min.time(), tzinfo=timezone.utc),
                price=float(price),
                quantity=float(qty),
            )
            sign_cash, _ = TYPE_EFFECTS[tx_type]
            if ticker.upper() == "CASH":
                cash += sign_cash * float(qty)
            else:
                cash += sign_cash * (float(price) * float(qty))

        self.portfolios.set_cash(portfolio_id, cash)
        return portfolio_id

    def test_window_curve_matches_full_history_slice_for_multiple_ranges(self) -> None:
        tx_specs = [
            (date(2024, 1, 3), "CASH", "DEPOSIT", 1.0, 500.0),
            (date(2024, 1, 10), "AAPL", "BUY", 100.0, 10.0),
            (date(2024, 1, 15), "MSFT", "BUY", 200.0, 5.0),
            (date(2024, 2, 1), "AAPL", "SELL", 110.0, 2.0),
            (date(2024, 3, 5), "CASH", "WITHDRAW", 1.0, 200.0),
            (date(2024, 3, 10), "MSFT", "SELL", 210.0, 1.0),
            (date(2024, 4, 1), "AAPL", "BUY", 120.0, 1.5),
            (date(2024, 4, 3), "AAPL", "UNDO_BUY", 120.0, 1.5),
            (date(2024, 5, 12), "GOOGL", "BUY", 150.0, 2.0),
            (date(2024, 6, 1), "CASH", "UNDO_DEPOSIT", 1.0, 100.0),
        ]
        pid = self._seed_portfolio(
            name="Parity Portfolio",
            creation=date(2024, 1, 1),
            initial_cash=10_000.0,
            tx_specs=tx_specs,
        )

        windows = [
            (date(2024, 1, 1), date(2024, 6, 30)),
            (date(2024, 2, 20), date(2024, 2, 25)),  # no transactions in-window: relies on opening state
            (date(2024, 3, 15), date(2024, 6, 30)),
            (date(2024, 5, 10), date(2024, 6, 10)),
        ]

        for start_date, end_date in windows:
            with self.subTest(start=start_date, end=end_date):
                full_curve = self.analytics.build_equity_curve(pid, end=end_date)
                expected = full_curve.loc[full_curve.index >= pd.Timestamp(start_date)].copy()
                window_curve = self.analytics.build_equity_curve(pid, start=start_date, end=end_date)
                pd.testing.assert_frame_equal(
                    window_curve,
                    expected,
                    check_exact=False,
                    atol=1e-9,
                    rtol=1e-9,
                )

    def test_cross_portfolio_handles_start_before_creation_without_pre_creation_rows(self) -> None:
        pid_a = self._seed_portfolio(
            name="A",
            creation=date(2024, 1, 1),
            initial_cash=2_000.0,
            tx_specs=[
                (date(2024, 1, 10), "AAPL", "BUY", 100.0, 5.0),
                (date(2024, 2, 1), "CASH", "DEPOSIT", 1.0, 100.0),
            ],
        )
        pid_b = self._seed_portfolio(
            name="B",
            creation=date(2024, 3, 1),
            initial_cash=3_000.0,
            tx_specs=[
                (date(2024, 3, 8), "MSFT", "BUY", 200.0, 4.0),
                (date(2024, 4, 4), "MSFT", "SELL", 210.0, 1.0),
            ],
        )

        result = self.analytics.compute_cross_portfolio_analytics(
            [pid_a, pid_b],
            start=date(2023, 1, 1),
            end=date(2024, 6, 1),
        )
        self.assertEqual(result.start_date, "2024-03-01")
        self.assertGreater(result.observations, 0)

    def test_cross_portfolio_pca_sanity_checks(self) -> None:
        pid_a = self._seed_portfolio(
            name="PCA-A",
            creation=date(2024, 1, 1),
            initial_cash=8_000.0,
            tx_specs=[
                (date(2024, 1, 5), "AAPL", "BUY", 100.0, 10.0),
                (date(2024, 2, 10), "MSFT", "BUY", 200.0, 2.0),
                (date(2024, 3, 15), "AAPL", "SELL", 120.0, 2.0),
            ],
        )
        pid_b = self._seed_portfolio(
            name="PCA-B",
            creation=date(2024, 1, 1),
            initial_cash=7_500.0,
            tx_specs=[
                (date(2024, 1, 7), "MSFT", "BUY", 210.0, 8.0),
                (date(2024, 2, 20), "CASH", "DEPOSIT", 1.0, 500.0),
                (date(2024, 3, 10), "GOOGL", "BUY", 150.0, 2.0),
            ],
        )
        pid_c = self._seed_portfolio(
            name="PCA-C",
            creation=date(2024, 1, 1),
            initial_cash=9_000.0,
            tx_specs=[
                (date(2024, 1, 8), "GOOGL", "BUY", 140.0, 5.0),
                (date(2024, 2, 5), "AAPL", "BUY", 110.0, 3.0),
                (date(2024, 3, 25), "GOOGL", "SELL", 160.0, 1.0),
            ],
        )

        result = self.analytics.compute_cross_portfolio_analytics(
            [pid_a, pid_b, pid_c],
            start=date(2024, 1, 1),
            end=date(2024, 6, 1),
        )

        returns_matrix = result.returns.to_numpy(dtype=float)
        centered = returns_matrix - np.mean(returns_matrix, axis=0, keepdims=True)
        expected_cov = np.cov(centered, rowvar=False, ddof=1)
        expected_corr = np.corrcoef(centered, rowvar=False)

        np.testing.assert_allclose(
            result.covariance.to_numpy(dtype=float),
            expected_cov,
            atol=1e-9,
            rtol=1e-9,
        )
        np.testing.assert_allclose(
            result.correlation.to_numpy(dtype=float),
            expected_corr,
            atol=1e-9,
            rtol=1e-9,
            equal_nan=True,
        )

        explained = result.explained_variance_ratio.to_numpy(dtype=float)
        self.assertAlmostEqual(float(np.nansum(explained)), 1.0, places=6)

        loadings = result.pca_loadings.to_numpy(dtype=float)
        gram = loadings.T @ loadings
        np.testing.assert_allclose(
            gram,
            np.eye(gram.shape[0]),
            atol=1e-6,
            rtol=1e-6,
        )


if __name__ == "__main__":
    unittest.main()
