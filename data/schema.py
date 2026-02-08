"""SQLite schema used to create all application tables and indexes."""

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS Users(
    UserID       INTEGER PRIMARY KEY AUTOINCREMENT,
    Name         TEXT    NOT NULL UNIQUE,
    PasswordHash TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS Portfolios(
    PortfolioID  INTEGER PRIMARY KEY AUTOINCREMENT,
    UserID       INTEGER NOT NULL,
    Name         TEXT    NOT NULL,
    CreationDate TEXT    NOT NULL,              
    CurrentCash  REAL    NOT NULL CHECK (CurrentCash >= 0),
    FOREIGN KEY (UserID) REFERENCES Users(UserID) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS Holdings(
    HoldingID        INTEGER PRIMARY KEY AUTOINCREMENT,
    PortfolioID      INTEGER NOT NULL,
    Ticker           TEXT    NOT NULL,                                
    Quantity         REAL    NOT NULL CHECK (Quantity >= 0),          
    AvgPurchasePrice REAL    NOT NULL CHECK (AvgPurchasePrice >= 0), 
    LastUpdated      TEXT    NOT NULL,
    FOREIGN KEY (PortfolioID) REFERENCES Portfolios(PortfolioID) ON DELETE CASCADE,
    UNIQUE (PortfolioID, Ticker)
);

CREATE TABLE IF NOT EXISTS Transactions(
    TransactionID INTEGER PRIMARY KEY AUTOINCREMENT,
    PortfolioID   INTEGER NOT NULL,
    Ticker        TEXT    NOT NULL,     -- use "CASH" for deposit/withdraw
    Type          TEXT    NOT NULL,     -- BUY, SELL, DEPOSIT, WITHDRAW, ...
    Date          TEXT    NOT NULL,     
    Price         REAL    NOT NULL CHECK (Price >= 0),     -- For CASH, this is always 1.0
    Quantity      REAL    NOT NULL CHECK (Quantity >= 0),     --For CASH, this is the cash amount
    IsReverted    INTEGER NOT NULL DEFAULT 0 CHECK (IsReverted IN (0,1)),
    RevertedBy    INTEGER,
    FOREIGN KEY (PortfolioID) REFERENCES Portfolios(PortfolioID) ON DELETE CASCADE,
    FOREIGN KEY (RevertedBy) REFERENCES Transactions(TransactionID)
);

CREATE INDEX IF NOT EXISTS idx_portfolios_user ON Portfolios(UserID);
CREATE INDEX IF NOT EXISTS idx_holdings_portfolio ON Holdings(PortfolioID);
CREATE INDEX IF NOT EXISTS idx_transactions_portfolio_date ON Transactions(PortfolioID, Date);
"""
