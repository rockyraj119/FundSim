from datetime import date
from pathlib import Path
import sys

import matplotlib.pyplot as plt

# Ensure project root is on sys.path when running this file directly
ROOT = Path(__file__).resolve().parents[1]
ROOT_STR = str(ROOT)
if ROOT_STR not in sys.path:
    sys.path.insert(0, ROOT_STR)

from services.backtest_service import BacktestService
from services.analytics_service import AnalyticsService


def main() -> None:
    bt = BacktestService()
    analytics = AnalyticsService()

    curve = bt.run_equal_weight_backtest(
        tickers=["AAPL", "MSFT", "GOOGL"],
        initial_cash=10_000,
        start=date(2020, 1, 1),
        end=date(2024, 1, 1),
    )

    metrics = analytics.compute_metrics(curve)
    print(metrics)

    curve["equity"].plot(title="Backtest Equity Curve")
    plt.show()


if __name__ == "__main__":
    main()
