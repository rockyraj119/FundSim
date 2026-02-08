from dataclasses import dataclass
from datetime import date, datetime, timezone, timedelta
from math import sqrt
import threading
from typing import Dict, Iterable, Tuple

import numpy as np
import pandas as pd
import yfinance as yf

from data.repositories import PortfoliosRepo, TransactionsRepo
from services.errors import AnalyticsComputationError, AnalyticsDataError, AnalyticsInputError


# Transaction type -> (cash_sign, shares_sign)
TYPE_EFFECTS = {
    "BUY": (-1.0, +1.0),
    "SELL": (+1.0, -1.0),
    "DEPOSIT": (+1.0,  0.0),
    "WITHDRAW": (-1.0, 0.0),
    "UNDO_BUY": (+1.0, -1.0),
    "UNDO_SELL": (-1.0, +1.0),
    "UNDO_DEPOSIT": (-1.0, 0.0),
    "UNDO_WITHDRAW": (+1.0, 0.0),
}


@dataclass(frozen=True)
class AnalyticsMetrics:
    start_date: str
    end_date: str
    start_equity: float
    end_equity: float
    total_return: float
    cagr: float
    rolling_volatility: float
    rolling_window_days: int
    sharpe: float
    max_drawdown: float


@dataclass(frozen=True)
class CrossPortfolioAnalytics:
    start_date: str
    end_date: str
    portfolio_ids: list[int]
    portfolio_labels: list[str]
    observations: int
    equity_curves: pd.DataFrame
    returns: pd.DataFrame
    covariance: pd.DataFrame
    correlation: pd.DataFrame
    pca_eigenvalues: pd.Series
    explained_variance_ratio: pd.Series
    pca_loadings: pd.DataFrame


