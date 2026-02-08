import tkinter as tk
import threading
from tkinter import ttk, messagebox, simpledialog, filedialog
from datetime import datetime, timezone
from pathlib import Path

from services.errors import ValidationError, InsufficientCash, InsufficientHoldings


class PortfolioView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self._active_refresh_id: int | None = None
        self._refresh_counter = 0

        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=12)

        self.title_lbl = ttk.Label(header, text="Portfolio", font=("Segoe UI", 16, "bold"))
        self.title_lbl.pack(side="left")

        ttk.Button(header, text="Analytics", command=self.app.open_analytics).pack(side="right", padx=(8, 0))
        ttk.Button(header, text="Back to Portfolios", command=self.app.go_portfolio_list).pack(side="right", padx=(8, 0))
        ttk.Button(header, text="Logout", command=self.app.logout).pack(side="right")

        stats = ttk.Frame(self)
        stats.pack(fill="x", padx=16, pady=(0, 10))

        self.cash_var = tk.StringVar(value="Cash: -")
        self.holdings_var = tk.StringVar(value="Holdings Value: -")
        self.total_var = tk.StringVar(value="Total Value: -")

        ttk.Label(stats, textvariable=self.cash_var).grid(row=0, column=0, sticky="w", padx=(0, 18))
        ttk.Label(stats, textvariable=self.holdings_var).grid(row=0, column=1, sticky="w", padx=(0, 18))
        ttk.Label(stats, textvariable=self.total_var).grid(row=0, column=2, sticky="w")

        self.tree = ttk.Treeview(
            self,
            columns=("ticker", "qty", "avg", "last", "value", "pnl"),
            show="headings",
            height=16,
        )
        for col, txt in [
            ("ticker", "Ticker"),
            ("qty", "Quantity"),
            ("avg", "Avg Buy"),
            ("last", "Last Price"),
            ("value", "Value"),
            ("pnl", "PnL"),
        ]:
            self.tree.heading(col, text=txt)

        self.tree.column("ticker", width=90, anchor="center")
        self.tree.column("qty", width=100, anchor="e")
        self.tree.column("avg", width=120, anchor="e")
        self.tree.column("last", width=120, anchor="e")
        self.tree.column("value", width=120, anchor="e")
        self.tree.column("pnl", width=120, anchor="e")
        self.tree.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=16, pady=(0, 10))

        ttk.Button(actions, text="Buy", command=self._buy).pack(side="left")
        ttk.Button(actions, text="Sell", command=self._sell).pack(side="left", padx=6)
        ttk.Button(actions, text="Deposit", command=self._deposit).pack(side="left", padx=(18, 0))
        ttk.Button(actions, text="Withdraw", command=self._withdraw).pack(side="left", padx=6)

        ttk.Button(actions, text="Undo", command=self._undo).pack(side="right")
        ttk.Button(actions, text="Redo", command=self._redo).pack(side="right", padx=6)
        ttk.Button(actions, text="Transaction History", command=self._show_transaction_history).pack(side="right", padx=6)
        self.refresh_btn = ttk.Button(actions, text="Refresh Prices", command=self.refresh)
        self.refresh_btn.pack(side="right", padx=(0, 18))

        export_bar = ttk.Frame(self)
        export_bar.pack(fill="x", padx=16, pady=(0, 16))

        ttk.Button(export_bar, text="Export CSV", command=self._export_csv).pack(side="left")
        ttk.Button(export_bar, text="Export Excel", command=self._export_excel).pack(side="left", padx=8)


        self.status_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.status_var, foreground="#555").pack(anchor="w", padx=18, pady=(0, 6))

    def on_show(self):
        pid = self.app.current_portfolio_id
        self.title_lbl.configure(text=f"Portfolio — ID {pid}")
        self.refresh()

    def refresh(self):
        pid = self.app.current_portfolio_id
        if pid is None:
            return

        self.status_var.set("Refreshing...")
        self.update_idletasks()
        self.refresh_btn.state(["disabled"])

        self._refresh_counter += 1
        run_id = self._refresh_counter
        self._active_refresh_id = run_id

        def worker() -> None:
            try:
                snap = self.app.portfolios.get_portfolio_snapshot(pid)
                holdings_rows: list[dict] = []
                holdings_value = 0.0
                tickers = [str(h["ticker"]) for h in snap.holdings]
                latest_prices = self.app.market.get_latest_prices(tickers)

                for h in snap.holdings:
                    ticker = str(h["ticker"])
                    qty = float(h["quantity"])
                    avg = float(h["avg_purchase_price"])
                    last = float(latest_prices.get(ticker.strip().upper(), float("nan")))

                    value = qty * last if last == last else float("nan")
                    pnl = (last - avg) * qty if last == last else float("nan")
                    if value == value:
                        holdings_value += value

                    holdings_rows.append(
                        {
                            "ticker": ticker,
                            "qty": qty,
                            "avg": avg,
                            "last": last,
                            "value": value,
                            "pnl": pnl,
                        }
                    )

                cash = float(snap.cash)
                total = cash + holdings_value
            except Exception as exc:
                self.after(0, self._on_refresh_failed, run_id, pid, exc)
                return

            self.after(0, self._on_refresh_success, run_id, pid, holdings_rows, cash, holdings_value, total)

        threading.Thread(target=worker, daemon=True).start()

    def _on_refresh_success(
        self,
        run_id: int,
        portfolio_id: int,
        holdings_rows: list[dict],
        cash: float,
        holdings_value: float,
        total: float,
    ) -> None:
        if run_id != self._active_refresh_id:
            return
        self._active_refresh_id = None
        self.refresh_btn.state(["!disabled"])

        if self.app.current_portfolio_id != portfolio_id:
            self.status_var.set("")
            return

        for row in self.tree.get_children():
            self.tree.delete(row)

        for h in holdings_rows:
            last = float(h["last"])
            value = float(h["value"])
            pnl = float(h["pnl"])
            self.tree.insert(
                "",
                "end",
                values=(
                    h["ticker"],
                    f"{float(h['qty']):.4f}",
                    f"{float(h['avg']):.4f}",
                    "-" if last != last else f"{last:.4f}",
                    "-" if value != value else f"{value:.2f}",
                    "-" if pnl != pnl else f"{pnl:.2f}",
                ),
            )

        self.cash_var.set(f"Cash: ${cash:.2f}")
        self.holdings_var.set(f"Holdings Value: ${holdings_value:.2f}")
        self.total_var.set(f"Total Value: ${total:.2f}")
        self.status_var.set("Ready")

    def _on_refresh_failed(self, run_id: int, portfolio_id: int, exc: Exception) -> None:
        if run_id != self._active_refresh_id:
            return
        self._active_refresh_id = None
        self.refresh_btn.state(["!disabled"])

        if self.app.current_portfolio_id != portfolio_id:
            self.status_var.set("")
            return

        self.status_var.set("")
        messagebox.showerror("Refresh failed", str(exc))

    def _buy(self):
        pid = self.app.current_portfolio_id
        session = self.app.current_portfolio_session
        if pid is None or session is None:
            return

        ticker = simpledialog.askstring("Buy", "Ticker (e.g. AAPL):", parent=self)
        if not ticker:
            return
        qty = simpledialog.askfloat("Buy", "Quantity:", minvalue=0.0001, parent=self)
        if qty is None:
            return

        try:
            self.app.portfolios.buy(pid, ticker, qty, session=session)
            self.refresh()
        except (ValueError, ValidationError, InsufficientCash) as e:
            messagebox.showerror("Buy failed", str(e))

    def _sell(self):
        pid = self.app.current_portfolio_id
        session = self.app.current_portfolio_session
        if pid is None or session is None:
            return

        ticker = simpledialog.askstring("Sell", "Ticker (e.g. AAPL):", parent=self)
        if not ticker:
            return
        qty = simpledialog.askfloat("Sell", "Quantity:", minvalue=0.0001, parent=self)
        if qty is None:
            return

        try:
            self.app.portfolios.sell(pid, ticker, qty, session=session)
            self.refresh()
        except (ValueError, ValidationError, InsufficientHoldings) as e:
            messagebox.showerror("Sell failed", str(e))

    def _deposit(self):
        pid = self.app.current_portfolio_id
        session = self.app.current_portfolio_session
        if pid is None or session is None:
            return

        amt = simpledialog.askfloat("Deposit", "Amount:", minvalue=0.01, parent=self)
        if amt is None:
            return

        try:
            self.app.portfolios.deposit(pid, amt, session=session)
            self.refresh()
        except ValidationError as e:
            messagebox.showerror("Deposit failed", str(e))

    def _withdraw(self):
        pid = self.app.current_portfolio_id
        session = self.app.current_portfolio_session
        if pid is None or session is None:
            return

        amt = simpledialog.askfloat("Withdraw", "Amount:", minvalue=0.01, parent=self)
        if amt is None:
            return

        try:
            self.app.portfolios.withdraw(pid, amt, session=session)
            self.refresh()
        except Exception as e:
            messagebox.showerror("Withdraw failed", str(e))

    def _undo(self):
        session = self.app.current_portfolio_session
        if session is None:
            return
        try:
            self.app.portfolios.undo(session)
            self.refresh()
        except ValidationError as e:
            messagebox.showinfo("Undo", str(e))

    def _redo(self):
        session = self.app.current_portfolio_session
        if session is None:
            return
        try:
            self.app.portfolios.redo(session)
            self.refresh()
        except ValidationError as e:
            messagebox.showinfo("Redo", str(e))

    def _show_transaction_history(self):
        pid = self.app.current_portfolio_id
        if pid is None:
            return

        try:
            history = self.app.portfolios.list_transaction_history(pid)
        except Exception as e:
            messagebox.showerror("Transaction History", str(e))
            return

        if not history:
            messagebox.showinfo("Transaction History", "No transactions for this portfolio yet.")
            return

        window = tk.Toplevel(self)
        window.title(f"Transaction History — Portfolio {pid}")
        window.geometry("980x470")
        window.transient(self.winfo_toplevel())

        table_frame = ttk.Frame(window)
        table_frame.pack(fill="both", expand=True, padx=12, pady=12)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        cols = ("tx_id", "date", "type", "ticker", "qty", "price", "value", "status", "reverted_by")
        tree = ttk.Treeview(table_frame, columns=cols, show="headings", height=15)
        tree.heading("tx_id", text="Tx ID")
        tree.heading("date", text="Date")
        tree.heading("type", text="Type")
        tree.heading("ticker", text="Ticker")
        tree.heading("qty", text="Quantity")
        tree.heading("price", text="Price")
        tree.heading("value", text="Value")
        tree.heading("status", text="Status")
        tree.heading("reverted_by", text="Reverted By")

        tree.column("tx_id", width=70, anchor="center")
        tree.column("date", width=190, anchor="center")
        tree.column("type", width=120, anchor="center")
        tree.column("ticker", width=90, anchor="center")
        tree.column("qty", width=100, anchor="e")
        tree.column("price", width=100, anchor="e")
        tree.column("value", width=110, anchor="e")
        tree.column("status", width=90, anchor="center")
        tree.column("reverted_by", width=90, anchor="center")

        y_scroll = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        x_scroll = ttk.Scrollbar(table_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        for tx in history:
            value = tx["quantity"] if tx["ticker"] == "CASH" else tx["price"] * tx["quantity"]
            status = "Reverted" if tx["reverted_by"] is not None else "Active"
            tree.insert(
                "",
                "end",
                values=(
                    tx["transaction_id"],
                    tx["date"],
                    tx["type"],
                    tx["ticker"],
                    f"{tx['quantity']:.4f}",
                    f"{tx['price']:.4f}",
                    f"{value:.2f}",
                    status,
                    "-" if tx["reverted_by"] is None else tx["reverted_by"],
                ),
            )

        controls = ttk.Frame(window)
        controls.pack(fill="x", padx=12, pady=(0, 12))
        ttk.Button(controls, text="Close", command=window.destroy).pack(side="right")

    def _export_csv(self):
        pid = self.app.current_portfolio_id
        if pid is None:
            return

        folder = filedialog.askdirectory(
            title="Choose folder to export CSV files",
            initialdir=str(self.app.default_desktop_folder()),
        )
        if not folder:
            return

        self.status_var.set("Exporting CSV...")
        self.update_idletasks()

        try:
            paths = self.app.exporter.export_csv(pid, Path(folder))
        except Exception as e:
            messagebox.showerror("Export failed", str(e))
            self.status_var.set("")
            return

        messagebox.showinfo("Export complete", "Created:\n" + "\n".join(str(p) for p in paths))
        self.status_var.set("Ready")

    def _export_excel(self):
        pid = self.app.current_portfolio_id
        if pid is None:
            return

        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        default_name = f"portfolio_{pid}_export_{ts}.xlsx"

        filepath = filedialog.asksaveasfilename(
            title="Save Excel export",
            initialdir=str(self.app.default_desktop_folder()),
            initialfile=default_name,
            defaultextension=".xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
        )
        if not filepath:
            return

        self.status_var.set("Exporting Excel...")
        self.update_idletasks()

        try:
            out = self.app.exporter.export_excel(pid, Path(filepath))
        except Exception as e:
            messagebox.showerror("Export failed", str(e))
            self.status_var.set("")
            return

        messagebox.showinfo("Export complete", f"Saved:\n{out}")
        self.status_var.set("Ready")
