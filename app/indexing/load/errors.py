"""Errors that define parser fallback behavior."""


class RetryableParseError(RuntimeError):
    """A transient parser failure that permits a configured fallback."""


class UnusableParseError(ValueError):
    """A successful parser response without content usable by ingestion."""
