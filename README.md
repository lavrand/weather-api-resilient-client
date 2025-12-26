# Weather API Resilient Client

A robust Python CLI application for fetching and aggregating paginated weather data from a flaky API. Built with resilience patterns including exponential backoff, automatic token refresh, and session restart on non-recoverable errors.

## Features

- **Automatic retry with exponential backoff** — Handles transient failures (5xx, timeouts, connection errors)
- **Token refresh** — Automatically re-authenticates on 401/403 without losing pagination progress
- **Session restart** — Recovers from `DATA_SOURCE_ERROR` by starting fresh with new credentials
- **Structured logging** — Machine-parseable `event=... key=value` format with redacted secrets
- **Comprehensive testing** — E2E tests, reference comparison, and stress tests (1000 parallel runs)

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                           CLI Layer                              │
│  cli.py — Argument parsing, logging setup, entrypoint           │
└─────────────────────────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────┐
│                      Orchestration Layer                         │
│  client.py — WeatherClient coordinates auth, data, restarts     │
│  • Catches NonRetryablePageError → triggers session restart     │
│  • Streams temperatures → computes running average              │
│  • Caps restarts with --max-session-restarts                    │
└─────────────────────────────────────────────────────────────────┘
                                 │
              ┌──────────────────┴──────────────────┐
              ▼                                      ▼
┌─────────────────────────────┐    ┌─────────────────────────────┐
│       Auth Layer            │    │        Data Layer           │
│  auth.py — AuthClient       │    │  data.py — DataClient       │
│  • POST /auth               │    │  • POST /data with token    │
│  • Parse token, request_id  │    │  • Pagination strategies    │
│  • Infer city from response │    │  • Token refresh on 401     │
└─────────────────────────────┘    │  • Temperature extraction   │
                                   └─────────────────────────────┘
                                                 │
                                                 ▼
┌─────────────────────────────────────────────────────────────────┐
│                        HTTP Layer                                │
│  http.py — HttpClient with retry logic                          │
│  • Exponential backoff with jitter (0.3s base, 4s cap)          │
│  • Retries: ConnectionError, Timeout, 5xx, 429, 408             │
│  • Detects DATA_SOURCE_ERROR → raises NonRetryablePageError     │
│  • Redacts Authorization headers in logs                        │
└─────────────────────────────────────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────┐
│                      Foundation Layer                            │
│  models.py — AuthResponse, DataPage dataclasses                 │
│  errors.py — Exception hierarchy (AuthError, ApiError, etc.)   │
│  retry.py  — calculate_backoff() utility                        │
└─────────────────────────────────────────────────────────────────┘
```

### Request Flow

```
1. CLI starts → WeatherClient.run()
2. AuthClient.authenticate() → POST /auth → get token + request_id + data_url
3. DataClient.iter_temperatures() → streams pages:
   ├── POST /data?request_id=... with Bearer token
   ├── On 401/403: refresh token+request_id, retry same page
   ├── On DATA_SOURCE_ERROR: raise NonRetryablePageError
   └── Yield temperatures until pagination complete
4. WeatherClient catches NonRetryablePageError:
   └── Re-authenticate, reset state, restart from page 1
5. Compute average, print "City: X\nAverage temperature: Y.YYY"
```

### Error Handling Strategy

| Error Type | Layer | Action |
|------------|-------|--------|
| Network timeout / 5xx | HttpClient | Retry with exponential backoff (max 7 attempts) |
| 401 / 403 | DataClient | Refresh token+request_id, retry same page |
| `DATA_SOURCE_ERROR` | HttpClient → WeatherClient | Session restart (new auth, page 1) |
| Max restarts exceeded | WeatherClient | Fail with `SessionRestartError` |

## Installation

```bash
# Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install with dev dependencies
pip install -e ".[dev]"
```

## Usage

```bash
# Basic run
python src/main.py

# With verbose logging (shows all HTTP requests)
python src/main.py --verbose

# Run self-tests (no network)
python src/main.py --self-test

