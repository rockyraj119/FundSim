from datetime import date
from pathlib import Path
import sys

# Ensure project root is on sys.path when running this file directly
ROOT = Path(__file__).resolve().parents[1]
ROOT_STR = str(ROOT)
if ROOT_STR not in sys.path:
    sys.path.insert(0, ROOT_STR)

from data.db import get_connection
from services.auth_service import AuthService
from services.market_data_service import MarketDataService
from services.portfolio_service import PortfolioService


def show_db_state(portfolio_id: int) -> None:
    with get_connection() as conn:
        cash_row = conn.execute(
            "SELECT CurrentCash FROM Portfolios WHERE PortfolioID=?;",
            (portfolio_id,)
        ).fetchone()
        cash = cash_row[0] if cash_row else None

        holdings = conn.execute(
            "SELECT Ticker, Quantity, AvgPurchasePrice FROM Holdings WHERE PortfolioID=? ORDER BY Ticker;",
            (portfolio_id,)
        ).fetchall()

        txns = conn.execute(
            "SELECT TransactionID, Type, Ticker, Price, Quantity, IsReverted, RevertedBy "
            "FROM Transactions WHERE PortfolioID=? ORDER BY TransactionID;",
            (portfolio_id,)
        ).fetchall()

    print("\n=== DB STATE ===")
    print("Cash:", cash)
    print("Holdings:")
    for h in holdings:
        print(" ", dict(h))
    print("Transactions:")
    for t in txns:
        print(" ", dict(t))


def main():
    # Optional: wipe DB for clean test evidence
    # if Path(DB_PATH).exists():
    #     Path(DB_PATH).unlink()

    # init_db()

    auth = AuthService()
    market = MarketDataService(cache_ttl_seconds=60)
    svc = PortfolioService(market)

    username = "test_user"
    password = "test_password_123"

    try:
        user_id = auth.register(username, password)
        print("Registered UserID =", user_id)
    except Exception:
        user_id = auth.login(username, password)
        print("Logged in UserID =", user_id)

    portfolio_id = svc.create_portfolio(user_id, "UndoRedo Test", 10_000.0, date.today())
    session = svc.open_session(portfolio_id)

    # print("====TEST A====")
    # print("\n[1] Initial state")
    # show_db_state(portfolio_id)

    # print("\n[2] Deposit £1000")
    # deposit_tx = svc.deposit(portfolio_id, 1000.0, session=session)
    # print("Deposit TransactionID =", deposit_tx)
    # show_db_state(portfolio_id)

    # print("\n[3] Buy AAPL x2")
    # buy_tx = svc.buy(portfolio_id, "AAPL", 2.0, session=session)
    # print("Buy TransactionID =", buy_tx)
    # show_db_state(portfolio_id)

    # print("\n[4] Undo (should undo BUY)")
    # undo_tx = svc.undo(session)
    # print("Undo TransactionID =", undo_tx)
    # show_db_state(portfolio_id)

    # print("\n[5] Redo (should re-apply BUY)")
    # redo_tx = svc.redo(session)
    # print("Redo TransactionID =", redo_tx)
    # show_db_state(portfolio_id)

    # print("\n[6](should reset portfolio to zero)")
    # redo_tx = svc.undo(session)
    # print("Undo TransactionID =", redo_tx)
    # deposit_tx = svc.withdraw(portfolio_id, 1000.0, session=session)
    # show_db_state(portfolio_id)

    # print("\nStacks:")
    # print("undo_stack size =", len(session.undo_stack))
    # print("redo_stack size =", len(session.redo_stack))
    # print("\n\n")

    print("====TEST B====")
    print("\n[1] Initial state")
    show_db_state(portfolio_id)

    print("\n[2] Buy AAPL x2")
    buy_tx = svc.buy(portfolio_id, "AAPL", 2.0, session=session)
    print("Buy TransactionID =", buy_tx)
    show_db_state(portfolio_id)

    print("\n[3] Buy AAPL x1 (custom price)")
    buy_tx = svc._buy_at_price(portfolio_id, "AAPL", 1.0, 250, "BUY")
    session.undo_stack.append(buy_tx)
    print("Buy TransactionID =", buy_tx)
    show_db_state(portfolio_id)

    print("\n[4] Undo (undoes second BUY)")
    undo_tx = svc.undo(session)
    print("Undo TransactionID =", undo_tx)
    show_db_state(portfolio_id)

    print("\nStacks:")
    print("undo_stack size =", len(session.undo_stack))
    print("redo_stack size =", len(session.redo_stack))
    print("\n\n")


if __name__ == "__main__":
    main()