class AnalyticsService:
    """
    Builds equity curve by replaying transaction history (event-sourcing).
    Values holdings using daily close prices from yfinance.
    """

    def __init__(self, portfolios_repo: PortfoliosRepo | None = None, txns_repo: TransactionsRepo | None = None):
        self._portfolios = portfolios_repo or PortfoliosRepo()
        self._txns = txns_repo or TransactionsRepo()
        self._price_cache: Dict[Tuple[Tuple[str, ...], str, str], pd.DataFrame] = {}
        self._price_cache_lock = threading.Lock()

    @staticmethod
    def _parse_iso_dt(s: str) -> datetime:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    @staticmethod
    def _validate_date_window(start_date: date | None, end_date: date, today: date) -> None:
        if start_date is not None and start_date > today:
            raise AnalyticsInputError(f"Start date cannot be in the future (today is {today.isoformat()}).")
        if end_date > today:
            raise AnalyticsInputError(f"End date cannot be in the future (today is {today.isoformat()}).")
        if start_date is not None and end_date < start_date:
            raise AnalyticsInputError("End date must be >= start date.")

    def _download_prices(self, tickers: list[str], start: date, end: date) -> pd.DataFrame:
        tickers = sorted({t.upper() for t in tickers if t and t.upper() != "CASH"})
        if not tickers:
            return pd.DataFrame()

        key = (tuple(tickers), start.isoformat(), end.isoformat())
        with self._price_cache_lock:
            cached = self._price_cache.get(key)
        if cached is not None:
            return cached.copy()

        end_plus = end + timedelta(days=1)

        df = yf.download(
            tickers=" ".join(tickers),
            start=start.isoformat(),
            end=end_plus.isoformat(),
            interval="1d",
            auto_adjust=False,
            progress=False,
            group_by="column",
            threads=True,
        )

        if df is None or df.empty:
            prices = pd.DataFrame()
        else:
            close = df["Close"]
            if isinstance(close, pd.Series):
                prices = close.to_frame(name=tickers[0])
            else:
                prices = close.copy()
                prices.columns = [str(c).upper() for c in prices.columns]

        if not prices.empty:
            prices.index = pd.to_datetime(prices.index)
            prices = prices.sort_index()

        with self._price_cache_lock:
            self._price_cache[key] = prices.copy()
        return prices

    @staticmethod
    def _derive_initial_cash(current_cash: float, txns: Iterable) -> float:
        net = 0.0
        for r in txns:
            ttype = str(r["Type"]).upper()
            if ttype not in TYPE_EFFECTS:
                continue
            sign_cash, _ = TYPE_EFFECTS[ttype]
            ticker = str(r["Ticker"]).upper()
            price = float(r["Price"])
            qty = float(r["Quantity"])
            if ticker == "CASH":
                net += sign_cash * qty
            else:
                net += sign_cash * (price * qty)
        return float(current_cash - net)


    def build_equity_curve(self, portfolio_id: int, start: date | None = None, end: date | None = None) -> pd.DataFrame:
        p = self._portfolios.get_portfolio(portfolio_id)
        creation = date.fromisoformat(str(p["CreationDate"]))
        current_cash = float(p["CurrentCash"])
        txns = self._txns.list_all(portfolio_id)

        today = datetime.now(timezone.utc).date()
        start_date = start or creation
        end_date = end or today
        self._validate_date_window(start_date=start_date, end_date=end_date, today=today)

        events: list[dict] = []
        for r in txns:
            ttype = str(r["Type"]).upper()
            if ttype not in TYPE_EFFECTS:
                continue
            events.append(
                {
                    "date": self._parse_iso_dt(str(r["Date"])).date(),
                    "type": ttype,
                    "ticker": str(r["Ticker"]).upper(),
                    "price": float(r["Price"]),
                    "qty": float(r["Quantity"]),
                }
            )

        cash = float(self._derive_initial_cash(current_cash, txns))
        opening_holdings: Dict[str, float] = {}

        for e in events:
            if e["date"] >= start_date:
                break
            sign_cash, sign_shares = TYPE_EFFECTS[e["type"]]
            ticker = e["ticker"]

            if ticker == "CASH":
                cash += sign_cash * e["qty"]
                continue

            opening_holdings[ticker] = opening_holdings.get(ticker, 0.0) + (sign_shares * e["qty"])
            cash += sign_cash * (e["price"] * e["qty"])

        tickers_in_window: set[str] = {
            t for t, qty in opening_holdings.items()
            if abs(float(qty)) > 1e-12
        }
        tx_by_date: Dict[date, list[dict]] = {}
        for e in events:
            d = e["date"]
            if d < start_date or d > end_date:
                continue
            tx_by_date.setdefault(d, []).append(e)
            if e["ticker"] != "CASH":
                tickers_in_window.add(e["ticker"])

        tickers = sorted(tickers_in_window)

        # 🔧 FIX: fetch buffer to ensure prices exist
        fetch_start = start_date - timedelta(days=10)
        prices = self._download_prices(tickers, fetch_start, end_date)

        idx_fetch = pd.date_range(start=fetch_start, end=end_date, freq="D")

        if prices.empty:
            prices_daily = pd.DataFrame(index=idx_fetch, columns=tickers, dtype=float)
        else:
            prices_daily = prices.reindex(idx_fetch).ffill()

        # slice back to requested window
        idx = pd.date_range(start=start_date, end=end_date, freq="D")
        prices_daily = prices_daily.reindex(idx).ffill()

        cols = list(prices_daily.columns)
        col_index = {t: i for i, t in enumerate(cols)}
        q = np.zeros(len(cols), dtype=float)
        for ticker, qty in opening_holdings.items():
            i = col_index.get(ticker)
            if i is not None:
                q[i] = float(qty)

        equity, cash_series, hold_series = [], [], []

        for ts in prices_daily.index:
            d = ts.date()

            for tx in tx_by_date.get(d, []):
                sign_cash, sign_shares = TYPE_EFFECTS[tx["type"]]
                ticker = tx["ticker"]

                if ticker == "CASH":
                    cash += sign_cash * tx["qty"]
                    continue

                i = col_index.get(ticker)
                if i is not None:
                    q[i] += sign_shares * tx["qty"]

                cash += sign_cash * (tx["price"] * tx["qty"])

            price_row = prices_daily.loc[ts].to_numpy(dtype=float)
            holdings_value = float(np.nansum(q * price_row))
            total = cash + holdings_value

            cash_series.append(cash)
            hold_series.append(holdings_value)
            equity.append(total)

        return pd.DataFrame(
            {"cash": cash_series, "holdings_value": hold_series, "equity": equity},
            index=prices_daily.index,
        )

    def compute_metrics(
        self,
        equity_curve: pd.DataFrame,
        risk_free_rate: float = 0.0,
        rolling_window_days: int = 30,
        annualize_rolling: bool = True,
    ) -> AnalyticsMetrics:
        eq = equity_curve["equity"].astype(float)
        start_equity = float(eq.iloc[0])
        end_equity = float(eq.iloc[-1])

        total_return = (end_equity / start_equity) - 1.0 if start_equity > 0 else float("nan")
        daily = eq.pct_change().dropna()
        window = max(2, int(rolling_window_days))

        if len(daily) < 2:
            rolling_vol = sharpe = cagr = mdd = float("nan")
        else:
            rolling = daily.rolling(window=window, min_periods=window).std(ddof=1)
            rolling_vol = float(rolling.iloc[-1]) if not rolling.empty else float("nan")
            if annualize_rolling and rolling_vol == rolling_vol:
                rolling_vol *= sqrt(252)

            annual_vol = float(daily.std(ddof=1) * sqrt(252))
            ann_return = float(daily.mean() * 252)
            sharpe = float((ann_return - risk_free_rate) / annual_vol) if annual_vol > 1e-12 else float("nan")

            years = (equity_curve.index[-1] - equity_curve.index[0]).days / 365.25
            cagr = float((end_equity / start_equity) ** (1.0 / years) - 1.0) if years > 0 else float("nan")

            running_max = eq.cummax()
            dd = (eq / running_max) - 1.0
            mdd = float(dd.min())

        return AnalyticsMetrics(
            start_date=str(equity_curve.index[0].date()),
            end_date=str(equity_curve.index[-1].date()),
            start_equity=start_equity,
            end_equity=end_equity,
            total_return=float(total_return),
            cagr=float(cagr),
            rolling_volatility=float(rolling_vol),
            rolling_window_days=window,
            sharpe=float(sharpe),
            max_drawdown=float(mdd),
        )

    def compute_cross_portfolio_analytics(
        self,
        portfolio_ids: Iterable[int],
        start: date | None = None,
        end: date | None = None,
    ) -> CrossPortfolioAnalytics:
        unique_ids = list(dict.fromkeys(int(pid) for pid in portfolio_ids))
        if len(unique_ids) < 2:
            raise AnalyticsInputError("Select at least 2 portfolios for cross-portfolio analytics.")

        today = datetime.now(timezone.utc).date()
        end_date = end or today
        self._validate_date_window(start_date=start, end_date=end_date, today=today)

        portfolio_labels: list[str] = []
        equity_series: list[pd.Series] = []

        for pid in unique_ids:
            portfolio = self._portfolios.get_portfolio(pid)
            label = f'{str(portfolio["Name"])} (ID {pid})'
            creation = date.fromisoformat(str(portfolio["CreationDate"]))
            if end_date < creation:
                raise AnalyticsInputError(
                    f"Selected end date {end_date.isoformat()} is before "
                    f"{label} creation date {creation.isoformat()}."
                )
            effective_start = creation if start is None else max(start, creation)
            curve = self.build_equity_curve(pid, start=effective_start, end=end_date)
            eq = curve["equity"].astype(float)
            if eq.empty:
                raise AnalyticsDataError(f"No equity data available for portfolio {pid} in the selected period.")

            portfolio_labels.append(label)
            equity_series.append(eq.rename(label))

        equity_curves = (
            pd.concat(equity_series, axis=1, join="inner")
            .sort_index()
            .replace([np.inf, -np.inf], np.nan)
            .dropna(how="any")
        )

        if len(equity_curves) < 3:
            raise AnalyticsDataError("Need at least 3 aligned days across portfolios to compute cross analytics.")

        returns = (
            equity_curves
            .pct_change()
            .replace([np.inf, -np.inf], np.nan)
            .dropna(how="any")
        )
        if len(returns) < 2:
            raise AnalyticsDataError("Need at least 2 aligned return observations across selected portfolios.")

        r = returns.to_numpy(dtype=float)
        r_centered = r - np.mean(r, axis=0, keepdims=True)
        cov_arr = np.cov(r_centered, rowvar=False, ddof=1)
        corr_arr = np.corrcoef(r_centered, rowvar=False)

        if np.ndim(cov_arr) == 0:
            cov_arr = np.array([[float(cov_arr)]], dtype=float)
        if np.ndim(corr_arr) == 0:
            corr_arr = np.array([[float(corr_arr)]], dtype=float)

        cov_arr = (cov_arr + cov_arr.T) / 2.0

        eigvals, eigvecs = np.linalg.eigh(cov_arr)
        order = np.argsort(eigvals)[::-1]
        eigvals = eigvals[order]
        eigvecs = eigvecs[:, order]

        gram = eigvecs.T @ eigvecs
        if not np.allclose(gram, np.eye(gram.shape[0]), atol=1e-6, rtol=1e-6):
            raise AnalyticsComputationError("Internal PCA check failed: eigenvectors are not orthonormal.")

        total_var = float(np.nansum(eigvals))
        if total_var > 1e-15:
            explained = eigvals / total_var
            explained_sum = float(np.nansum(explained))
            if explained_sum > 1e-15 and np.isfinite(explained_sum):
                explained = explained / explained_sum
            if abs(float(np.nansum(explained)) - 1.0) > 1e-6:
                raise AnalyticsComputationError("Internal PCA check failed: explained variance does not sum to 1.")
        else:
            explained = np.full_like(eigvals, np.nan, dtype=float)

        pc_names = [f"PC{i + 1}" for i in range(len(portfolio_labels))]

        covariance = pd.DataFrame(cov_arr, index=portfolio_labels, columns=portfolio_labels)
        correlation = pd.DataFrame(corr_arr, index=portfolio_labels, columns=portfolio_labels)
        pca_eigenvalues = pd.Series(eigvals, index=pc_names, name="eigenvalue")
        explained_variance_ratio = pd.Series(explained, index=pc_names, name="explained_variance_ratio")
        pca_loadings = pd.DataFrame(eigvecs, index=portfolio_labels, columns=pc_names)

        return CrossPortfolioAnalytics(
            start_date=str(equity_curves.index[0].date()),
            end_date=str(equity_curves.index[-1].date()),
            portfolio_ids=unique_ids,
            portfolio_labels=portfolio_labels,
            observations=int(len(returns)),
            equity_curves=equity_curves,
            returns=returns,
            covariance=covariance,
            correlation=correlation,
            pca_eigenvalues=pca_eigenvalues,
            explained_variance_ratio=explained_variance_ratio,
            pca_loadings=pca_loadings,
        )