# All options
python src/main.py --help
```

### Environment Variables

```bash
export WEATHER_API_AUTH_URL="https://your-custom-endpoint.com/auth"
export WEATHER_API_MAX_RETRIES=7
export WEATHER_API_CONNECT_TIMEOUT=3
export WEATHER_API_READ_TIMEOUT=10
export WEATHER_API_MAX_PAGES=10000
export WEATHER_API_PAGE_SIZE=30
export WEATHER_API_MAX_REFRESH_PER_PAGE=2
```

| Variable | Default | Description |
|----------|---------|-------------|
| `WEATHER_API_AUTH_URL` | AWS endpoint | Authentication endpoint URL |
| `WEATHER_API_MAX_RETRIES` | 7 | Max retry attempts per HTTP request |
| `WEATHER_API_CONNECT_TIMEOUT` | 3 | Connection timeout in seconds |
| `WEATHER_API_READ_TIMEOUT` | 10 | Read timeout in seconds |
| `WEATHER_API_MAX_PAGES` | 10000 | Safety limit for max pages to fetch |
| `WEATHER_API_PAGE_SIZE` | 30 | Expected items per page |
| `WEATHER_API_MAX_REFRESH_PER_PAGE` | 2 | Max token refresh attempts per page |
| `WEATHER_API_REQUEST_ID_SHORT_LENGTH` | 8 | Length of request_id shown in logs |
| `WEATHER_API_BACKOFF_BASE` | 0.3 | Base delay for exponential backoff (seconds) |
| `WEATHER_API_BACKOFF_CAP` | 4.0 | Maximum backoff delay cap (seconds) |

### CLI Options

| Flag | Default | Description |
|------|---------|-------------|
| `--verbose`, `-v` | off | Enable DEBUG logging |
| `--auth-url` | `$WEATHER_API_AUTH_URL` | Authentication URL (overrides env var) |
| `--max-retries` | 7 | Max retry attempts per request |
| `--connect-timeout` | 3 | Connection timeout (seconds) |
| `--read-timeout` | 10 | Read timeout (seconds) |
| `--max-session-restarts` | 3 | Max full session restarts |
| `--log-http-bodies` | off | Log error response bodies |
| `--self-test` | off | Run internal validation |

## Testing

```bash
# Run unit tests (skips real API tests)
pytest

# Run real API E2E tests
RUN_REAL_API=1 pytest -m e2e_real -v

# Run strict reference comparison test
RUN_REAL_API=1 STRICT_REFERENCE=1 pytest -m e2e_real -v

# Run stress test (1000 runs, 10 parallel, 1 hour max)
RUN_STRESS_TEST=1 pytest -m stress -v -s

# Customize stress test
STRESS_RUNS=100 STRESS_PARALLEL=5 RUN_STRESS_TEST=1 pytest -m stress -v -s
```

### Stress Test Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `STRESS_RUNS` | 1000 | Total number of runs |
| `STRESS_PARALLEL` | 10 | Max concurrent runs |
| `STRESS_DURATION` | 3600 | Max duration (seconds) |
| `STRESS_TIMEOUT` | 180 | Timeout per run (seconds) |

### Example Stress Test Output

```
============================================================
STRESS TEST RESULTS
============================================================
Total runs:      100
Successful:      100
Failed:          0
Success rate:    100.0%
Avg duration:    1.82s
Total restarts:  111
Total time:      19.4s

Cities seen:
  new_york_city: 100
============================================================

✅ Stress test passed: 100.0% success rate
```

**Rapid sequential test output:**
```
  [01] ✓ mumbai: 17.91 (restarts=2) (1.7s)
  [02] ✓ mumbai: 17.91 (0.8s)
  [03] ✓ mumbai: 17.91 (restarts=5) (3.4s)
  ...
  [50] ✓ nairobi: 18.058 (restarts=1) (1.0s)

Success rate: 100.0%
Total restarts: 50
```

**Reliability validation:** 10 consecutive stress test runs (1,000 total API calls) all achieved 100% success rate.

## Project Structure

```
src/
  main.py              # Entrypoint (sys.exit(main()))
  avg_temp/            # Main package
    __init__.py        # Package exports
    cli.py             # CLI argument parsing, logging setup
    client.py          # WeatherClient orchestrator
    auth.py            # AuthClient for /auth endpoint
    data.py            # DataClient for paginated /data endpoint
    http.py            # HttpClient with retry logic
    models.py          # AuthResponse, DataPage dataclasses
    errors.py          # Custom exception hierarchy
    retry.py           # Exponential backoff utility

tests/
  test_e2e_real_api.py # Real API E2E tests (gated)
  test_stress.py       # Stress tests (parallel, long-running)
```

## API Behavior Notes

This client was built to handle a deliberately flaky API with these characteristics:

- **POST-only data endpoint**: GET requests return 404
- **Token + request_id coupling**: Both must be refreshed together
- **Short-lived tokens**: ~60 second validity
- **DATA_SOURCE_ERROR**: Random 500 errors with message "Do not retry this page" require full session restart
- **Pagination via page/total_pages**: 30 items per page

## Debugging

```bash
# Verbose mode shows every HTTP request and decision
python src/main.py --verbose

# Example log output (stderr):
# event=auth_success city=tokyo request_id_short=eyJjaXR5 expires_at=2025-12-26T17:00:00+00:00
# event=page_fetch page=1 request_id_short=eyJjaXR5
# event=http_request method=POST url=.../data?... attempt=1/7
# event=http_response method=POST url=.../data?... status=200 elapsed=0.05s
# event=page_parsed items=30 next_url=no page=1/13 request_id_short=eyJjaXR5
# event=non_retryable_error status=500 error_code=DATA_SOURCE_ERROR message="Do not retry"
# event=session_restart reason=data_source_error restart=1 max_restarts=3
# event=auth_success city=dubai request_id_short=bXlOZXdJ ...
# event=pagination_complete pages=13 request_id_short=bXlOZXdJ
# event=fetch_complete city=dubai temperatures=366 restart=1
```

## License

MIT
