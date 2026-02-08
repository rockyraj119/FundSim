from datetime import date
from typing import Dict, List

import pandas as pd

from services.market_data_service import MarketDataService
from services.errors import BacktestDataError, BacktestInputError


class BacktestService:
    """
    Historical backtesting engine.

    Implements:
    - Equal-weight portfolio
    - Periodic rebalancing (monthly by default)
    - Daily equity curve generation

    NOTE:
    - This is a pure simulation
    - No database writes occur
    """

    def __init__(self, market: MarketDataService | None = None):
        self.market = market or MarketDataService()

    def run_equal_weight_backtest(
        self,
        tickers: List[str],
        initial_cash: float,
        start: date,
        end: date,
        rebalance_freq: str = "ME",  # monthly
    ) -> pd.DataFrame:
        """
        Runs an equal-weight backtest.

        Returns:
            DataFrame indexed by date with column:
            - equity
        """

        tickers = [t.upper() for t in tickers if t and t.upper() != "CASH"]
        if not tickers:
            raise BacktestInputError("At least one valid ticker is required.")

        prices = self.market.get_historical_prices(
            tickers=tickers,
            start=start,
            end=end,
            interval="1d",
        )

        if prices.empty:
            raise BacktestDataError("No price data returned for backtest period.")

        price_cols = set(str(c).upper() for c in prices.columns)
        missing_cols = [
            t for t in tickers
            if t not in price_cols or prices[t].isna().all()
        ]
        if missing_cols:
            prices = prices.drop(columns=[c for c in missing_cols if c in prices.columns])
            tickers = [t for t in tickers if t not in missing_cols]
            if not tickers:
                missing_str = ", ".join(sorted(missing_cols))
                raise BacktestDataError(f"No price data for tickers: {missing_str}")

        prices = prices.ffill().dropna(how="any")
        if prices.empty:
            raise BacktestDataError("No overlapping price data for all tickers in the selected range.")

        tickers = list(prices.columns)
        dates = prices.index

        dropped_tickers = missing_cols if missing_cols else []

        # Portfolio state
        cash = float(initial_cash)
        holdings: Dict[str, float] = {t: 0.0 for t in tickers}

        equity_series = []

        # Determine rebalance dates
        rebalance_dates = (prices.resample(rebalance_freq).last().index)
        
        # Ensure initial allocation happens on the first available date
        if dates[0] not in rebalance_dates:
            rebalance_dates = rebalance_dates.union(pd.DatetimeIndex([dates[0]]))

        for d in dates:
            price_row = prices.loc[d]

            # Rebalance step
            if d in rebalance_dates:
                total_equity = cash + sum(
                    holdings[t] * price_row[t] for t in tickers
                )

                target_value_per_asset = total_equity / len(tickers)

                for t in tickers:
                    current_value = holdings[t] * price_row[t]
                    delta_value = target_value_per_asset - current_value

                    shares_to_trade = delta_value / price_row[t]

                    holdings[t] += shares_to_trade
                    cash -= shares_to_trade * price_row[t]

            # Daily equity calculation
            holdings_value = sum(
                holdings[t] * price_row[t] for t in tickers
            )

            equity_series.append(cash + holdings_value)

        equity_curve = pd.DataFrame(
            {"equity": equity_series},
            index=dates,
        )
        if dropped_tickers:
            equity_curve.attrs["dropped_tickers"] = dropped_tickers

        return equity_curve
