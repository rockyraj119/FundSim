from datetime import date, datetime, timezone
from pathlib import Path
import random
import tempfile
import unittest

import data.db as db_module
from data.db import db_session, get_connection, init_db
from data.repositories import UsersRepo
from services.errors import InsufficientCash, InsufficientHoldings, ValidationError
from services.portfolio_service import PortfolioService, PortfolioSession, USER_ACTION_TYPES, UNDO_ACTION_TYPES


class FakeMarketDataService:
    def __init__(self) -> None:
        self._prices = {
            "AAPL": 100.0,
            "MSFT": 200.0,
        }

    def get_latest_price(self, ticker: str) -> float:
        t = ticker.strip().upper()
        if t not in self._prices:
            raise ValueError("Unknown ticker")
        return float(self._prices[t])


class UndoRedoStackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._old_db_path = db_module.DB_PATH
        db_module.DB_PATH = Path(self._tmpdir.name) / "portfolios.db"
        init_db()

        self.users = UsersRepo()
        self.market = FakeMarketDataService()
        self.svc = PortfolioService(self.market)
        self.user_id = self.users.create_user("undo_redo_user", "hash")

    def tearDown(self) -> None:
        db_module.DB_PATH = self._old_db_path
        self._tmpdir.cleanup()

    def _new_portfolio(self, cash: float = 1_000.0) -> int:
        return self.svc.create_portfolio(self.user_id, "Undo Redo Test", cash, date.today())

    def _assert_session_matches_rebuild(self, session: PortfolioSession, portfolio_id: int) -> None:
        rebuilt = self.svc.open_session(portfolio_id)
        self.assertEqual(session.undo_stack, rebuilt.undo_stack)
        self.assertEqual(session.redo_stack, rebuilt.redo_stack)

    def _assert_stack_rows_valid(self, session: PortfolioSession, portfolio_id: int) -> None:
        conn = get_connection()
        try:
            for tx_id in session.undo_stack:
                row = conn.execute("SELECT * FROM Transactions WHERE TransactionID = ?;", (int(tx_id),)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(int(row["PortfolioID"]), int(portfolio_id))
                self.assertIn(str(row["Type"]).upper(), USER_ACTION_TYPES)
                self.assertEqual(int(row["IsReverted"]), 0)

            for tx_id in session.redo_stack:
                row = conn.execute("SELECT * FROM Transactions WHERE TransactionID = ?;", (int(tx_id),)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(int(row["PortfolioID"]), int(portfolio_id))
                self.assertIn(str(row["Type"]).upper(), USER_ACTION_TYPES)
                self.assertEqual(int(row["IsReverted"]), 1)
                undo_id = row["RevertedBy"]
                self.assertIsNotNone(undo_id)
                undo_row = conn.execute("SELECT * FROM Transactions WHERE TransactionID = ?;", (int(undo_id),)).fetchone()
                self.assertIsNotNone(undo_row)
                self.assertEqual(int(undo_row["PortfolioID"]), int(portfolio_id))
                self.assertIn(str(undo_row["Type"]).upper(), UNDO_ACTION_TYPES)
                self.assertEqual(int(undo_row["IsReverted"]), 0)
        finally:
            conn.close()

    def test_open_session_uses_latest_n_actions_not_oldest(self) -> None:
        pid = self._new_portfolio(cash=10_000.0)
        session = self.svc.open_session(pid)

        tx_ids: list[int] = []
        for _ in range(205):
            tx_ids.append(self.svc.deposit(pid, 1.0, session=session))

        reopened = self.svc.open_session(pid, history_limit=200)
        self.assertEqual(len(reopened.undo_stack), 200)
        self.assertEqual(reopened.undo_stack, tx_ids[-200:])

    def test_undo_failure_keeps_stack_unchanged(self) -> None:
        pid = self._new_portfolio()
        session = self.svc.open_session(pid)
        tx_id = self.svc.deposit(pid, 25.0, session=session)

        with db_session() as conn:
            conn.execute("UPDATE Transactions SET IsReverted = 1 WHERE TransactionID = ?;", (int(tx_id),))

        undo_before = list(session.undo_stack)
        redo_before = list(session.redo_stack)
        with self.assertRaises(ValidationError):
            self.svc.undo(session)

        self.assertEqual(session.undo_stack, undo_before)
        self.assertEqual(session.redo_stack, redo_before)

    def test_redo_failure_keeps_stack_unchanged(self) -> None:
        pid = self._new_portfolio(cash=500.0)
        session = self.svc.open_session(pid)
        self.svc.withdraw(pid, 100.0, session=session)
        self.svc.undo(session)

        with db_session() as conn:
            conn.execute("UPDATE Portfolios SET CurrentCash = 0 WHERE PortfolioID = ?;", (int(pid),))

        undo_before = list(session.undo_stack)
        redo_before = list(session.redo_stack)
        with self.assertRaises(InsufficientCash):
            self.svc.redo(session)

        self.assertEqual(session.undo_stack, undo_before)
        self.assertEqual(session.redo_stack, redo_before)

    def test_undo_rejects_foreign_transaction_id(self) -> None:
        p1 = self._new_portfolio()
        p2 = self.svc.create_portfolio(self.user_id, "Other", 1_000.0, date.today())
        s1 = self.svc.open_session(p1)
        s2 = self.svc.open_session(p2)
        foreign_tx = self.svc.deposit(p2, 10.0, session=s2)
        s1.undo_stack.append(foreign_tx)

        with self.assertRaises(ValidationError):
            self.svc.undo(s1)

        self.assertEqual(s1.undo_stack[-1], foreign_tx)

    def test_redo_rejects_foreign_transaction_id(self) -> None:
        p1 = self._new_portfolio()
        p2 = self.svc.create_portfolio(self.user_id, "Other", 1_000.0, date.today())
        s1 = self.svc.open_session(p1)
        s2 = self.svc.open_session(p2)
        original_tx = self.svc.deposit(p2, 10.0, session=s2)
        self.svc.undo(s2)
        s1.redo_stack.append(original_tx)

        with self.assertRaises(ValidationError):
            self.svc.redo(s1)

        self.assertEqual(s1.redo_stack[-1], original_tx)

    def test_redo_persists_after_reopen(self) -> None:
        pid = self._new_portfolio()
        session = self.svc.open_session(pid)
        original_tx = self.svc.buy(pid, "AAPL", 2.0, session=session)
        self.svc.undo(session)

        reopened = self.svc.open_session(pid)
        self.assertEqual(reopened.redo_stack, [original_tx])
        self.svc.redo(reopened)

        snapshot = self.svc.get_portfolio_snapshot(pid)
        self.assertAlmostEqual(snapshot.cash, 800.0, places=6)
        self.assertEqual(len(snapshot.holdings), 1)
        self.assertEqual(snapshot.holdings[0]["ticker"], "AAPL")
        self.assertAlmostEqual(snapshot.holdings[0]["quantity"], 2.0, places=6)

    def test_new_user_action_after_undo_clears_redo_after_reopen(self) -> None:
        pid = self._new_portfolio()
        session = self.svc.open_session(pid)
        self.svc.deposit(pid, 100.0, session=session)
        self.svc.undo(session)
        self.svc.withdraw(pid, 50.0, session=session)

        reopened = self.svc.open_session(pid)
        self.assertEqual(reopened.redo_stack, [])
        with self.assertRaises(ValidationError):
            self.svc.redo(reopened)

    def test_multiple_undos_then_partial_redo_order_persists_after_reopen(self) -> None:
        pid = self._new_portfolio()
        session = self.svc.open_session(pid)
        _ = self.svc.deposit(pid, 10.0, session=session)
        t2 = self.svc.deposit(pid, 20.0, session=session)
        t3 = self.svc.withdraw(pid, 5.0, session=session)

        self.svc.undo(session)
        self.svc.undo(session)

        reopened = self.svc.open_session(pid)
        self.assertEqual(reopened.redo_stack, [t3, t2])

        self.svc.redo(reopened)
        cash_row = self.svc._portfolios.get_cash(pid)
        self.assertAlmostEqual(cash_row, 1030.0, places=6)

        reopened_again = self.svc.open_session(pid)
        self.assertEqual(reopened_again.redo_stack, [t3])

        self.svc.redo(reopened_again)
        final_cash = self.svc._portfolios.get_cash(pid)
        self.assertAlmostEqual(final_cash, 1025.0, places=6)

    def test_redo_marks_undo_row_consumed(self) -> None:
        pid = self._new_portfolio()
        session = self.svc.open_session(pid)
        original_id = self.svc.deposit(pid, 100.0, session=session)
        undo_id = self.svc.undo(session)
        redo_id = self.svc.redo(session)

        conn = get_connection()
        try:
            original = conn.execute("SELECT * FROM Transactions WHERE TransactionID = ?;", (int(original_id),)).fetchone()
            undo = conn.execute("SELECT * FROM Transactions WHERE TransactionID = ?;", (int(undo_id),)).fetchone()
        finally:
            conn.close()

        self.assertEqual(int(original["IsReverted"]), 1)
        self.assertEqual(int(original["RevertedBy"]), int(undo_id))
        self.assertEqual(int(undo["IsReverted"]), 1)
        self.assertEqual(int(undo["RevertedBy"]), int(redo_id))

    def test_undo_buy_clamps_tiny_negative_avg(self) -> None:
        pid = self._new_portfolio()
        now = datetime.now(timezone.utc)
        self.svc._holdings.upsert_holding(pid, "AAPL", 0.6, 0.49999999975, now)

        with db_session() as conn:
            self.svc._undo_buy(conn, pid, "AAPL", 0.3, 1.0, now)

        row = self.svc._holdings.get_holding(pid, "AAPL")
        self.assertIsNotNone(row)
        self.assertAlmostEqual(float(row["Quantity"]), 0.3, places=8)
        self.assertGreaterEqual(float(row["AvgPurchasePrice"]), 0.0)
        self.assertAlmostEqual(float(row["AvgPurchasePrice"]), 0.0, places=12)

    def test_randomized_sequences_keep_stack_rebuild_consistent(self) -> None:
        pid = self._new_portfolio(cash=5_000.0)
        session = self.svc.open_session(pid)
        rng = random.Random(42)

        for _ in range(250):
            op = rng.choice(["deposit", "withdraw", "buy", "sell", "undo", "redo", "reopen"])
            try:
                if op == "deposit":
                    amount = float(rng.randint(1, 200))
                    self.svc.deposit(pid, amount, session=session)
                elif op == "withdraw":
                    amount = float(rng.randint(1, 200))
                    self.svc.withdraw(pid, amount, session=session)
                elif op == "buy":
                    qty = float(rng.randint(1, 10)) / 10.0
                    self.svc.buy(pid, "AAPL", qty, session=session)
                elif op == "sell":
                    qty = float(rng.randint(1, 10)) / 10.0
                    self.svc.sell(pid, "AAPL", qty, session=session)
                elif op == "undo":
                    self.svc.undo(session)
                elif op == "redo":
                    self.svc.redo(session)
                else:
                    session = self.svc.open_session(pid)
            except (ValidationError, InsufficientCash, InsufficientHoldings):
                pass

            self._assert_session_matches_rebuild(session, pid)
            self._assert_stack_rows_valid(session, pid)


if __name__ == "__main__":
    unittest.main()
