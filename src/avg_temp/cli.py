"""
Command-line interface for the weather API client.
"""

from __future__ import annotations

import argparse
import logging
import sys

from avg_temp.auth import AUTH_URL
from avg_temp.client import WeatherClient, format_output, DEFAULT_MAX_SESSION_RESTARTS
from avg_temp.http import DEFAULT_MAX_RETRIES, DEFAULT_CONNECT_TIMEOUT, DEFAULT_READ_TIMEOUT
from avg_temp.retry import calculate_backoff, BACKOFF_BASE, BACKOFF_CAP


def setup_logging(verbose: bool = False) -> None:
    """Configure logging. Logs go to stderr so stdout remains clean."""
    level = logging.DEBUG if verbose else logging.INFO
    
    formatter = logging.Formatter(fmt='%(message)s', datefmt='%Y-%m-%d %H:%M:%S')
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(formatter)
    handler.setLevel(level)
    
    root_logger = logging.getLogger('avg_temp')
    root_logger.setLevel(level)
    root_logger.addHandler(handler)
    root_logger.propagate = False


def run_self_test() -> bool:
    """Run internal validation checks."""
    from avg_temp.data import extract_temperature
    from avg_temp.client import compute_average
    
    passed = True
    
    print("Running self-tests...")
    
    print("  [1] Testing backoff calculation...")
    for attempt in range(5):
        delay = calculate_backoff(attempt)
        expected_base = min(BACKOFF_BASE * (2 ** attempt), BACKOFF_CAP)
        if not (expected_base <= delay <= expected_base * 1.5):
            print(f"      FAIL: attempt {attempt} -> {delay:.3f}s (expected {expected_base:.3f}-{expected_base * 1.5:.3f}s)")
            passed = False
        else:
            print(f"      OK: attempt {attempt} -> {delay:.3f}s")
    
    print("  [2] Testing output formatting...")
    result = format_output("venice", 20.17456)
    expected = "City: venice\nAverage temperature: 20.175"
    if result != expected:
        print(f"      FAIL: got '{result}', expected '{expected}'")
        passed = False
    else:
        print("      OK: formatting rounds to 3 decimals")
    
    print("  [3] Testing average computation...")
    avg = compute_average([10.0, 20.0, 30.0])
    if abs(avg - 20.0) > 0.0001:
        print(f"      FAIL: average of [10, 20, 30] = {avg}, expected 20.0")
        passed = False
    else:
        print("      OK: average computation correct")
    
    avg_empty = compute_average([])
    if avg_empty != 0.0:
        print(f"      FAIL: average of [] = {avg_empty}, expected 0.0")
        passed = False
    else:
        print("      OK: empty list returns 0.0")
    
    print("  [4] Testing temperature extraction...")
    test_cases = [
        (25.5, 25.5),
        ({"temperature": 30.0}, 30.0),
        ({"temperature_noon_c": 22.5}, 22.5),
        ({"temp": 15.0}, 15.0),
        ({"t": 10.0}, 10.0),
    ]
    for item, expected in test_cases:
        result = extract_temperature(item)
        if abs(result - expected) > 0.0001:
            print(f"      FAIL: extract_temperature({item}) = {result}, expected {expected}")
            passed = False
    print("      OK: temperature extraction works for all formats")
    
    print()
    if passed:
        print("All self-tests PASSED!")
    else:
        print("Some self-tests FAILED!")
    
    return passed


def parse_args(args: list[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Fetch weather data and compute average temperature.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")
    parser.add_argument("--auth-url", default=AUTH_URL, help="Authentication endpoint URL")
    parser.add_argument("--max-retries", type=int, default=DEFAULT_MAX_RETRIES, help="Maximum retry attempts")
    parser.add_argument("--connect-timeout", type=int, default=DEFAULT_CONNECT_TIMEOUT, help="Connection timeout (seconds)")
    parser.add_argument("--read-timeout", type=int, default=DEFAULT_READ_TIMEOUT, help="Read timeout (seconds)")
    parser.add_argument("--max-session-restarts", type=int, default=DEFAULT_MAX_SESSION_RESTARTS, help="Maximum session restarts")
    parser.add_argument("--log-http-bodies", action="store_true", help="Log error response bodies")
    parser.add_argument("--self-test", action="store_true", help="Run internal validation checks and exit")
    return parser.parse_args(args)


def main(args: list[str] | None = None) -> int:
    """Main entry point."""
    parsed = parse_args(args)
    setup_logging(verbose=parsed.verbose)
    
    if parsed.self_test:
        return 0 if run_self_test() else 1
    
    client = WeatherClient(
        auth_url=parsed.auth_url,
        max_retries=parsed.max_retries,
        connect_timeout=parsed.connect_timeout,
        read_timeout=parsed.read_timeout,
        max_session_restarts=parsed.max_session_restarts,
        log_http_bodies=parsed.log_http_bodies,
    )
    return client.run()


if __name__ == "__main__":
    sys.exit(main())
