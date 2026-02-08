import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from datetime import date
from pathlib import Path

from data.db import init_db
from services.auth_service import AuthService
from services.market_data_service import MarketDataService
from services.portfolio_service import PortfolioService, PortfolioSession
from services.errors import AuthError, ValidationError

from ui.login_view import LoginView
from ui.portfolio_list_view import PortfolioListView
from ui.portfolio_view import PortfolioView

from services.analytics_service import AnalyticsService
from services.export_service import ExportService
from ui.analytics_view import AnalyticsView
from ui.backtest_view import BacktestView
from ui.cross_portfolio_view import CrossPortfolioView

class PortfolioApp(tk.Tk):
    """Single-window Tkinter app using frame swapping (multi-screen)."""

    def __init__(self):
        super().__init__()
        self.title("Portfolio Simulator")
        self.geometry("980x620")
        self.minsize(900, 560)

        init_db()

        self.auth = AuthService()
        self.market = MarketDataService(cache_ttl_seconds=60)
        self.portfolios = PortfolioService(self.market)
        self.analytics = AnalyticsService()
        self.exporter = ExportService(self.analytics, self.portfolios)
        self.backtest_curve = None
        self.backtest_metrics = None
        self.cross_portfolio_ids: list[int] = []

        # Session state (who is logged in, which portfolio is open)
        self.user_id: int | None = None
        self.username: str | None = None
        self.current_portfolio_id: int | None = None
        self.current_portfolio_session: PortfolioSession | None = None

        container = ttk.Frame(self)
        container.pack(fill="both", expand=True)
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)

        self.frames: dict[str, ttk.Frame] = {}
        for FrameCls in (LoginView, PortfolioListView, PortfolioView, AnalyticsView, BacktestView, CrossPortfolioView):
            frame = FrameCls(parent=container, app=self)
            self.frames[FrameCls.__name__] = frame
            frame.grid(row=0, column=0, sticky="nsew")

        self.show("LoginView")

    # ---------- Navigation ----------
    def show(self, frame_name: str) -> None:
        frame = self.frames[frame_name]
        frame.tkraise()
        if hasattr(frame, "on_show"):
            frame.on_show()
    
    def show_portfolio(self) -> None:
        self.show("PortfolioView")

    def open_analytics(self) -> None:
        if self.current_portfolio_id is None:
            messagebox.showerror("Error", "No portfolio open.")
            return
        self.show("AnalyticsView")

    def show_analytics(self) -> None:
        self.show("AnalyticsView")

    def logout(self) -> None:
        self.user_id = None
        self.username = None
        self.current_portfolio_id = None
        self.current_portfolio_session = None
        self.cross_portfolio_ids = []
        self.show("LoginView")

    def go_portfolio_list(self) -> None:
        self.current_portfolio_id = None
        self.current_portfolio_session = None
        self.cross_portfolio_ids = []
        self.show("PortfolioListView")

    def open_portfolio(self, portfolio_id: int) -> None:
        self.current_portfolio_id = int(portfolio_id)
        self.current_portfolio_session = self.portfolios.open_session(self.current_portfolio_id)
        self.show("PortfolioView")

    def open_cross_analytics(self, portfolio_ids: list[int]) -> None:
        unique_ids = list(dict.fromkeys(int(pid) for pid in portfolio_ids))
        if len(unique_ids) < 2:
            messagebox.showerror("Error", "Select at least 2 portfolios to compare.")
            return
        self.cross_portfolio_ids = unique_ids
        self.show("CrossPortfolioView")

    # ---------- Auth actions ----------
    def do_login(self, username: str, password: str) -> None:
        try:
            self.user_id = self.auth.login(username, password)
            self.username = username
            self.go_portfolio_list()
        except AuthError as e:
            messagebox.showerror("Login failed", str(e))

    def do_register(self, username: str, password: str) -> None:
        try:
            self.user_id = self.auth.register(username, password)
            self.username = username
            self.go_portfolio_list()
        except AuthError as e:
            messagebox.showerror("Register failed", str(e))

    # ---------- Portfolio actions ----------
    def create_portfolio_dialog(self) -> None:
        if self.user_id is None:
            messagebox.showerror("Error", "Not logged in.")
            return

        name = simpledialog.askstring("Create Portfolio", "Portfolio name:", parent=self)
        if not name:
            return

        cash = simpledialog.askfloat("Create Portfolio", "Initial cash amount:", minvalue=0.0, parent=self)
        if cash is None:
            return

        try:
            pid = self.portfolios.create_portfolio(self.user_id, name, cash, creation_date=date.today())
        except ValidationError as e:
            messagebox.showerror("Create failed", str(e))
            return

        self.open_portfolio(pid)

    @staticmethod
    def default_desktop_folder() -> Path:
        home = Path.home()
        desktop = home / "Desktop"
        return desktop if desktop.exists() else home
