"""
Data models for the weather API client.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

REQUEST_ID_SHORT_LENGTH = int(os.environ.get("WEATHER_API_REQUEST_ID_SHORT_LENGTH", "8"))


@dataclass
class AuthResponse:
    """Response from the authentication endpoint."""
    access_token: str
    request_id: str
    data_url: str
    city: str
    expires_at: Optional[datetime] = None
    instructions: Optional[str] = None
    
    @property
    def request_id_short(self) -> str:
        """Return first REQUEST_ID_SHORT_LENGTH characters of request_id for logging."""
        return self.request_id[:REQUEST_ID_SHORT_LENGTH] if len(self.request_id) >= REQUEST_ID_SHORT_LENGTH else self.request_id


@dataclass
class DataPage:
    """Parsed response from the data endpoint."""
    items: list[Any] = field(default_factory=list)
    next_url: Optional[str] = None
    page: Optional[int] = None
    total_pages: Optional[int] = None
    has_more: Optional[bool] = None
    cursor: Optional[str] = None
