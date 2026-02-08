"""Service for exporting portfolio data to excel/csv file."""

from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from data.repositories import TransactionsRepo
from services.analytics_service import AnalyticsService
from services.portfolio_service import PortfolioService


class ExportService:
    def __init__(self, analytics: AnalyticsService, portfolio_service: PortfolioService, txns_repo: TransactionsRepo | None = None):
        self._analytics = analytics
        self._portfolio_service = portfolio_service
        self._txns = txns_repo or TransactionsRepo()

    def export_csv(self, portfolio_id: int, folder: Path) -> list[Path]:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

        snap = self._portfolio_service.get_portfolio_snapshot(portfolio_id)
        holdings_df = pd.DataFrame(snap.holdings)
        txns_df = pd.DataFrame([dict(r) for r in self._txns.list_all(portfolio_id)])

        curve = self._analytics.build_equity_curve(portfolio_id)
        metrics = self._analytics.compute_metrics(curve)
        metrics_df = pd.DataFrame([asdict(metrics)])

        paths = [
            folder / f"portfolio_{portfolio_id}_holdings_{ts}.csv",
            folder / f"portfolio_{portfolio_id}_transactions_{ts}.csv",
            folder / f"portfolio_{portfolio_id}_metrics_{ts}.csv",
            folder / f"portfolio_{portfolio_id}_equity_curve_{ts}.csv",
        ]

        holdings_df.to_csv(paths[0], index=False)
        txns_df.to_csv(paths[1], index=False)
        metrics_df.to_csv(paths[2], index=False)
        curve.reset_index(names="Date").to_csv(paths[3], index=False)

        return paths

    def export_excel(self, portfolio_id: int, filepath: Path) -> Path:
        filepath = Path(filepath)
        filepath.parent.mkdir(parents=True, exist_ok=True)

        snap = self._portfolio_service.get_portfolio_snapshot(portfolio_id)
        holdings_df = pd.DataFrame(snap.holdings)
        txns_df = pd.DataFrame([dict(r) for r in self._txns.list_all(portfolio_id)])

        curve = self._analytics.build_equity_curve(portfolio_id)
        metrics = self._analytics.compute_metrics(curve)
        metrics_df = pd.DataFrame([asdict(metrics)])

        with pd.ExcelWriter(filepath, engine="openpyxl") as writer:
            metrics_df.to_excel(writer, sheet_name="Metrics", index=False)
            holdings_df.to_excel(writer, sheet_name="Holdings", index=False)
            txns_df.to_excel(writer, sheet_name="Transactions", index=False)
            curve.reset_index(names="Date").to_excel(writer, sheet_name="EquityCurve", index=False)

        return filepath
