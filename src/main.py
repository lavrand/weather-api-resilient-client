#!/usr/bin/env python3
"""
Weather API Client - Fetches paginated weather data and computes average temperature.

This is the main entrypoint. All logic lives in the avg_temp module.
"""

import sys
from avg_temp.cli import main

if __name__ == "__main__":
    sys.exit(main())
