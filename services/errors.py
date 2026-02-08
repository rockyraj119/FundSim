"""Custom exception types used across the services layer."""


class AuthError(Exception):
    """Raised when authentication or registration fails."""


class ValidationError(Exception):
    """Raised when a user action fails validation."""


class InsufficientCash(ValidationError):
    """Raised when attempting to spend more cash than available."""


class InsufficientHoldings(ValidationError):
    """Raised when attempting to sell more shares than are held."""


class AnalyticsError(Exception):
    """Base error for analytics flows."""


class AnalyticsInputError(AnalyticsError):
    """Raised when analytics inputs (dates, IDs, etc.) are invalid."""


class AnalyticsDataError(AnalyticsError):
    """Raised when required analytics data is missing/inadequate."""


class AnalyticsComputationError(AnalyticsError):
    """Raised when an internal analytics computation check fails."""


class BacktestError(AnalyticsError):
    """Base error for backtest flows."""


class BacktestInputError(BacktestError):
    """Raised when backtest inputs are invalid."""


class BacktestDataError(BacktestError):
    """Raised when backtest market data is missing/inadequate."""
