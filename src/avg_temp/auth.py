"""
Authentication client for the weather API.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Optional
from urllib.parse import urlparse, parse_qs

from avg_temp.errors import AuthError
from avg_temp.http import HttpClient
from avg_temp.models import AuthResponse, REQUEST_ID_SHORT_LENGTH

DEFAULT_AUTH_URL = "https://gw4favkunc.execute-api.il-central-1.amazonaws.com/auth"
AUTH_URL = os.environ.get("WEATHER_API_AUTH_URL", DEFAULT_AUTH_URL)

logger = logging.getLogger(__name__)


def infer_city(request_id: str, data_url: str) -> str:
    """Infer city name from request_id or data_url."""
    parsed = urlparse(data_url)
    query = parse_qs(parsed.query)
    if 'city' in query:
        return query['city'][0]
    
    path_parts = parsed.path.strip('/').split('/')
    for part in path_parts:
        if part and part not in ('data', 'api', 'v1', 'v2'):
            return part
    
    return request_id[:REQUEST_ID_SHORT_LENGTH] if len(request_id) > REQUEST_ID_SHORT_LENGTH else request_id


def parse_expires_at(expires_str: Optional[str]) -> Optional[datetime]:
    """Parse expires_at string to datetime."""
    if not expires_str:
        return None
    
    try:
        if expires_str.endswith('Z'):
            expires_str = expires_str[:-1] + '+00:00'
        return datetime.fromisoformat(expires_str)
    except Exception:
        logger.debug(f"event=expires_at_parse_failed value={expires_str!r}")
        return None


class AuthClient:
    """Client for authentication operations."""
    
    def __init__(
        self,
        http_client: HttpClient,
        auth_url: str = AUTH_URL,
    ):
        self.http = http_client
        self.auth_url = auth_url
    
    def authenticate(self) -> AuthResponse:
        """
        Authenticate with the API and return auth response.
        
        Returns:
            AuthResponse with token, request_id, data_url, city, expires_at
            
        Raises:
            AuthError: If authentication fails or required fields are missing
        """
        logger.debug(f"event=auth_start url={self.auth_url}")
        
        try:
            response = self.http.request_with_retry("POST", self.auth_url)
            response.raise_for_status()
        except Exception as e:
            logger.error(f"event=auth_failed error={e}")
            raise AuthError(f"Authentication request failed: {e}") from e
        
        try:
            data = response.json()
        except Exception as e:
            raise AuthError(f"Failed to parse auth response as JSON: {e}") from e
        
        access_token = data.get('access_token') or data.get('token')
        request_id = data.get('request_id')
        data_url = data.get('data_url')
        
        if not access_token:
            raise AuthError("Auth response missing token field (tried 'access_token' and 'token')")
        if not request_id:
            raise AuthError("Auth response missing 'request_id' field")
        if not data_url:
            raise AuthError("Auth response missing 'data_url' field")
        
        if 'request_id' not in data_url:
            separator = '&' if '?' in data_url else '?'
            data_url = f"{data_url}{separator}request_id={request_id}"
        
        city = data.get('city') or data.get('dataset')
        if not city:
            city = infer_city(request_id, data_url)
        
        expires_at = parse_expires_at(data.get('expires_at'))
        instructions = data.get('instructions')
        
        auth = AuthResponse(
            access_token=access_token,
            request_id=request_id,
            data_url=data_url,
            city=city,
            expires_at=expires_at,
            instructions=instructions,
        )
        
        expires_str = expires_at.isoformat() if expires_at else 'unknown'
        logger.info(
            f"event=auth_success city={auth.city} "
            f"request_id_short={auth.request_id_short} expires_at={expires_str}"
        )
        
        return auth
