"""
avg_temp - Weather API client for fetching and averaging temperature data.
"""

from avg_temp.models import AuthResponse, DataPage, REQUEST_ID_SHORT_LENGTH
from avg_temp.client import WeatherClient
from avg_temp.errors import (
    AuthError,
    ApiError,
    ParseError,
    PaginationError,
    NonRetryablePageError,
    SessionRestartError,
    DATA_SOURCE_ERROR,
)

__all__ = [
    "AuthResponse",
    "DataPage",
    "WeatherClient",
    "AuthError",
    "ApiError",
    "ParseError",
    "PaginationError",
    "NonRetryablePageError",
    "SessionRestartError",
    "DATA_SOURCE_ERROR",
]
