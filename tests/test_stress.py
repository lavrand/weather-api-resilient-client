"""
Stress tests for the weather API client.

Runs many parallel requests over an extended period to validate:
- Retry logic under load
- Session restart handling
- Token refresh reliability
- Overall stability

Gated by RUN_STRESS_TEST=1 to avoid running in CI.
"""

from __future__ import annotations

import concurrent.futures
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pytest

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("RUN_STRESS_TEST") != "1",
        reason="Set RUN_STRESS_TEST=1 to run stress tests"
    ),
    pytest.mark.stress,
]

PROJECT_ROOT = Path(__file__).parent.parent
MAIN_SCRIPT = PROJECT_ROOT / "src" / "main.py"

NUM_STRESS_RUNS = int(os.environ.get("STRESS_RUNS", "1000"))
MAX_DURATION_SECONDS = int(os.environ.get("STRESS_DURATION", "3600"))
MAX_PARALLEL = int(os.environ.get("STRESS_PARALLEL", "10"))
TIMEOUT_PER_RUN = int(os.environ.get("STRESS_TIMEOUT", "180"))
MAX_ERROR_MESSAGE_LENGTH = 200


@dataclass
class RunResult:
    """Result of a single CLI run."""
    run_id: int
    success: bool
    city: Optional[str] = None
    average: Optional[float] = None
    duration: float = 0.0
    error: Optional[str] = None
    exit_code: int = -1
    restarts: int = 0


@dataclass
class StressStats:
    """Aggregate statistics from stress test."""
    total_runs: int = 0
    successful: int = 0
    failed: int = 0
    cities: dict[str, int] = field(default_factory=dict)
    total_duration: float = 0.0
    total_restarts: int = 0
    errors: list[str] = field(default_factory=list)
    
    @property
    def success_rate(self) -> float:
        if self.total_runs == 0:
            return 0.0
        return self.successful / self.total_runs * 100
    
    @property
    def avg_duration(self) -> float:
        if self.successful == 0:
            return 0.0
        return self.total_duration / self.successful
    
    def add_result(self, result: RunResult) -> None:
        self.total_runs += 1
        if result.success:
            self.successful += 1
            self.total_duration += result.duration
            self.total_restarts += result.restarts
            if result.city:
                self.cities[result.city] = self.cities.get(result.city, 0) + 1
        else:
            self.failed += 1
            if result.error:
                self.errors.append(f"Run {result.run_id}: {result.error}")


def run_cli(run_id: int) -> RunResult:
    """Run the CLI once and return the result."""
    start_time = time.time()
    
    try:
        result = subprocess.run(
            [
                sys.executable, str(MAIN_SCRIPT),
                "--max-retries", "10",
                "--max-session-restarts", "10",
            ],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_PER_RUN,
            cwd=str(PROJECT_ROOT),
            env={**os.environ, "PYTHONPATH": str(PROJECT_ROOT / "src")},
        )
        
        duration = time.time() - start_time
        
        if result.returncode != 0:
            return RunResult(
                run_id=run_id,
                success=False,
                duration=duration,
                error=f"Exit code {result.returncode}: {result.stderr[:MAX_ERROR_MESSAGE_LENGTH]}",
                exit_code=result.returncode,
            )
        
        # Parse output
        lines = result.stdout.strip().split('\n')
        if len(lines) < 2:
            return RunResult(
                run_id=run_id,
                success=False,
                duration=duration,
                error=f"Invalid output: {result.stdout[:MAX_ERROR_MESSAGE_LENGTH]}",
                exit_code=result.returncode,
            )
        
        # Extract city
        if not lines[0].startswith("City: "):
            return RunResult(
                run_id=run_id,
                success=False,
                duration=duration,
                error=f"Invalid city line: {lines[0]}",
                exit_code=result.returncode,
            )
        city = lines[0][6:].strip()
        
        # Extract average
        if not lines[1].startswith("Average temperature: "):
            return RunResult(
                run_id=run_id,
                success=False,
                duration=duration,
                error=f"Invalid average line: {lines[1]}",
                exit_code=result.returncode,
            )
        avg_str = lines[1][21:].strip()
        
        # Validate format
        if not re.match(r'^-?\d+\.\d{3}$', avg_str):
            return RunResult(
                run_id=run_id,
                success=False,
                duration=duration,
                error=f"Invalid average format: {avg_str}",
                exit_code=result.returncode,
            )
        
        average = float(avg_str)
        
        # Validate plausible range
        if not -100 <= average <= 100:
            return RunResult(
                run_id=run_id,
                success=False,
                duration=duration,
                error=f"Average out of range: {average}",
                exit_code=result.returncode,
            )
        
        # Count restarts from stderr
        restarts = result.stderr.count("event=session_restart")
        
        return RunResult(
            run_id=run_id,
            success=True,
            city=city,
            average=average,
            duration=duration,
            exit_code=0,
            restarts=restarts,
        )
        
    except subprocess.TimeoutExpired:
        return RunResult(
            run_id=run_id,
            success=False,
            duration=TIMEOUT_PER_RUN,
            error=f"Timeout after {TIMEOUT_PER_RUN}s",
            exit_code=-1,
        )
    except Exception as e:
        return RunResult(
            run_id=run_id,
            success=False,
            duration=time.time() - start_time,
            error=str(e),
            exit_code=-1,
        )


