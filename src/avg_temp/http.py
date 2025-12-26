"""
HTTP client with retry logic and session management.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Optional
from urllib.parse import urlparse

import requests
from requests.exceptions import ConnectionError, Timeout

from avg_temp.errors import NonRetryablePageError, DATA_SOURCE_ERROR
from avg_temp.retry import calculate_backoff

DEFAULT_MAX_RETRIES = int(os.environ.get("WEATHER_API_MAX_RETRIES", "7"))
DEFAULT_CONNECT_TIMEOUT = int(os.environ.get("WEATHER_API_CONNECT_TIMEOUT", "3"))
DEFAULT_READ_TIMEOUT = int(os.environ.get("WEATHER_API_READ_TIMEOUT", "10"))
MAX_QUERY_STRING_LOG_LENGTH = int(os.environ.get("WEATHER_API_MAX_QUERY_LOG_LENGTH", "50"))
MAX_BODY_LOG_LENGTH = int(os.environ.get("WEATHER_API_MAX_BODY_LOG_LENGTH", "500"))

logger = logging.getLogger(__name__)


def redact_url(url: str) -> str:
    """Redact sensitive query params from URL for logging."""
    parsed = urlparse(url)
    if len(parsed.query) > MAX_QUERY_STRING_LOG_LENGTH:
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?..."
    return url


class HttpClient:
    """HTTP client with retry logic and session management."""
    
    def __init__(
        self,
        max_retries: int = DEFAULT_MAX_RETRIES,
        connect_timeout: int = DEFAULT_CONNECT_TIMEOUT,
        read_timeout: int = DEFAULT_READ_TIMEOUT,
        log_http_bodies: bool = False,
    ):
        self.session = requests.Session()
        self.max_retries = max_retries
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.log_http_bodies = log_http_bodies
    
    @property
    def timeout(self) -> tuple[int, int]:
        """Return timeout tuple (connect, read)."""
        return (self.connect_timeout, self.read_timeout)
    
    def _check_non_retryable_error(self, response: requests.Response, url: str) -> None:
        """
        Check if response indicates a non-retryable error.
        
        Raises NonRetryablePageError for DATA_SOURCE_ERROR or "Do not retry" messages.
        """
        if response.status_code != 500:
            return
        
        try:
            data = response.json()
        except Exception:
            return
        
        error_code = data.get('error_code', '')
        message = data.get('message', '')
        
        is_data_source_error = error_code == DATA_SOURCE_ERROR
        is_do_not_retry = 'do not retry' in message.lower()
        
        if is_data_source_error or is_do_not_retry:
            logger.warning(
                f"event=non_retryable_error status=500 "
                f"error_code={error_code} message={message!r}"
            )
            raise NonRetryablePageError(
                message=f"Non-retryable error: {message}",
                status_code=500,
                error_code=error_code,
                api_message=message,
                url=url,
            )
    
    def request_with_retry(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[dict] = None,
        json: Optional[dict] = None,
        timeout: Optional[tuple[int, int]] = None,
    ) -> requests.Response:
        """
        Make an HTTP request with retry logic.
        
        Retries on: ConnectionError, Timeout, HTTP 5xx, 429, 408
        Does NOT retry on: non-429 4xx errors
        
        Raises NonRetryablePageError for DATA_SOURCE_ERROR responses.
        """
        if timeout is None:
            timeout = self.timeout
        
        log_headers = {
            k: ('Bearer ***' if k.lower() == 'authorization' and str(v).startswith('Bearer ') else v)
            for k, v in (headers or {}).items()
        }
        
        last_exception: Optional[Exception] = None
        redacted_url = redact_url(url)
        
        for attempt in range(self.max_retries):
            start_time = time.time()
            try:
                logger.debug(
                    f"event=http_request method={method} url={redacted_url} "
                    f"attempt={attempt + 1}/{self.max_retries}"
                )
                
                response = self.session.request(
                    method,
                    url,
                    headers=headers,
                    json=json,
                    timeout=timeout,
                )
                
                elapsed = time.time() - start_time
                
                logger.debug(
                    f"event=http_response method={method} url={redacted_url} "
                    f"status={response.status_code} elapsed={elapsed:.2f}s"
                )
                
                if response.status_code < 400:
                    return response
                
                self._check_non_retryable_error(response, url)
                
                if 400 <= response.status_code < 500:
                    if response.status_code not in (429, 408):
                        if self.log_http_bodies:
                            try:
                                body = response.text[:MAX_BODY_LOG_LENGTH]
                                logger.debug(f"event=http_error_body body={body!r}")
                            except Exception:
                                pass
                        return response
                
                logger.debug(
                    f"event=http_retry reason=status_{response.status_code} "
                    f"attempt={attempt + 1}/{self.max_retries}"
                )
                last_exception = requests.HTTPError(f"HTTP {response.status_code}")
                
            except (ConnectionError, Timeout) as e:
                elapsed = time.time() - start_time
                logger.debug(
                    f"event=http_retry reason=network_error error={type(e).__name__} "
                    f"attempt={attempt + 1}/{self.max_retries} elapsed={elapsed:.2f}s"
                )
                last_exception = e
            
            if attempt < self.max_retries - 1:
                delay = calculate_backoff(attempt)
                logger.debug(f"event=http_backoff delay={delay:.2f}s")
                time.sleep(delay)
        
        logger.error(
            f"event=http_retries_exhausted method={method} url={redacted_url} "
            f"attempts={self.max_retries}"
        )
        raise last_exception or Exception("Request failed after all retries")
    
    def close(self) -> None:
        """Close the session."""
        self.session.close()
