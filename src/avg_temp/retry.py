"""
Retry utilities with exponential backoff.
"""

import os
import random

BACKOFF_BASE = float(os.environ.get("WEATHER_API_BACKOFF_BASE", "0.3"))
BACKOFF_CAP = float(os.environ.get("WEATHER_API_BACKOFF_CAP", "4.0"))


def calculate_backoff(
    attempt: int,
    base: float = BACKOFF_BASE,
    cap: float = BACKOFF_CAP,
) -> float:
    """
    Calculate exponential backoff with jitter.
    
    Args:
        attempt: Zero-based attempt number
        base: Base delay in seconds
        cap: Maximum delay cap in seconds
        
    Returns:
        Delay in seconds with random jitter
    """
    delay = min(base * (2 ** attempt), cap)
    jitter = random.uniform(0, delay * 0.5)
    return delay + jitter

