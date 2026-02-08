import tkinter as tk
from tkinter import ttk, messagebox

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure


class BacktestView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=12)

        self.title_lbl = ttk.Label(header, text="Backtest Results", font=("Segoe UI", 16, "bold"))
        self.title_lbl.pack(side="left")

        ttk.Button(header, text="Back", command=self.app.show_analytics).pack(side="right")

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

        fig = Figure(figsize=(9, 4.5), dpi=100)
        self.ax = fig.add_subplot(111)

        self.canvas = FigureCanvasTkAgg(fig, master=self)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=16, pady=(0, 16))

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

    def _plot_backtest(self, equity_curve):
        self.ax.clear()
        self.ax.plot(equity_curve.index, equity_curve["equity"], label="Backtest")
        self.ax.set_title("Equal-Weight Backtest")
        self.ax.set_ylabel("Portfolio Value")
        self.ax.legend()
        self.ax.grid(True, linestyle="--", linewidth=0.5, alpha=0.6)
        self.canvas.draw()

    def on_show(self):
        curve = getattr(self.app, "backtest_curve", None)
        metrics = getattr(self.app, "backtest_metrics", None)

        if curve is None or metrics is None:
            messagebox.showerror("Backtest Error", "No backtest results available.")
            self.status_var.set("")
            self.app.show_analytics()
            return

        self._update_metrics_display(metrics)
        self._plot_backtest(curve)
        self.status_var.set("Ready")
