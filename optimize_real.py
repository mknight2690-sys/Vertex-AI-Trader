"""Run real-data optimization against cached Blofin candles and overwrite optimization_results.json."""
from __future__ import annotations

import json
import os
import random
import time
from typing import Any

from backtest_vertex import (
    MAX_UNIVERSE,
    OPTIMIZATION_RESULTS_FILE,
    load_candle_cache,
    pick_random_params,
    run_backtest_on_cache,
)

ROOT = os.path.dirname(os.path.abspath(__file__))


def optimize(iterations: int = 60) -> dict[str, Any]:
    candles, artifacts = load_candle_cache()
    best: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []
    start = time.time()
    for i in range(iterations):
        params = pick_random_params()
        try:
            result = run_backtest_on_cache(candles, artifacts, params)
            results.append(result)
            print(
                f"[{i+1}/{iterations}] return={result['return_pct']}%, wr={result['win_rate']*100:.1f}%, "
                f"trades={result['total_trades']}, expectancy={result['expectancy_r']:.2f}"
            )
            if best is None or result["return_pct"] > best["return_pct"]:
                best = result
                print("  *** NEW BEST ***")
        except Exception as e:
            print(f"[{i+1}] error: {e}")

    results.sort(key=lambda x: x["return_pct"], reverse=True)
    top = results[:10]
    out = {
        "best": best,
        "top10": top,
        "total_tested": len(results),
        "profitable_count": sum(1 for r in results if r["return_pct"] > 0),
        "elapsed_sec": round(time.time() - start, 1),
    }
    os.makedirs(os.path.dirname(OPTIMIZATION_RESULTS_FILE), exist_ok=True)
    with open(OPTIMIZATION_RESULTS_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    print(f"Saved real-data optimization results to {OPTIMIZATION_RESULTS_FILE}")
    return out


if __name__ == "__main__":
    optimize(50)
