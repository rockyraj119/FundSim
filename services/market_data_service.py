"""Fetch and cache market prices using yfinance with a simple TTL cache."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import threading
from typing import Dict

import pandas as pd

import yfinance as yf

@dataclass
class CachedPrice:
    """Cached price payload stored with the fetch timestamp."""

    price: float
    fetched_at: datetime


class MarketDataService:
    """Thin wrapper around yfinance that caches prices for a short window."""

    def __init__(self, cache_ttl_seconds: int = 60) -> None:
        """Create a price cache with a given TTL in seconds."""
        self._ttl = timedelta(seconds=int(cache_ttl_seconds))
        self._cache: Dict[str, CachedPrice] = {}
        self._cache_lock = threading.Lock()

    @staticmethod
    def _normalize_ticker(ticker: str) -> str:
        return ticker.strip().upper()

    def _fetch_uncached_latest_price(self, ticker: str) -> float:
        tk = yf.Ticker(ticker)

        price = None
        try:
            fi = getattr(tk, "fast_info", None)
            if fi and fi.get("last_price") is not None:
                price = float(fi["last_price"])
        except Exception:
            price = None

        if price is None:
            hist = tk.history(period="5d", interval="1d")
            close = None if hist is None else hist.get("Close")
            if close is None or close.empty:
                raise ValueError(f"Could not fetch price for ticker '{ticker}'.")
            price = float(close.iloc[-1])

        return float(price)

    def get_latest_prices(self, tickers: list[str]) -> Dict[str, float]:
        """Return latest prices for multiple tickers, reusing cache and batching fetches."""
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in tickers:
            t = self._normalize_ticker(str(raw))
            if not t or t in seen:
                continue
            seen.add(t)
            normalized.append(t)

        if not normalized:
            return {}

        now = datetime.now(timezone.utc)
        prices: Dict[str, float] = {}
        missing: list[str] = []

        with self._cache_lock:
            for t in normalized:
                cached = self._cache.get(t)
                if cached and (now - cached.fetched_at) <= self._ttl:
                    prices[t] = float(cached.price)
                else:
                    missing.append(t)

        if not missing:
            return prices

        fetched: Dict[str, float] = {}

        end_date = now.date()
        start_date = end_date - timedelta(days=10)
        try:
            historical = self.get_historical_prices(missing, start=start_date, end=end_date, interval="1d")
        except Exception:
            historical = pd.DataFrame()

        if not historical.empty:
            for t in missing:
                if t not in historical.columns:
                    continue
                series = historical[t].dropna()
                if series.empty:
                    continue
                fetched[t] = float(series.iloc[-1])

        for t in missing:
            if t in fetched:
                continue
            try:
                fetched[t] = self._fetch_uncached_latest_price(t)
            except Exception:
                continue

        if fetched:
            with self._cache_lock:
                for t, price in fetched.items():
                    self._cache[t] = CachedPrice(price=float(price), fetched_at=now)
            prices.update(fetched)

        return prices

    def get_latest_price(self, ticker: str) -> float:
        """Return the most recent price for a ticker, using cache when fresh."""
        t = self._normalize_ticker(ticker)
        if not t:
            raise ValueError("Ticker cannot be empty.")
        prices = self.get_latest_prices([t])
        if t not in prices:
            raise ValueError(f"Could not fetch price for ticker '{t}'.")
        return float(prices[t])
    
    def get_historical_prices(
        self,
        tickers: list[str],
        start: date,
        end: date,
        interval: str = "1d",
    ) -> pd.DataFrame:
        """
        Returns daily close prices indexed by date.
        Columns = tickers (upper-case).
        """

        tickers = sorted({t.upper() for t in tickers if t and t.upper() != "CASH"})
        if not tickers:
            return pd.DataFrame()

        # yfinance end is exclusive
        end_plus = end + timedelta(days=1)

        df = yf.download(
            tickers=" ".join(tickers),
            start=start.isoformat(),
            end=end_plus.isoformat(),
            interval=interval,
            auto_adjust=False,
            progress=False,
            threads=True,
            group_by="column",
        )

        if df is None or df.empty:
            return pd.DataFrame()

        close = df["Close"]

        if isinstance(close, pd.Series):
            prices = close.to_frame(name=tickers[0])
        else:
            prices = close.copy()
            prices.columns = [str(c).upper() for c in prices.columns]

        prices.index = pd.to_datetime(prices.index)
        return prices.sort_index()
