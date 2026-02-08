"""Repositories encapsulating all database access for the domain models."""


from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, date
import sqlite3
from typing import Iterable

from data.db import db_session


@contextmanager
def use_conn(conn: sqlite3.Connection | None):
    """If conn is provided, reuse it. Otherwise create a new atomic db_session."""
    if conn is None:
        with db_session() as c:
            yield c
    else:
        yield conn


@dataclass(frozen=True)
class UserRecord:
    user_id: int
    name: str
    password_hash: str


class UsersRepo:
    def create_user(self, name: str, password_hash: str, conn: sqlite3.Connection | None = None) -> int:
        with use_conn(conn) as c:
            cur = c.execute("INSERT INTO Users(Name, PasswordHash) VALUES(?, ?);", (name, password_hash))
            return int(cur.lastrowid)

    def get_by_name(self, name: str, conn: sqlite3.Connection | None = None) -> UserRecord | None:
        with use_conn(conn) as c:
            row = c.execute("SELECT UserID, Name, PasswordHash FROM Users WHERE Name = ?;", (name,)).fetchone()
            if not row:
                return None
            return UserRecord(int(row["UserID"]), str(row["Name"]), str(row["PasswordHash"]))


class PortfoliosRepo:
    def create_portfolio(self, user_id: int, name: str, creation_date: date, initial_cash: float, conn: sqlite3.Connection | None = None) -> int:
        with use_conn(conn) as c:
            cur = c.execute(
                "INSERT INTO Portfolios(UserID, Name, CreationDate, CurrentCash) VALUES(?, ?, ?, ?);",
                (user_id, name, creation_date.isoformat(), float(initial_cash)),
            )
            return int(cur.lastrowid)

    def list_portfolios(self, user_id: int, conn: sqlite3.Connection | None = None) -> list[sqlite3.Row]:
        with use_conn(conn) as c:
            return list(
                c.execute(
                    "SELECT PortfolioID, Name, CreationDate, CurrentCash FROM Portfolios WHERE UserID = ? ORDER BY PortfolioID DESC;",
                    (user_id,),
                ).fetchall()
            )

    def get_cash(self, portfolio_id: int, conn: sqlite3.Connection | None = None) -> float:
        with use_conn(conn) as c:
            row = c.execute("SELECT CurrentCash FROM Portfolios WHERE PortfolioID = ?;", (portfolio_id,)).fetchone()
            if not row:
                raise ValueError("Portfolio not found.")
            return float(row["CurrentCash"])

    def set_cash(self, portfolio_id: int, new_cash: float, conn: sqlite3.Connection | None = None) -> None:
        with use_conn(conn) as c:
            c.execute("UPDATE Portfolios SET CurrentCash = ? WHERE PortfolioID = ?;", (float(new_cash), portfolio_id))

    def get_portfolio(self, portfolio_id: int, conn=None):
        with use_conn(conn) as c:
            row = c.execute(
                "SELECT PortfolioID, UserID, Name, CreationDate, CurrentCash "
                "FROM Portfolios WHERE PortfolioID=?;",
                (int(portfolio_id),)
            ).fetchone()
            if not row:
                raise ValueError("Portfolio not found.")
            return row



