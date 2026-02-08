
from dataclasses import dataclass, field
from datetime import datetime, date, timezone

from data.db import db_session
from data.repositories import PortfoliosRepo, HoldingsRepo, TransactionsRepo
from services.market_data_service import MarketDataService
from services.errors import InsufficientCash, InsufficientHoldings, ValidationError

USER_ACTION_TYPES = {"BUY", "SELL", "DEPOSIT", "WITHDRAW"}
UNDO_ACTION_TYPES = {"UNDO_BUY", "UNDO_SELL", "UNDO_DEPOSIT", "UNDO_WITHDRAW"}
UNDO_TYPE_BY_USER_TYPE = {
    "BUY": "UNDO_BUY",
    "SELL": "UNDO_SELL",
    "DEPOSIT": "UNDO_DEPOSIT",
    "WITHDRAW": "UNDO_WITHDRAW",
}


@dataclass
class PortfolioSession:
    portfolio_id: int
    undo_stack: list[int] = field(default_factory=list)  # TransactionIDs
    redo_stack: list[int] = field(default_factory=list)  # TransactionIDs


@dataclass(frozen=True)
class PortfolioSnapshot:
    portfolio_id: int
    cash: float
    holdings: list[dict]


class PortfolioService:
    def __init__(
        self,
        market: MarketDataService,
        portfolios_repo: PortfoliosRepo | None = None,
        holdings_repo: HoldingsRepo | None = None,
        transactions_repo: TransactionsRepo | None = None,
    ) -> None:
        self._market = market
        self._portfolios = portfolios_repo or PortfoliosRepo()
        self._holdings = holdings_repo or HoldingsRepo()
        self._txns = transactions_repo or TransactionsRepo()

    # ---- Session (stacks) ----
    def open_session(self, portfolio_id: int, history_limit: int = 200) -> PortfolioSession:
        rows = self._txns.list_all(portfolio_id)
        undo_stack, redo_stack = self._rebuild_stacks_from_history(rows)
        if history_limit <= 0:
            undo_stack = []
            redo_stack = []
        else:
            undo_stack = undo_stack[-int(history_limit):]
            redo_stack = redo_stack[-int(history_limit):]
        return PortfolioSession(
            portfolio_id=portfolio_id,
            undo_stack=undo_stack,
            redo_stack=redo_stack,
        )

    def _record_user_action(self, session: PortfolioSession | None, tx_id: int) -> None:
        if session is None:
            return
        session.undo_stack.append(int(tx_id))
        session.redo_stack.clear()

    @staticmethod
    def _remove_first(values: list[int], target: int) -> None:
        try:
            values.remove(int(target))
        except ValueError:
            return

    def _rebuild_stacks_from_history(self, rows) -> tuple[list[int], list[int]]:
        by_id = {int(r["TransactionID"]): r for r in rows}
        original_by_undo_id: dict[int, int] = {}
        consumed_undo_ids_by_user_id: dict[int, list[int]] = {}

        for r in rows:
            tx_id = int(r["TransactionID"])
            ttype = str(r["Type"]).upper()
            reverted_by = None if r["RevertedBy"] is None else int(r["RevertedBy"])

            if ttype in USER_ACTION_TYPES and reverted_by is not None:
                undo_row = by_id.get(reverted_by)
                if undo_row and str(undo_row["Type"]).upper() in UNDO_ACTION_TYPES:
                    original_by_undo_id[reverted_by] = tx_id

            if ttype in UNDO_ACTION_TYPES and reverted_by is not None:
                consumer = by_id.get(reverted_by)
                if consumer and str(consumer["Type"]).upper() in USER_ACTION_TYPES:
                    consumed_undo_ids_by_user_id.setdefault(reverted_by, []).append(tx_id)

        undo_stack: list[int] = []
        redo_stack: list[int] = []
        for r in rows:
            tx_id = int(r["TransactionID"])
            ttype = str(r["Type"]).upper()
            is_reverted = int(r["IsReverted"]) == 1

            if ttype in USER_ACTION_TYPES:
                consumed_undo_ids = consumed_undo_ids_by_user_id.get(tx_id, [])
                if consumed_undo_ids:
                    for undo_id in consumed_undo_ids:
                        original_id = original_by_undo_id.get(int(undo_id))
                        if original_id is not None:
                            self._remove_first(redo_stack, original_id)
                else:
                    redo_stack.clear()

                if not is_reverted:
                    undo_stack.append(tx_id)
                continue

            if ttype in UNDO_ACTION_TYPES and not is_reverted:
                original_id = original_by_undo_id.get(tx_id)
                if original_id is None:
                    continue
                self._remove_first(undo_stack, original_id)
                if original_id not in redo_stack:
                    redo_stack.append(original_id)

        return undo_stack, redo_stack

    def _consume_active_undo_rows(self, conn, portfolio_id: int, consumed_by_id: int) -> None:
        active_undo_ids = self._txns.list_active_undo_ids(portfolio_id, conn=conn)
        if active_undo_ids:
            self._txns.mark_reverted_many(active_undo_ids, consumed_by_id, conn=conn)

    # ---- Core operations ----
    def create_portfolio(self, user_id: int, name: str, initial_cash: float, creation_date: date) -> int:
        if initial_cash < 0:
            raise ValidationError("Initial cash cannot be negative.")
        if not name or len(name.strip()) < 3:
            raise ValidationError("Portfolio name must be at least 3 characters.")
        return self._portfolios.create_portfolio(user_id, name.strip(), creation_date, float(initial_cash))

    def deposit(self, portfolio_id: int, amount: float, session: PortfolioSession | None = None) -> int:
        if amount <= 0:
            raise ValidationError("Deposit amount must be > 0.")
        now = datetime.now(timezone.utc)
        with db_session() as conn:
            tx_id = self._deposit_in_conn(
                conn,
                portfolio_id=portfolio_id,
                amount=float(amount),
                now=now,
                consume_redo_branch=True,
            )
        self._record_user_action(session, tx_id)
        return tx_id

    def withdraw(self, portfolio_id: int, amount: float, session: PortfolioSession | None = None) -> int:
        if amount <= 0:
            raise ValidationError("Withdraw amount must be > 0.")
        now = datetime.now(timezone.utc)
        with db_session() as conn:
            tx_id = self._withdraw_in_conn(
                conn,
                portfolio_id=portfolio_id,
                amount=float(amount),
                now=now,
                consume_redo_branch=True,
            )
        self._record_user_action(session, tx_id)
        return tx_id

    def buy(self, portfolio_id: int, ticker: str, qty: float, session: PortfolioSession | None = None) -> int:
        t = ticker.strip().upper()
        if qty <= 0:
            raise ValidationError("Buy quantity must be > 0.")
        try:
            price = float(self._market.get_latest_price(t))
        except ValueError:
            raise ValidationError("Invalid Ticker entered")
        tx_id = self._buy_at_price(
            portfolio_id,
            t,
            float(qty),
            price,
            action_type="BUY",
            consume_redo_branch=True,
        )
        self._record_user_action(session, tx_id)
        return tx_id

    def sell(self, portfolio_id: int, ticker: str, qty: float, session: PortfolioSession | None = None) -> int:
        t = ticker.strip().upper()
        if qty <= 0:
            raise ValidationError("Sell quantity must be > 0.")
        try:
            price = float(self._market.get_latest_price(t))
        except ValueError:
            raise ValidationError("Invalid Ticker entered")
        tx_id = self._sell_at_price(
            portfolio_id,
            t,
            float(qty),
            price,
            action_type="SELL",
            consume_redo_branch=True,
        )
        self._record_user_action(session, tx_id)
        return tx_id

    # ---- Apply-at-price helpers ----
    def _buy_at_price(
        self,
        portfolio_id: int,
        ticker: str,
        qty: float,
        price: float,
        action_type: str,
        consume_redo_branch: bool = True,
    ) -> int:
        now = datetime.now(timezone.utc)
        with db_session() as conn:
            return self._buy_at_price_in_conn(
                conn,
                portfolio_id=portfolio_id,
                ticker=ticker,
                qty=qty,
                price=price,
                now=now,
                action_type=action_type,
                consume_redo_branch=consume_redo_branch,
            )

    def _buy_at_price_in_conn(
        self,
        conn,
        portfolio_id: int,
        ticker: str,
        qty: float,
        price: float,
        now: datetime,
        action_type: str,
        consume_redo_branch: bool,
    ) -> int:
        cost = price * qty
        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        if cost > cash + 1e-9:
            raise InsufficientCash(f"Not enough cash. Need {cost:.2f}, have {cash:.2f}.")
        self._portfolios.set_cash(portfolio_id, cash - cost, conn=conn)

        row = self._holdings.get_holding(portfolio_id, ticker, conn=conn)
        if row is None or float(row["Quantity"]) <= 1e-12:
            new_qty = qty
            new_avg = price
        else:
            old_qty = float(row["Quantity"])
            old_avg = float(row["AvgPurchasePrice"])
            new_qty = old_qty + qty
            new_avg = ((old_qty * old_avg) + (qty * price)) / new_qty

        self._holdings.upsert_holding(portfolio_id, ticker, new_qty, new_avg, now, conn=conn)
        tx_id = self._txns.insert_transaction(portfolio_id, ticker, action_type, now, price, qty, conn=conn)
        if consume_redo_branch:
            self._consume_active_undo_rows(conn, portfolio_id, tx_id)
        return tx_id

    def _sell_at_price(
        self,
        portfolio_id: int,
        ticker: str,
        qty: float,
        price: float,
        action_type: str,
        consume_redo_branch: bool = True,
    ) -> int:
        now = datetime.now(timezone.utc)
        with db_session() as conn:
            return self._sell_at_price_in_conn(
                conn,
                portfolio_id=portfolio_id,
                ticker=ticker,
                qty=qty,
                price=price,
                now=now,
                action_type=action_type,
                consume_redo_branch=consume_redo_branch,
            )

    def _sell_at_price_in_conn(
        self,
        conn,
        portfolio_id: int,
        ticker: str,
        qty: float,
        price: float,
        now: datetime,
        action_type: str,
        consume_redo_branch: bool,
    ) -> int:
        proceeds = price * qty
        row = self._holdings.get_holding(portfolio_id, ticker, conn=conn)
        if row is None:
            raise InsufficientHoldings(f"No holdings for {ticker}.")
        old_qty = float(row["Quantity"])
        if qty > old_qty + 1e-9:
            raise InsufficientHoldings(f"Cannot sell {qty}; only {old_qty} available.")

        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        self._portfolios.set_cash(portfolio_id, cash + proceeds, conn=conn)

        # KEEP ROW at Quantity=0 for undo correctness
        new_qty = old_qty - qty
        avg = float(row["AvgPurchasePrice"])
        if new_qty <= 1e-9:
            new_qty = 0.0
        self._holdings.upsert_holding(portfolio_id, ticker, new_qty, avg, now, conn=conn)

        tx_id = self._txns.insert_transaction(portfolio_id, ticker, action_type, now, price, qty, conn=conn)
        if consume_redo_branch:
            self._consume_active_undo_rows(conn, portfolio_id, tx_id)
        return tx_id

    def _deposit_in_conn(
        self,
        conn,
        portfolio_id: int,
        amount: float,
        now: datetime,
        consume_redo_branch: bool,
    ) -> int:
        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        self._portfolios.set_cash(portfolio_id, cash + float(amount), conn=conn)
        tx_id = self._txns.insert_transaction(portfolio_id, "CASH", "DEPOSIT", now, 1.0, float(amount), conn=conn)
        if consume_redo_branch:
            self._consume_active_undo_rows(conn, portfolio_id, tx_id)
        return tx_id

    def _withdraw_in_conn(
        self,
        conn,
        portfolio_id: int,
        amount: float,
        now: datetime,
        consume_redo_branch: bool,
    ) -> int:
        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        if amount > cash + 1e-9:
            raise InsufficientCash(f"Cannot withdraw {amount:.2f}; only {cash:.2f} available.")
        self._portfolios.set_cash(portfolio_id, cash - float(amount), conn=conn)
        tx_id = self._txns.insert_transaction(portfolio_id, "CASH", "WITHDRAW", now, 1.0, float(amount), conn=conn)
        if consume_redo_branch:
            self._consume_active_undo_rows(conn, portfolio_id, tx_id)
        return tx_id

    # ---- Undo / Redo ----
    def undo(self, session: PortfolioSession) -> int:
        if not session.undo_stack:
            raise ValidationError("Nothing to undo.")
        original_id = int(session.undo_stack[-1])
        now = datetime.now(timezone.utc)

        with db_session() as conn:
            tx = self._txns.get_by_id(original_id, conn=conn)
            tx_portfolio_id = int(tx["PortfolioID"])
            if tx_portfolio_id != int(session.portfolio_id):
                raise ValidationError("Cannot undo transaction from another portfolio.")
            if int(tx["IsReverted"]) == 1:
                raise ValidationError("That transaction has already been reverted.")

            ttype = str(tx["Type"]).upper()
            ticker = str(tx["Ticker"]).upper()
            price = float(tx["Price"])
            qty = float(tx["Quantity"])

            if ttype == "BUY":
                inverse_id = self._undo_buy(conn, session.portfolio_id, ticker, qty, price, now)
            elif ttype == "SELL":
                inverse_id = self._undo_sell(conn, session.portfolio_id, ticker, qty, price, now)
            elif ttype == "DEPOSIT":
                inverse_id = self._undo_deposit(conn, session.portfolio_id, qty, now)
            elif ttype == "WITHDRAW":
                inverse_id = self._undo_withdraw(conn, session.portfolio_id, qty, now)
            else:
                raise ValidationError(f"Unsupported transaction type for undo: {ttype}")

            self._txns.mark_reverted(original_id, inverse_id, conn=conn)

        session.undo_stack.pop()
        session.redo_stack.append(original_id)
        return inverse_id

    def redo(self, session: PortfolioSession) -> int:
        if not session.redo_stack:
            raise ValidationError("Nothing to redo.")
        original_id = int(session.redo_stack[-1])
        now = datetime.now(timezone.utc)

        with db_session() as conn:
            tx = self._txns.get_by_id(original_id, conn=conn)
            tx_portfolio_id = int(tx["PortfolioID"])
            if tx_portfolio_id != int(session.portfolio_id):
                raise ValidationError("Cannot redo transaction from another portfolio.")
            if int(tx["IsReverted"]) != 1:
                raise ValidationError("That transaction is not currently undone.")
            if tx["RevertedBy"] is None:
                raise ValidationError("Redo metadata missing for this transaction.")

            undo_id = int(tx["RevertedBy"])
            undo_tx = self._txns.get_by_id(undo_id, conn=conn)
            undo_type = str(undo_tx["Type"]).upper()
            if int(undo_tx["PortfolioID"]) != int(session.portfolio_id):
                raise ValidationError("Redo linkage points to another portfolio.")
            if undo_type not in UNDO_ACTION_TYPES:
                raise ValidationError("Redo linkage does not point to an undo transaction.")
            if int(undo_tx["IsReverted"]) == 1:
                raise ValidationError("That undo transaction has already been consumed.")

            ttype = str(tx["Type"]).upper()
            expected_undo_type = UNDO_TYPE_BY_USER_TYPE.get(ttype)
            if expected_undo_type is None:
                raise ValidationError(f"Unsupported transaction type for redo: {ttype}")
            if undo_type != expected_undo_type:
                raise ValidationError("Redo linkage type mismatch.")

            ticker = str(tx["Ticker"]).upper()
            price = float(tx["Price"])
            qty = float(tx["Quantity"])

            if ttype == "BUY":
                new_id = self._buy_at_price_in_conn(
                    conn,
                    session.portfolio_id,
                    ticker,
                    qty,
                    price,
                    now,
                    action_type="BUY",
                    consume_redo_branch=False,
                )
            elif ttype == "SELL":
                new_id = self._sell_at_price_in_conn(
                    conn,
                    session.portfolio_id,
                    ticker,
                    qty,
                    price,
                    now,
                    action_type="SELL",
                    consume_redo_branch=False,
                )
            elif ttype == "DEPOSIT":
                new_id = self._deposit_in_conn(
                    conn,
                    session.portfolio_id,
                    qty,
                    now,
                    consume_redo_branch=False,
                )
            elif ttype == "WITHDRAW":
                new_id = self._withdraw_in_conn(
                    conn,
                    session.portfolio_id,
                    qty,
                    now,
                    consume_redo_branch=False,
                )
            else:
                raise ValidationError(f"Unsupported transaction type for redo: {ttype}")

            self._txns.mark_reverted(undo_id, new_id, conn=conn)

        session.redo_stack.pop()
        session.undo_stack.append(int(new_id))
        return new_id

    # ---- Precise undo implementations ----
    def _undo_buy(self, conn, portfolio_id: int, ticker: str, qty: float, price: float, now: datetime) -> int:
        # Undo BUY: add cash back and restore previous avg price
        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        self._portfolios.set_cash(portfolio_id, cash + (price * qty), conn=conn)

        row = self._holdings.get_holding(portfolio_id, ticker, conn=conn)
        if row is None:
            raise ValidationError("Cannot undo BUY: holding row missing.")

        current_qty = float(row["Quantity"])
        current_avg = float(row["AvgPurchasePrice"])

        prev_qty = current_qty - qty
        if prev_qty <= 1e-9:
            prev_qty = 0.0
            prev_avg = 0.0
        else:
            prev_avg = ((current_avg * current_qty) - (price * qty)) / prev_qty
            if prev_avg < 0.0 and abs(prev_avg) < 1e-9:
                prev_avg = 0.0

        self._holdings.upsert_holding(portfolio_id, ticker, prev_qty, prev_avg, now, conn=conn)
        return self._txns.insert_transaction(portfolio_id, ticker, "UNDO_BUY", now, price, qty, conn=conn)

    def _undo_sell(self, conn, portfolio_id: int, ticker: str, qty: float, price: float, now: datetime) -> int:
        # Undo SELL: remove proceeds and add qty back; avg stays unchanged
        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        proceeds = price * qty
        if proceeds > cash + 1e-9:
            raise ValidationError("Cannot undo SELL: not enough cash to remove proceeds.")
        self._portfolios.set_cash(portfolio_id, cash - proceeds, conn=conn)

        row = self._holdings.get_holding(portfolio_id, ticker, conn=conn)
        avg = float(row["AvgPurchasePrice"]) if row else 0.0
        current_qty = float(row["Quantity"]) if row else 0.0

        self._holdings.upsert_holding(portfolio_id, ticker, current_qty + qty, avg, now, conn=conn)
        return self._txns.insert_transaction(portfolio_id, ticker, "UNDO_SELL", now, price, qty, conn=conn)

    def _undo_deposit(self, conn, portfolio_id: int, amount: float, now: datetime) -> int:
        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        if amount > cash + 1e-9:
            raise ValidationError("Cannot undo deposit: cash has been spent (not last action).")
        self._portfolios.set_cash(portfolio_id, cash - amount, conn=conn)
        return self._txns.insert_transaction(portfolio_id, "CASH", "UNDO_DEPOSIT", now, 1.0, amount, conn=conn)

    def _undo_withdraw(self, conn, portfolio_id: int, amount: float, now: datetime) -> int:
        cash = self._portfolios.get_cash(portfolio_id, conn=conn)
        self._portfolios.set_cash(portfolio_id, cash + amount, conn=conn)
        return self._txns.insert_transaction(portfolio_id, "CASH", "UNDO_WITHDRAW", now, 1.0, amount, conn=conn)

    # ---- Transaction lineage / audit ----
    def list_transaction_history(self, portfolio_id: int) -> list[dict]:
        rows = self._txns.list_all(portfolio_id)
        return [
            {
                "transaction_id": int(r["TransactionID"]),
                "portfolio_id": int(r["PortfolioID"]),
                "ticker": str(r["Ticker"]),
                "type": str(r["Type"]),
                "date": str(r["Date"]),
                "price": float(r["Price"]),
                "quantity": float(r["Quantity"]),
                "is_reverted": bool(int(r["IsReverted"])),
                "reverted_by": None if r["RevertedBy"] is None else int(r["RevertedBy"]),
            }
            for r in rows
        ]

    # ---- Snapshot ----
    def get_portfolio_snapshot(self, portfolio_id: int) -> PortfolioSnapshot:
        cash = self._portfolios.get_cash(portfolio_id)
        rows = self._holdings.list_holdings(portfolio_id, include_zero=False)
        holdings = [
            {
                "ticker": str(r["Ticker"]),
                "quantity": float(r["Quantity"]),
                "avg_purchase_price": float(r["AvgPurchasePrice"]),
                "last_updated": str(r["LastUpdated"]),
            }
            for r in rows
        ]
        return PortfolioSnapshot(portfolio_id=portfolio_id, cash=float(cash), holdings=holdings)

    def list_portfolios(self, user_id: int) -> list[dict]:
        rows = self._portfolios.list_portfolios(user_id)
        return [
            {
                "portfolio_id": int(r["PortfolioID"]),
                "name": str(r["Name"]),
                "creation_date": str(r["CreationDate"]),
                "cash": float(r["CurrentCash"]),
            }
            for r in rows
        ]
