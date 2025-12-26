"""
Main orchestrator client for the weather API.
"""

from __future__ import annotations

import logging
import sys
from typing import Optional

from avg_temp.auth import AuthClient, AUTH_URL
from avg_temp.data import DataClient
from avg_temp.errors import NonRetryablePageError, SessionRestartError
from avg_temp.http import HttpClient, DEFAULT_MAX_RETRIES, DEFAULT_CONNECT_TIMEOUT, DEFAULT_READ_TIMEOUT
from avg_temp.models import AuthResponse

DEFAULT_MAX_SESSION_RESTARTS = 3

logger = logging.getLogger(__name__)


def compute_average(temperatures: list[float]) -> float:
    """Compute average temperature. Returns 0.0 for empty list."""
    if not temperatures:
        return 0.0
    return sum(temperatures) / len(temperatures)


def format_output(city: str, average: float) -> str:
    """Format the final output string with exactly 3 decimal places."""
    return f"City: {city}\nAverage temperature: {average:.3f}"


class WeatherClient:
    """
    Main orchestrator for fetching weather data and computing averages.
    
    Coordinates authentication, data fetching, average computation,
    and session restarts on non-retryable errors.
    """
    
    def __init__(
        self,
        auth_url: str = AUTH_URL,
        max_retries: int = DEFAULT_MAX_RETRIES,
        connect_timeout: int = DEFAULT_CONNECT_TIMEOUT,
        read_timeout: int = DEFAULT_READ_TIMEOUT,
        max_session_restarts: int = DEFAULT_MAX_SESSION_RESTARTS,
        log_http_bodies: bool = False,
    ):
        self.auth_url = auth_url
        self.max_session_restarts = max_session_restarts
        
        self.http = HttpClient(
            max_retries=max_retries,
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            log_http_bodies=log_http_bodies,
        )
        
        self.auth_client = AuthClient(
            http_client=self.http,
            auth_url=auth_url,
        )
    
    def authenticate(self) -> AuthResponse:
        """Authenticate with the API."""
        return self.auth_client.authenticate()
    
    def fetch_average(self, auth: Optional[AuthResponse] = None) -> tuple[str, float]:
        """
        Fetch all temperatures and compute the average.
        
        Handles NonRetryablePageError by restarting the session with fresh auth.
        """
        restart_count = 0
        
        while True:
            if auth is None:
                auth = self.authenticate()
            
            try:
                data_client = DataClient(
                    http_client=self.http,
                    auth_client=self.auth_client,
                    initial_auth=auth,
                    restart_count=restart_count,
                )
                
                total = 0.0
                count = 0
                
                for temp in data_client.iter_temperatures():
                    total += temp
                    count += 1
                
                logger.info(
                    f"event=fetch_complete city={data_client.city} "
                    f"temperatures={count} restart={restart_count}"
                )
                
                average = total / count if count > 0 else 0.0
                return data_client.city, average
                
            except NonRetryablePageError as e:
                restart_count += 1
                old_city = auth.city if auth else 'unknown'
                
                logger.warning(
                    f"event=session_restart reason=data_source_error "
                    f"error_code={e.error_code} restart={restart_count} "
                    f"max_restarts={self.max_session_restarts} old_city={old_city}"
                )
                
                if restart_count > self.max_session_restarts:
                    logger.error(
                        f"event=session_restart_exceeded "
                        f"restarts={restart_count} max={self.max_session_restarts}"
                    )
                    raise SessionRestartError(
                        f"Max session restarts ({self.max_session_restarts}) exceeded",
                        restart_count=restart_count,
                        max_restarts=self.max_session_restarts,
                    ) from e
                
                auth = None
    
    def run(self) -> int:
        """Main execution flow. Returns exit code: 0 for success, 1 for failure."""
        try:
            city, average = self.fetch_average()
            print(format_output(city, average))
            return 0
            
        except SessionRestartError as e:
            logger.error(f"event=run_failed error={e}")
            print(f"Error: {e}", file=sys.stderr)
            return 1
            
        except Exception as e:
            logger.error(f"event=run_failed error={e}", exc_info=True)
            print(f"Error: {e}", file=sys.stderr)
            return 1
        finally:
            self.http.close()
