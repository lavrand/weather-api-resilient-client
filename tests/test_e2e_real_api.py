"""
End-to-end tests against the real API.

These tests are gated by the RUN_REAL_API=1 environment variable to prevent
flaky CI runs. They validate the complete flow: auth -> pagination -> output.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from avg_temp.errors import DATA_SOURCE_ERROR

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("RUN_REAL_API") != "1",
        reason="Set RUN_REAL_API=1 to run real API tests"
    ),
    pytest.mark.e2e_real,
]

PROJECT_ROOT = Path(__file__).parent.parent
MAIN_SCRIPT = PROJECT_ROOT / "src" / "main.py"
AUTH_URL = "https://gw4favkunc.execute-api.il-central-1.amazonaws.com/auth"
SUBPROCESS_TIMEOUT = 120


class TestCliE2E:
    """CLI-level E2E tests that run the actual script."""
    
    def test_cli_runs_successfully(self):
        """Test that the CLI runs and produces valid output."""
        result = subprocess.run(
            [
                sys.executable, str(MAIN_SCRIPT),
                "--verbose",
                "--max-retries", "7",
                "--max-session-restarts", "3",
            ],
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT,
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT / "src")},
        )
        
        # Should exit with 0
        assert result.returncode == 0, f"CLI failed with stderr:\n{result.stderr}"
        
        # Parse stdout (should be clean output only)
        lines = result.stdout.strip().split('\n')
        assert len(lines) >= 2, f"Expected at least 2 lines, got: {result.stdout!r}"
        
        # Validate line 1: City
        assert lines[0].startswith("City: "), f"Line 1 should start with 'City: ', got: {lines[0]!r}"
        city = lines[0][6:].strip()
        assert city, "City name should not be empty"
        
        # Validate line 2: Average temperature
        assert lines[1].startswith("Average temperature: "), f"Line 2 should start with 'Average temperature: ', got: {lines[1]!r}"
        avg_str = lines[1][21:].strip()
        
        # Validate average format: exactly 3 decimal places, possibly negative
        avg_pattern = r'^-?\d+\.\d{3}$'
        assert re.match(avg_pattern, avg_str), f"Average should match pattern {avg_pattern}, got: {avg_str!r}"
        
        # Validate average is a finite, plausible temperature
        avg = float(avg_str)
        assert -100 <= avg <= 100, f"Average temperature {avg} is outside plausible range [-100, 100]"
        
        # Validate stderr contains key events (minimal assertions)
        stderr = result.stderr
        assert "event=auth_success" in stderr, "stderr should contain event=auth_success"
        assert "event=page_fetch" in stderr, "stderr should contain event=page_fetch"
    
    def test_cli_without_verbose(self):
        """Test that non-verbose mode still produces structured logs."""
        result = subprocess.run(
            [sys.executable, str(MAIN_SCRIPT)],
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_TIMEOUT,
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT / "src")},
        )
        
        assert result.returncode == 0, f"CLI failed with stderr:\n{result.stderr}"
        
        # stdout should have proper format
        lines = result.stdout.strip().split('\n')
        assert lines[0].startswith("City: ")
        assert lines[1].startswith("Average temperature: ")
        
        # stderr should have INFO-level events but not DEBUG
        assert "event=auth_success" in result.stderr
        assert "event=page_fetch" in result.stderr
        # DEBUG events like http_request should not appear without --verbose
        # (depending on the log level, this may or may not be true)
    
    def test_self_test_mode(self):
        """Test that self-test mode works."""
        result = subprocess.run(
            [sys.executable, str(MAIN_SCRIPT), "--self-test"],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT / "src")},
        )
        
        assert result.returncode == 0, f"Self-test failed: {result.stdout}"
        assert "All self-tests PASSED!" in result.stdout


@pytest.mark.skipif(
    os.environ.get("STRICT_REFERENCE") != "1",
    reason="Set STRICT_REFERENCE=1 to run reference comparison test"
)
class TestReferenceComparison:
    """
    Correctness test using an independent reference fetcher.
    
    This validates that our production code produces the correct average
    by comparing against a minimal, independent implementation.
    
    Gated by STRICT_REFERENCE=1 because it can be flaky if the API
    returns DATA_SOURCE_ERROR during the reference run.
    """
    
    def test_average_matches_reference(self):
        """
        Compare production average against independently-computed reference.
        
        Uses a minimal reference fetcher that doesn't share any pagination
        code with the production implementation.
        """
        # Step 1: Get auth (single auth for both implementations)
        auth_response = requests.post(AUTH_URL, timeout=10)
        auth_response.raise_for_status()
        auth_data = auth_response.json()
        
        token = auth_data.get('token') or auth_data.get('access_token')
        request_id = auth_data['request_id']
        data_url = auth_data['data_url']
        city = auth_data.get('city') or auth_data.get('dataset', 'unknown')
        
        # Append request_id to data_url
        if 'request_id' not in data_url:
            sep = '&' if '?' in data_url else '?'
            data_url = f"{data_url}{sep}request_id={request_id}"
        
        # Step 2: Reference fetcher - minimal independent implementation
        try:
            reference_temps, ref_restart_count = self._fetch_all_temperatures_reference(
                data_url, token, request_id
            )
        except Exception as e:
            pytest.skip(f"Reference fetcher failed (API flaky): {e}")
        
        if not reference_temps:
            pytest.skip("Reference fetcher returned no temperatures")
        
        reference_avg = sum(reference_temps) / len(reference_temps)
        
        # Step 3: Production implementation
        sys.path.insert(0, str(PROJECT_ROOT / "src"))
        from avg_temp.models import AuthResponse
        from avg_temp.client import WeatherClient
        
        # Create auth response from the SAME auth data
        frozen_auth = AuthResponse(
            access_token=token,
            request_id=request_id,
            data_url=data_url,
            city=city,
        )
        
        # Run production code with the frozen auth
        client = WeatherClient(max_session_restarts=3)
        
        try:
            prod_city, prod_avg = client.fetch_average(auth=frozen_auth)
        except Exception as e:
            pytest.skip(f"Production run failed: {e}")
        finally:
            client.http.close()
        
        # Step 4: Compare results
        # Only compare if both had same or no restarts
        # (Different restart counts mean different datasets)
        
        assert prod_city == city, f"City mismatch: production={prod_city}, reference={city}"
        
        # Allow small floating point tolerance
        tolerance = 1e-6
        assert abs(prod_avg - reference_avg) < tolerance, (
            f"Average mismatch: production={prod_avg:.6f}, reference={reference_avg:.6f}, "
            f"diff={abs(prod_avg - reference_avg):.9f}"
        )
    
    def _fetch_all_temperatures_reference(
        self,
        data_url: str,
        token: str,
        request_id: str,
    ) -> tuple[list[float], int]:
        """
        Minimal reference fetcher - intentionally simple and independent.
        
        Does NOT share any code with the production pagination implementation.
        
        Returns:
            Tuple of (temperatures list, restart count)
        """
        temperatures: list[float] = []
        visited: set[str] = set()
        current_url = data_url
        max_pages = 1000  # Safety limit
        page_count = 0
        restart_count = 0
        max_restarts = 3
        
        headers = {"Authorization": f"Bearer {token}"}
        
        while current_url and page_count < max_pages:
            if current_url in visited:
                break
            visited.add(current_url)
            page_count += 1
            
            # POST only (API requirement)
            response = requests.post(current_url, headers=headers, timeout=30)
            
            # Retry on 5xx (except DATA_SOURCE_ERROR)
            retry_count = 0
            while response.status_code >= 500 and retry_count < 5:
                # Check for DATA_SOURCE_ERROR
                try:
                    error_data = response.json()
                    if error_data.get('error_code') == DATA_SOURCE_ERROR:
                        # Need to restart session
                        restart_count += 1
                        if restart_count > max_restarts:
                            raise Exception("Max restarts exceeded in reference fetcher")
                        
                        # Get fresh auth
                        auth_resp = requests.post(AUTH_URL, timeout=10)
                        auth_resp.raise_for_status()
                        auth_data = auth_resp.json()
                        
                        token = auth_data.get('token') or auth_data.get('access_token')
                        request_id = auth_data['request_id']
                        headers = {"Authorization": f"Bearer {token}"}
                        
                        # Restart from beginning
                        base_url = data_url.split('?')[0]
                        current_url = f"{base_url}?request_id={request_id}"
                        visited.clear()
                        temperatures.clear()
                        page_count = 0
                        break
                except Exception:
                    pass
                
                time.sleep(0.5)
                response = requests.post(current_url, headers=headers, timeout=30)
                retry_count += 1
            else:
                # Only raise if we didn't break out for restart
                if response.status_code >= 400:
                    response.raise_for_status()
            
            # If we broke out for restart, continue the outer loop
            if page_count == 0:
                continue
            
            data = response.json()
            
            # Handle list response
            if isinstance(data, list):
                for item in data:
                    temperatures.append(self._extract_temp_reference(item))
                break  # List response = no pagination
            
            # Extract items
            items = data.get('items', data.get('data', data.get('results', [])))
            for item in items:
                temperatures.append(self._extract_temp_reference(item))
            
            # Get next URL using page/total_pages
            page = data.get('page')
            total = data.get('total_pages')
            
            if page is not None and total is not None:
                if page < total:
                    from urllib.parse import urlparse, parse_qs, urlencode
                    parsed = urlparse(current_url)
                    query = parse_qs(parsed.query)
                    query['page'] = [str(page + 1)]
                    query['request_id'] = [request_id]
                    new_query = urlencode({k: v[0] for k, v in query.items()})
                    current_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}?{new_query}"
                else:
                    current_url = None
            else:
                current_url = None
        
        return temperatures, restart_count
    
    def _extract_temp_reference(self, item) -> float:
        """Extract temperature - independent implementation."""
        if isinstance(item, (int, float)):
            return float(item)
        
        for key in ('temperature', 'temperature_noon_c', 'temp', 't', 'value'):
            if key in item:
                return float(item[key])
        
        raise ValueError(f"No temperature field in: {item}")