class HoldingsRepo:
    def get_holding(self, portfolio_id: int, ticker: str, conn: sqlite3.Connection | None = None) -> sqlite3.Row | None:
        with use_conn(conn) as c:
            return c.execute(
                "SELECT * FROM Holdings WHERE PortfolioID = ? AND Ticker = ?;",
                (portfolio_id, ticker),
            ).fetchone()

    def list_holdings(self, portfolio_id: int, include_zero: bool = False, conn: sqlite3.Connection | None = None) -> list[sqlite3.Row]:
        with use_conn(conn) as c:
            if include_zero:
                q = "SELECT Ticker, Quantity, AvgPurchasePrice, LastUpdated FROM Holdings WHERE PortfolioID = ? ORDER BY Ticker;"
                return list(c.execute(q, (portfolio_id,)).fetchall())

            q = "SELECT Ticker, Quantity, AvgPurchasePrice, LastUpdated FROM Holdings WHERE PortfolioID = ? AND Quantity > 0 ORDER BY Ticker;"
            return list(c.execute(q, (portfolio_id,)).fetchall())

    def upsert_holding(self, portfolio_id: int, ticker: str, quantity: float, avg_price: float, last_updated: datetime, conn: sqlite3.Connection | None = None) -> None:
        with use_conn(conn) as c:
            c.execute(
                "INSERT INTO Holdings(PortfolioID, Ticker, Quantity, AvgPurchasePrice, LastUpdated) "
                "VALUES(?, ?, ?, ?, ?) "
                "ON CONFLICT(PortfolioID, Ticker) DO UPDATE SET "
                "Quantity=excluded.Quantity, AvgPurchasePrice=excluded.AvgPurchasePrice, LastUpdated=excluded.LastUpdated;",
                (portfolio_id, ticker, float(quantity), float(avg_price), last_updated.isoformat(timespec="seconds")),
            )


class TransactionsRepo:
    UNDO_TYPES = ("UNDO_BUY", "UNDO_SELL", "UNDO_DEPOSIT", "UNDO_WITHDRAW")

    def insert_transaction(
        self,
        portfolio_id: int,
        ticker: str,
        type_: str,
        dt: datetime,
        price: float,
        quantity: float,
        is_reverted: bool = False,
        reverted_by: int | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> int:
        with use_conn(conn) as c:
            cur = c.execute(
                "INSERT INTO Transactions(PortfolioID, Ticker, Type, Date, Price, Quantity, IsReverted, RevertedBy) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?);",
                (
                    portfolio_id,
                    ticker,
                    type_,
                    dt.isoformat(timespec="seconds"),
                    float(price),
                    float(quantity),
                    1 if is_reverted else 0,
                    reverted_by,
                ),
            )
            return int(cur.lastrowid)

    def get_by_id(self, transaction_id: int, conn: sqlite3.Connection | None = None) -> sqlite3.Row:
        with use_conn(conn) as c:
            row = c.execute("SELECT * FROM Transactions WHERE TransactionID = ?;", (int(transaction_id),)).fetchone()
            if not row:
                raise ValueError("Transaction not found.")
            return row

    def mark_reverted(self, transaction_id: int, reverted_by: int, conn: sqlite3.Connection | None = None) -> None:
        with use_conn(conn) as c:
            c.execute(
                "UPDATE Transactions SET IsReverted = 1, RevertedBy = ? WHERE TransactionID = ?;",
                (int(reverted_by), int(transaction_id)),
            )

    def mark_reverted_many(
        self,
        transaction_ids: Iterable[int],
        reverted_by: int,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        ids = [int(tx_id) for tx_id in transaction_ids]
        if not ids:
            return
        with use_conn(conn) as c:
            placeholders = ",".join(["?"] * len(ids))
            c.execute(
                f"UPDATE Transactions SET IsReverted = 1, RevertedBy = ? "
                f"WHERE TransactionID IN ({placeholders}) AND IsReverted = 0;",
                [int(reverted_by), *ids],
            )

    def list_active_undo_ids(self, portfolio_id: int, conn: sqlite3.Connection | None = None) -> list[int]:
        with use_conn(conn) as c:
            placeholders = ",".join(["?"] * len(self.UNDO_TYPES))
            rows = c.execute(
                "SELECT TransactionID FROM Transactions "
                "WHERE PortfolioID = ? AND IsReverted = 0 "
                f"AND Type IN ({placeholders}) "
                "ORDER BY TransactionID ASC;",
                [int(portfolio_id), *self.UNDO_TYPES],
            ).fetchall()
            return [int(r["TransactionID"]) for r in rows]

    def list_all(self, portfolio_id: int, conn=None):
        with use_conn(conn) as c:
            return list(c.execute(
                "SELECT TransactionID, PortfolioID, Ticker, Type, Date, Price, Quantity, IsReverted, RevertedBy "
                "FROM Transactions WHERE PortfolioID=? ORDER BY Date ASC, TransactionID ASC;",
                (int(portfolio_id),)
            ).fetchall())
    
