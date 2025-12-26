"""
Data client for fetching paginated temperature data.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Generator, Optional
from urllib.parse import urljoin, urlparse, parse_qs, urlencode

from avg_temp.auth import AuthClient
from avg_temp.errors import ApiError, ParseError, PaginationError
from avg_temp.http import HttpClient
from avg_temp.models import AuthResponse, DataPage, REQUEST_ID_SHORT_LENGTH

MAX_PAGES = int(os.environ.get("WEATHER_API_MAX_PAGES", "10000"))
PAGE_SIZE = int(os.environ.get("WEATHER_API_PAGE_SIZE", "30"))
MAX_REFRESH_PER_PAGE = int(os.environ.get("WEATHER_API_MAX_REFRESH_PER_PAGE", "2"))

logger = logging.getLogger(__name__)


def extract_temperature(item: Any) -> float:
    """
    Extract temperature from an item.
    
    Supports: dict with various temperature keys, or raw numbers.
    Also handles nested dicts (one level deep).
    """
    if isinstance(item, (int, float)):
        return float(item)
    
    if isinstance(item, dict):
        for key in ('temperature', 'temperature_noon_c', 'temp', 't', 'value'):
            if key in item:
                val = item[key]
                if isinstance(val, dict):
                    for nested_key in ('value', 'celsius', 'c'):
                        if nested_key in val:
                            try:
                                return float(val[nested_key])
                            except (TypeError, ValueError) as e:
                                raise ParseError(f"Cannot convert nested {key}.{nested_key}={val[nested_key]!r} to float: {e}") from e
                try:
                    return float(val)
                except (TypeError, ValueError) as e:
                    raise ParseError(f"Cannot convert {key}={val!r} to float: {e}") from e
        raise ParseError(f"No temperature field found. Available keys: {list(item.keys())}")
    
    raise ParseError(f"Unexpected item type: {type(item).__name__}")


def build_url_with_request_id(base_url: str, request_id: str, page: Optional[int] = None) -> str:
    """Build a URL with the request_id query param, optionally with page."""
    parsed = urlparse(base_url)
    query = parse_qs(parsed.query)
    query['request_id'] = [request_id]
    if page is not None:
        query['page'] = [str(page)]
    new_query = urlencode({k: v[0] for k, v in query.items()})
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{new_query}"


class DataClient:
    """Client for fetching paginated temperature data."""
    
    def __init__(
        self,
        http_client: HttpClient,
        auth_client: AuthClient,
        initial_auth: AuthResponse,
        restart_count: int = 0,
    ):
        self.http = http_client
        self.auth_client = auth_client
        self._restart_count = restart_count
        self._token = initial_auth.access_token
        self._request_id = initial_auth.request_id
        self._data_url_base = initial_auth.data_url.split('?')[0]
        self._city = initial_auth.city
    
    @property
    def city(self) -> str:
        return self._city
    
    @property
    def request_id_short(self) -> str:
        return self._request_id[:REQUEST_ID_SHORT_LENGTH] if len(self._request_id) >= REQUEST_ID_SHORT_LENGTH else self._request_id
    
    def _log_prefix(self) -> str:
        prefix = f"request_id_short={self.request_id_short}"
        if self._restart_count > 0:
            prefix += f" restart={self._restart_count}"
        return prefix
    
    def _refresh_auth(self) -> None:
        """Refresh token AND request_id together (they are coupled)."""
        logger.info(f"event=token_refresh reason=expired_or_401 {self._log_prefix()}")
        
        new_auth = self.auth_client.authenticate()
        old_city = self._city
        self._token = new_auth.access_token
        self._request_id = new_auth.request_id
        self._city = new_auth.city
        
        if old_city != self._city:
            logger.warning(f"event=city_changed_on_refresh old_city={old_city} new_city={self._city}")
    
    def _fetch_page(self, url: str, refresh_attempts: int = 0) -> dict:
        """Fetch a data page with token+request_id refresh on 401/403. Uses POST only."""
        headers = {"Authorization": f"Bearer {self._token}"}
        response = self.http.request_with_retry("POST", url, headers=headers)
        
        if response.status_code in (401, 403):
            if refresh_attempts >= MAX_REFRESH_PER_PAGE:
                logger.error(f"event=refresh_attempts_exhausted attempts={refresh_attempts} {self._log_prefix()}")
                raise ApiError(f"Token refresh exhausted after {refresh_attempts} attempts", response.status_code)
            
            self._refresh_auth()
            parsed = urlparse(url)
            query = parse_qs(parsed.query)
            page_num = query.get('page', [None])[0]
            new_url = build_url_with_request_id(
                self._data_url_base, 
                self._request_id,
                int(page_num) if page_num else None
            )
            return self._fetch_page(new_url, refresh_attempts + 1)
        
        if response.status_code >= 400:
            raise ApiError(f"Data fetch failed: HTTP {response.status_code}", response.status_code)
        
        try:
            return response.json()
        except Exception as e:
            raise ParseError(f"Failed to parse data response as JSON: {e}") from e
    
    def _parse_data_page(self, data: Any, base_url: str) -> DataPage:
        """Parse a data page response into DataPage object. Handles both dict and list responses."""
        if isinstance(data, list):
            return DataPage(items=data)
        
        if not isinstance(data, dict):
            raise ParseError(f"Unexpected response type: {type(data).__name__}")
        
        items = data.get('items', data.get('data', data.get('results', [])))
        if not isinstance(items, list):
            items = []
        
        next_url = data.get('next') or data.get('next_url')
        if next_url and not next_url.startswith(('http://', 'https://')):
            next_url = urljoin(base_url, next_url)
        
        return DataPage(
            items=items,
            next_url=next_url,
            page=data.get('page'),
            total_pages=data.get('total_pages') or data.get('totalPages'),
            has_more=data.get('has_more') or data.get('hasMore'),
            cursor=data.get('cursor') or data.get('next_cursor'),
        )
    
    def _get_next_url(self, current_url: str, page: DataPage) -> Optional[str]:
        """
        Determine the next URL to fetch, or None if done.
        
        Strategies: 1) explicit next_url, 2) page/total_pages, 3) has_more+cursor,
        4) fallback: items < PAGE_SIZE means last page.
        """
        if page.next_url:
            return page.next_url
        
        if page.page is not None and page.total_pages is not None:
            if page.page < page.total_pages:
                return build_url_with_request_id(self._data_url_base, self._request_id, page.page + 1)
            return None
        
        if page.has_more is not None:
            if page.has_more:
                if page.cursor:
                    parsed = urlparse(current_url)
                    query = parse_qs(parsed.query)
                    query['cursor'] = [page.cursor]
                    query['request_id'] = [self._request_id]
                    new_query = urlencode({k: v[0] for k, v in query.items()})
                    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{new_query}"
                raise PaginationError("has_more=True but no cursor or next_url provided")
            return None
        
        items_count = len(page.items)
        if items_count == 0:
            logger.debug(f"event=pagination_fallback reason=items_empty items=0 {self._log_prefix()}")
            return None
        
        if items_count < PAGE_SIZE:
            logger.debug(f"event=pagination_fallback reason=items_lt_page_size items={items_count} page_size={PAGE_SIZE} {self._log_prefix()}")
            return None
        
        # items_count == PAGE_SIZE but no pagination signals - stop to prevent infinite loops.
        # The API always provides page/total_pages, so this is defensive coding.
        logger.warning(f"event=pagination_uncertain items={items_count} no_explicit_signals=true {self._log_prefix()}")
        return None
    
    def iter_temperatures(self) -> Generator[float, None, None]:
        """
        Generator that yields all temperatures from paginated data.
        
        NonRetryablePageError from HttpClient bubbles up for session restart handling.
        """
        visited_urls: set[str] = set()
        current_url: Optional[str] = build_url_with_request_id(self._data_url_base, self._request_id)
        page_count = 0
        
        while current_url:
            if current_url in visited_urls:
                logger.warning(f"event=url_already_visited stopping=true {self._log_prefix()}")
                break
            
            if page_count >= MAX_PAGES:
                logger.warning(f"event=max_pages_reached max_pages={MAX_PAGES} {self._log_prefix()}")
                break
            
            visited_urls.add(current_url)
            page_count += 1
            
            logger.info(f"event=page_fetch page={page_count} {self._log_prefix()}")
            
            data = self._fetch_page(current_url)
            page = self._parse_data_page(data, current_url)
            
            items_count = len(page.items)
            next_info = f"next_url={'yes' if page.next_url else 'no'}"
            if page.page is not None:
                next_info += f" page={page.page}/{page.total_pages}"
            
            logger.debug(f"event=page_parsed items={items_count} {next_info} {self._log_prefix()}")
            
            for item in page.items:
                yield extract_temperature(item)
            
            current_url = self._get_next_url(current_url, page)
        
        logger.info(f"event=pagination_complete pages={page_count} {self._log_prefix()}")
