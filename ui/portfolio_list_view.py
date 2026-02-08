from tkinter import ttk, messagebox


class PortfolioListView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=12)

        self.title_lbl = ttk.Label(header, text="Your Portfolios", font=("Segoe UI", 16, "bold"))
        self.title_lbl.pack(side="left")

        ttk.Button(header, text="Create Portfolio", command=self._create).pack(side="right", padx=(8, 0))
        ttk.Button(header, text="Logout", command=self.app.logout).pack(side="right")

        self.tree = ttk.Treeview(
            self,
            columns=("id", "name", "created", "cash"),
            show="headings",
            height=18,
            selectmode="extended",
        )
        self.tree.heading("id", text="ID")
        self.tree.heading("name", text="Name")
        self.tree.heading("created", text="Created")
        self.tree.heading("cash", text="Cash")

        self.tree.column("id", width=60, anchor="center")
        self.tree.column("name", width=360, anchor="w")
        self.tree.column("created", width=120, anchor="center")
        self.tree.column("cash", width=140, anchor="e")

        self.tree.pack(fill="both", expand=True, padx=16, pady=(0, 10))
        self.tree.bind("<Double-1>", self._open_selected)

        footer = ttk.Frame(self)
        footer.pack(fill="x", padx=16, pady=(0, 16))
        ttk.Button(footer, text="Compare Selected", command=self._compare_selected).pack(side="right", padx=(0, 8))
        ttk.Button(footer, text="Open Selected", command=self._open_selected).pack(side="right")

    def on_show(self):
        if self.app.username:
            self.title_lbl.configure(text=f"Your Portfolios — {self.app.username}")
        self.refresh()

    def refresh(self):
        for row in self.tree.get_children():
            self.tree.delete(row)

        if self.app.user_id is None:
            return

        try:
            portfolios = self.app.portfolios.list_portfolios(self.app.user_id)
        except Exception as e:
            messagebox.showerror("Error", f"Could not load portfolios: {e}")
            return

        for p in portfolios:
            self.tree.insert(
                "",
                "end",
                values=(p["portfolio_id"], p["name"], p["creation_date"], f'${p["cash"]:.2f}'),
            )

    def _create(self):
        self.app.create_portfolio_dialog()
        self.refresh()

    def _open_selected(self, event=None):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Select a portfolio", "Double-click a portfolio row, or select it and press Open.")
            return
        values = self.tree.item(sel[0], "values")
        portfolio_id = int(values[0])
        self.app.open_portfolio(portfolio_id)

    def _compare_selected(self):
        sel = self.tree.selection()
        if len(sel) < 2:
            messagebox.showinfo("Select portfolios", "Select at least 2 portfolios to compare.")
            return

        ids = [int(self.tree.item(item_id, "values")[0]) for item_id in sel]
        self.app.open_cross_analytics(ids)
