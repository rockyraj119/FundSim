import tkinter as tk
import threading
from tkinter import ttk, messagebox, simpledialog
from datetime import date
from services.backtest_service import BacktestService
from data.repositories import HoldingsRepo
from services.errors import AnalyticsError, BacktestError, BacktestInputError

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure


class AnalyticsView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self._active_analytics_run_id: int | None = None
        self._analytics_run_counter = 0
        self._active_backtest_run_id: int | None = None
        self._backtest_run_counter = 0

        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=12)

        self.title_lbl = ttk.Label(header, text="Analytics", font=("Segoe UI", 16, "bold"))
        self.title_lbl.pack(side="left")

        ttk.Button(header, text="Back", command=self.app.show_portfolio).pack(side="right")

        self.metric_vars = {
            "Period": tk.StringVar(value="-"),
            "Start Equity": tk.StringVar(value="-"),
            "End Equity": tk.StringVar(value="-"),
            "Total Return": tk.StringVar(value="-"),
            "CAGR": tk.StringVar(value="-"),
            "Rolling Volatility": tk.StringVar(value="-"),
            "Sharpe": tk.StringVar(value="-"),
            "Max Drawdown": tk.StringVar(value="-"),
        }

        grid = ttk.Frame(self)
        grid.pack(fill="x", padx=16, pady=(0, 10))

        r = c = 0
        for name, var in self.metric_vars.items():
            cell = ttk.Frame(grid)
            cell.grid(row=r, column=c, sticky="w", padx=10, pady=4)
            ttk.Label(cell, text=name + ":", font=("Segoe UI", 9, "bold")).pack(side="left")
            ttk.Label(cell, textvariable=var).pack(side="left", padx=(6, 0))
            c += 1
            if c == 3:
                c = 0
                r += 1

        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, foreground="#555").pack(anchor="w", padx=18, pady=(0, 6))

        self.controls = ttk.Frame(self)
        self.controls.pack(fill="x", padx=16, pady=(0, 8))

        self.backtest_btn = ttk.Button(
            self.controls,
            text="Run Equal-Weight Backtest",
            command=self.run_backtest
        )
        self.backtest_btn.grid(row=0, column=0, padx=10)

        fig = Figure(figsize=(9, 4.5), dpi=100)
        self.ax = fig.add_subplot(111)

        self.canvas = FigureCanvasTkAgg(fig, master=self)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.backtester = BacktestService(self.app.market)
        self.holdings_repo = HoldingsRepo()
        self.portfolio_id: int | None = None

    def run_backtest(self):
        try:
            start_str = simpledialog.askstring(
                "Backtest Start Date",
                "Enter backtest start date (YYYY-MM-DD):",
                parent=self,
            )
            if start_str is None:
                return
            end_str = simpledialog.askstring(
                "Backtest End Date",
                "Enter backtest end date (YYYY-MM-DD):",
                parent=self,
            )
            if end_str is None:
                return

            start = date.fromisoformat(start_str)
            end = date.fromisoformat(end_str)

            if end <= start:
                raise BacktestInputError("End date must be after start date.")

            if self.portfolio_id is None:
                raise BacktestInputError("No portfolio selected.")

            # Use tickers from current portfolio
            holdings = self.holdings_repo.list_holdings(self.portfolio_id, include_zero=False)
            tickers = [h["Ticker"] for h in holdings if float(h["Quantity"]) > 0]

            if not tickers:
                raise BacktestInputError("Portfolio must contain at least one asset.")

            # Initial cash only (simulation starts fresh)
            initial_cash = 10_000.0  # or configurable

        except (BacktestError, ValueError) as e:
            messagebox.showerror("Backtest Error", str(e))
            return

        self._run_backtest_async(
            tickers=tickers,
            initial_cash=initial_cash,
            start=start,
            end=end,
            portfolio_id=int(self.portfolio_id),
        )

    def _run_backtest_async(
        self,
        tickers: list[str],
        initial_cash: float,
        start: date,
        end: date,
        portfolio_id: int,
    ) -> None:
        self.status_var.set("Running backtest...")
        self.update_idletasks()
        self.backtest_btn.state(["disabled"])

        self._backtest_run_counter += 1
        run_id = self._backtest_run_counter
        self._active_backtest_run_id = run_id

        def worker() -> None:
            try:
                equity_curve = self.backtester.run_equal_weight_backtest(
                    tickers=tickers,
                    initial_cash=initial_cash,
                    start=start,
                    end=end,
                )
                metrics = self.app.analytics.compute_metrics(equity_curve)
                dropped = list(equity_curve.attrs.get("dropped_tickers", []))
            except (BacktestError, AnalyticsError) as exc:
                self.after(0, self._on_backtest_failure, run_id, portfolio_id, exc)
                return
            except Exception as exc:
                self.after(0, self._on_backtest_failure, run_id, portfolio_id, exc)
                return

            self.after(0, self._on_backtest_success, run_id, portfolio_id, equity_curve, metrics, dropped)

        threading.Thread(target=worker, daemon=True).start()

    def _on_backtest_success(
        self,
        run_id: int,
        portfolio_id: int,
        equity_curve,
        metrics,
        dropped: list[str],
    ) -> None:
        if run_id != self._active_backtest_run_id:
            return
        self._active_backtest_run_id = None
        self.backtest_btn.state(["!disabled"])

        if self.app.current_portfolio_id != portfolio_id:
            self.status_var.set("")
            return

        if dropped:
            dropped_str = ", ".join(sorted(dropped))
            messagebox.showwarning(
                "Backtest Warning",
                f"Dropped tickers with no data in the selected period: {dropped_str}",
            )

        self.app.backtest_curve = equity_curve
        self.app.backtest_metrics = metrics
        self.status_var.set("Ready")
        self.app.show("BacktestView")

    def _on_backtest_failure(self, run_id: int, portfolio_id: int, exc: Exception) -> None:
        if run_id != self._active_backtest_run_id:
            return
        self._active_backtest_run_id = None
        self.backtest_btn.state(["!disabled"])

        if self.app.current_portfolio_id != portfolio_id:
            self.status_var.set("")
            return

        self.status_var.set("")
        messagebox.showerror("Backtest Error", str(exc))

    def _update_metrics_display(self, metrics):
        self.metric_vars["Period"].set(f"{metrics.start_date} → {metrics.end_date}")
        self.metric_vars["Start Equity"].set(f"${metrics.start_equity:,.2f}")
        self.metric_vars["End Equity"].set(f"${metrics.end_equity:,.2f}")
        self.metric_vars["Total Return"].set(f"{metrics.total_return*100:.2f}%")
        self.metric_vars["CAGR"].set("-" if metrics.cagr != metrics.cagr else f"{metrics.cagr*100:.2f}%")
        self.metric_vars["Rolling Volatility"].set(
            "-" if metrics.rolling_volatility != metrics.rolling_volatility
            else f"{metrics.rolling_volatility*100:.2f}% ({metrics.rolling_window_days}d)"
        )
        self.metric_vars["Sharpe"].set("-" if metrics.sharpe != metrics.sharpe else f"{metrics.sharpe:.2f}")
        self.metric_vars["Max Drawdown"].set("-" if metrics.max_drawdown != metrics.max_drawdown else f"{metrics.max_drawdown*100:.2f}%")


    def on_show(self):
        pid = self.app.current_portfolio_id
        if pid is None:
            return
        self.portfolio_id = int(pid)

        self.title_lbl.configure(text=f"Analytics — Portfolio {pid}")
        self._load_analytics_async(int(pid))

    def _load_analytics_async(self, portfolio_id: int) -> None:
        self.status_var.set("Calculating analytics...")
        self.update_idletasks()
        self.backtest_btn.state(["disabled"])

        self._analytics_run_counter += 1
        run_id = self._analytics_run_counter
        self._active_analytics_run_id = run_id

        def worker() -> None:
            try:
                curve = self.app.analytics.build_equity_curve(portfolio_id)
                metrics = self.app.analytics.compute_metrics(curve)
            except AnalyticsError as exc:
                self.after(0, self._on_analytics_failure, run_id, portfolio_id, exc)
                return
            except Exception as exc:
                self.after(0, self._on_analytics_failure, run_id, portfolio_id, exc)
                return
            self.after(0, self._on_analytics_success, run_id, portfolio_id, curve, metrics)

        threading.Thread(target=worker, daemon=True).start()

    def _on_analytics_success(self, run_id: int, portfolio_id: int, curve, metrics) -> None:
        if run_id != self._active_analytics_run_id:
            return
        self._active_analytics_run_id = None
        self.backtest_btn.state(["!disabled"])

        if self.app.current_portfolio_id != portfolio_id:
            self.status_var.set("")
            return

        self._update_metrics_display(metrics)

        self.ax.clear()
        self.ax.set_title("Equity Curve")
        self.ax.set_xlabel("Date")
        self.ax.set_ylabel("Equity")
        self.ax.plot(curve.index, curve["equity"].astype(float).to_numpy())
        self.ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.6)
        self.canvas.draw()
        self.status_var.set("Ready")

    def _on_analytics_failure(self, run_id: int, portfolio_id: int, exc: Exception) -> None:
        if run_id != self._active_analytics_run_id:
            return
        self._active_analytics_run_id = None
        self.backtest_btn.state(["!disabled"])

        if self.app.current_portfolio_id != portfolio_id:
            self.status_var.set("")
            return

        self.status_var.set("")
        messagebox.showerror("Analytics failed", str(exc))
