"""Isolated subprocess worker for AnshPy's import performance measurements."""

from __future__ import annotations

import json
import sys
import time
import tracemalloc
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {"root-import", "random-alias"}:
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    tracemalloc.start()
    started = time.perf_counter_ns()
    import anshpy

    if sys.argv[1] == "random-alias":
        _ = anshpy.random
    elapsed = time.perf_counter_ns() - started
    current, peak = tracemalloc.get_traced_memory()
    print(
        json.dumps(
            {
                "scenario": sys.argv[1],
                "elapsed_ns": elapsed,
                "current_python_bytes": current,
                "peak_python_bytes": peak,
            },
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
