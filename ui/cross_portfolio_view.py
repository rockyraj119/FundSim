import threading
import tkinter as tk
from tkinter import ttk, messagebox

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from services.errors import AnalyticsError


class CrossPortfolioView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self._active_run_id: int | None = None
        self._run_counter = 0

        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=12)

        self.title_lbl = ttk.Label(header, text="Cross-Portfolio Analytics", font=("Segoe UI", 16, "bold"))
        self.title_lbl.pack(side="left")

        ttk.Button(header, text="Back to Portfolios", command=self._back_to_portfolios).pack(side="right")

        self.selection_var = tk.StringVar(value="Portfolios: -")
        ttk.Label(self, textvariable=self.selection_var).pack(anchor="w", padx=18, pady=(0, 8))

        controls = ttk.Frame(self)
        controls.pack(fill="x", padx=16, pady=(0, 8))

        ttk.Label(controls, text="Range: Max overlapping history (up to today)").grid(row=0, column=0, sticky="w")
        self.run_btn = ttk.Button(controls, text="Run Analysis", command=self._run_analysis)
        self.run_btn.grid(row=0, column=1, sticky="w", padx=(16, 0))

        self.summary_vars = {
            "Period": tk.StringVar(value="-"),
            "Portfolios": tk.StringVar(value="-"),
            "Observations": tk.StringVar(value="-"),
            "Top PCA Factor": tk.StringVar(value="-"),
        }

        summary = ttk.Frame(self)
        summary.pack(fill="x", padx=16, pady=(0, 8))

        c = 0
        for name, var in self.summary_vars.items():
            cell = ttk.Frame(summary)
            cell.grid(row=0, column=c, sticky="w", padx=10)
            ttk.Label(cell, text=name + ":", font=("Segoe UI", 9, "bold")).pack(side="left")
            ttk.Label(cell, textvariable=var).pack(side="left", padx=(6, 0))
            c += 1

        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, foreground="#555").pack(anchor="w", padx=18, pady=(0, 6))

        self.fig = Figure(figsize=(9, 4.0), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=16, pady=(0, 8))

        table_frame = ttk.Frame(self)
        table_frame.pack(fill="both", expand=False, padx=16, pady=(0, 16))

        self.loadings_tree = ttk.Treeview(table_frame, show="headings", height=7)
        self.loadings_tree.pack(side="left", fill="both", expand=True)

        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.loadings_tree.yview)
        scroll.pack(side="right", fill="y")
        self.loadings_tree.configure(yscrollcommand=scroll.set)

    def on_show(self):
        ids = getattr(self.app, "cross_portfolio_ids", [])
        if len(ids) < 2:
            messagebox.showerror("Cross-Portfolio Analytics", "Select at least 2 portfolios from the list first.")
            self.app.go_portfolio_list()
            return

        self.title_lbl.configure(text=f"Cross-Portfolio Analytics ({len(ids)} portfolios)")
        self.selection_var.set("Portfolios: " + ", ".join(str(pid) for pid in ids))
        self.status_var.set("Press Run Analysis to use max overlapping history.")

    def _back_to_portfolios(self):
        self._reset_frame_state()
        self.app.go_portfolio_list()

    def _run_analysis(self):
        ids = getattr(self.app, "cross_portfolio_ids", [])
        if len(ids) < 2:
            messagebox.showerror("Cross-Portfolio Analytics", "Select at least 2 portfolios.")
            return

        self.run_btn.state(["disabled"])
        self.status_var.set("Running cross-portfolio analytics...")
        self.update_idletasks()
        self._run_counter += 1
        run_id = self._run_counter
        self._active_run_id = run_id

        def worker():
            try:
                result = self.app.analytics.compute_cross_portfolio_analytics(ids, start=None, end=None)
            except AnalyticsError as exc:
                self.after(0, self._on_failure, run_id, exc)
                return
            except Exception as exc:
                self.after(0, self._on_failure, run_id, exc)
                return
            self.after(0, self._on_success, run_id, result)

        threading.Thread(target=worker, daemon=True).start()

    def _on_success(self, run_id: int, result):
        if run_id != self._active_run_id:
            return
        self._active_run_id = None
        self._render_results(result)
        self.status_var.set("Ready")
        self.run_btn.state(["!disabled"])

    def _on_failure(self, run_id: int, exc: Exception):
        if run_id != self._active_run_id:
            return
        self._active_run_id = None
        self._clear_rendered_results()
        self.status_var.set("")
        self.run_btn.state(["!disabled"])
        messagebox.showerror("Cross-Portfolio Analytics", str(exc))

    def _render_results(self, result):
        explained = result.explained_variance_ratio.astype(float) * 100.0
        if explained.dropna().empty:
            top_factor = "-"
        else:
            top_name = str(explained.idxmax())
            top_pct = float(explained.max())
            top_factor = f"{top_name} ({top_pct:.2f}%)"

        self.summary_vars["Period"].set(f"{result.start_date} → {result.end_date}")
        self.summary_vars["Portfolios"].set(str(len(result.portfolio_ids)))
        self.summary_vars["Observations"].set(str(result.observations))
        self.summary_vars["Top PCA Factor"].set(top_factor)

        self._plot_panels(result)
        self._populate_loadings_table(result)

    def _plot_panels(self, result):
        labels = list(result.correlation.columns)
        corr = result.correlation.to_numpy(dtype=float)
        explained = result.explained_variance_ratio.astype(float) * 100.0

        self.fig.clear()
        ax_corr = self.fig.add_subplot(121)
        ax_pca = self.fig.add_subplot(122)

        im = ax_corr.imshow(corr, cmap="coolwarm", vmin=-1.0, vmax=1.0, aspect="auto")
        ax_corr.set_title("Portfolio Correlation Matrix")
        ax_corr.set_xticks(range(len(labels)))
        ax_corr.set_yticks(range(len(labels)))
        ax_corr.set_xticklabels(labels, rotation=45, ha="right")
        ax_corr.set_yticklabels(labels)
        self.fig.colorbar(im, ax=ax_corr, fraction=0.046, pad=0.04)

        for i in range(len(labels)):
            for j in range(len(labels)):
                value = corr[i, j]
                text = "-" if np.isnan(value) else f"{value:.2f}"
                ax_corr.text(j, i, text, ha="center", va="center", fontsize=8)

        ax_pca.bar(explained.index.to_list(), explained.to_list())
        ax_pca.set_title("PCA Explained Variance")
        ax_pca.set_ylabel("%")
        ax_pca.set_ylim(bottom=0.0)
        ax_pca.grid(axis="y", linestyle="--", linewidth=0.5, alpha=0.6)

        self.fig.tight_layout()
        self.canvas.draw()

    def _populate_loadings_table(self, result):
        columns = ["Portfolio"] + list(result.pca_loadings.columns)
        self.loadings_tree.configure(columns=columns)

        for col in columns:
            anchor = "w" if col == "Portfolio" else "e"
            width = 230 if col == "Portfolio" else 100
            self.loadings_tree.heading(col, text=col)
            self.loadings_tree.column(col, width=width, anchor=anchor)

        for row_id in self.loadings_tree.get_children():
            self.loadings_tree.delete(row_id)

        for portfolio_label, row in result.pca_loadings.iterrows():
            values = [portfolio_label]
            for pc in result.pca_loadings.columns:
                val = float(row[pc])
                values.append("-" if np.isnan(val) else f"{val:.4f}")
            self.loadings_tree.insert("", "end", values=values)

    def _clear_rendered_results(self):
        for var in self.summary_vars.values():
            var.set("-")

        self.fig.clear()
        self.canvas.draw()

        for row_id in self.loadings_tree.get_children():
            self.loadings_tree.delete(row_id)

    def _reset_frame_state(self):
        self._active_run_id = None
        self.selection_var.set("Portfolios: -")
        self.status_var.set("")
        self.run_btn.state(["!disabled"])
        self._clear_rendered_results()
        self.app.cross_portfolio_ids = []