class TestStress:
    """Stress tests for API reliability."""
    
    def test_parallel_runs(self):
        """
        Run the CLI many times in parallel over an extended period.
        
        Validates:
        - At least 95% success rate
        - All successful runs produce valid output
        - System handles restarts and retries gracefully
        """
        stats = StressStats()
        start_time = time.time()
        completed = 0
        
        print(f"\n{'='*60}")
        print(f"STRESS TEST: {NUM_STRESS_RUNS} runs, {MAX_PARALLEL} parallel, {MAX_DURATION_SECONDS}s max")
        print(f"{'='*60}\n")
        
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_PARALLEL) as executor:
            # Submit all runs
            futures = {
                executor.submit(run_cli, i): i 
                for i in range(NUM_STRESS_RUNS)
            }
            
            # Process results as they complete
            for future in concurrent.futures.as_completed(futures):
                # Check time limit
                elapsed = time.time() - start_time
                if elapsed > MAX_DURATION_SECONDS:
                    print(f"\n⏰ Time limit reached ({MAX_DURATION_SECONDS}s)")
                    # Cancel remaining futures
                    for f in futures:
                        f.cancel()
                    break
                
                try:
                    result = future.result(timeout=10)
                    stats.add_result(result)
                    completed += 1
                    
                    # Progress update every 10 runs
                    if completed % 10 == 0:
                        print(
                            f"Progress: {completed}/{NUM_STRESS_RUNS} "
                            f"({stats.success_rate:.1f}% success, "
                            f"{stats.total_restarts} restarts, "
                            f"{elapsed:.0f}s elapsed)"
                        )
                        
                except Exception as e:
                    stats.add_result(RunResult(
                        run_id=futures[future],
                        success=False,
                        error=str(e),
                    ))
                    completed += 1
        
        # Final report
        total_time = time.time() - start_time
        
        print(f"\n{'='*60}")
        print("STRESS TEST RESULTS")
        print(f"{'='*60}")
        print(f"Total runs:      {stats.total_runs}")
        print(f"Successful:      {stats.successful}")
        print(f"Failed:          {stats.failed}")
        print(f"Success rate:    {stats.success_rate:.1f}%")
        print(f"Avg duration:    {stats.avg_duration:.2f}s")
        print(f"Total restarts:  {stats.total_restarts}")
        print(f"Total time:      {total_time:.1f}s")
        print(f"\nCities seen:")
        for city, count in sorted(stats.cities.items(), key=lambda x: -x[1]):
            print(f"  {city}: {count}")
        
        if stats.errors:
            print(f"\nFirst 10 errors:")
            for err in stats.errors[:10]:
                print(f"  {err[:MAX_ERROR_MESSAGE_LENGTH]}")
        
        print(f"{'='*60}\n")
        
        # Assertions
        assert stats.total_runs > 0, "No runs completed"
        assert stats.success_rate >= 95.0, f"Success rate {stats.success_rate:.1f}% < 95%"
        
        # Log for test output
        print(f"✅ Stress test passed: {stats.success_rate:.1f}% success rate")
    
    def test_rapid_sequential(self):
        """
        Run 50 sequential requests as fast as possible.
        
        Tests token refresh and session restart under rapid succession.
        """
        stats = StressStats()
        num_runs = 50
        
        print(f"\n{'='*60}")
        print(f"RAPID SEQUENTIAL TEST: {num_runs} runs")
        print(f"{'='*60}\n")
        
        for i in range(num_runs):
            result = run_cli(i)
            stats.add_result(result)
            
            status = "✓" if result.success else "✗"
            restarts = f" (restarts={result.restarts})" if result.restarts else ""
            print(f"  [{i+1:02d}] {status} {result.city or 'N/A'}: {result.average or 'N/A'}{restarts} ({result.duration:.1f}s)")
        
        print(f"\nSuccess rate: {stats.success_rate:.1f}%")
        print(f"Total restarts: {stats.total_restarts}")
        
        assert stats.success_rate >= 90.0, f"Success rate {stats.success_rate:.1f}% < 90%"

