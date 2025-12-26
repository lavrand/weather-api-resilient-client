"""
Custom exceptions for the weather API client.
"""

from __future__ import annotations

from typing import Optional

DATA_SOURCE_ERROR = "DATA_SOURCE_ERROR"


class WeatherApiError(Exception):
    """Base exception for all weather API errors."""
    pass


class AuthError(WeatherApiError):
    """Authentication-related errors."""
    pass


class ApiError(WeatherApiError):
    """HTTP API errors."""
    
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class ParseError(WeatherApiError):
    """Response parsing errors."""
    pass


class PaginationError(WeatherApiError):
    """Pagination-related errors."""
    pass


class NonRetryablePageError(WeatherApiError):
    """
    Raised when the API returns an error indicating the page should not be retried.
    
    This typically happens with DATA_SOURCE_ERROR or "Do not retry this page" messages.
    The appropriate response is to restart the entire session with fresh auth.
    """
    
    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        error_code: Optional[str] = None,
        api_message: Optional[str] = None,
        url: Optional[str] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.api_message = api_message
        self.url = url
    
    def __str__(self) -> str:
        parts = [super().__str__()]
        if self.error_code:
            parts.append(f"error_code={self.error_code}")
        if self.status_code:
            parts.append(f"status={self.status_code}")
        return " ".join(parts)


class SessionRestartError(WeatherApiError):
    """
    Raised when maximum session restarts have been exceeded.
    
    This indicates persistent failures that cannot be recovered from.
    """
    
    def __init__(self, message: str, restart_count: int, max_restarts: int):
        super().__init__(message)
        self.restart_count = restart_count
        self.max_restarts = max_restarts
