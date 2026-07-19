from __future__ import annotations
import json
import os
import pickle
import random
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "data", "candle_cache.pkl")
OUT = os.path.join(ROOT, "data", "realistic_backtest_results.json")

candidate = {
    "strategy": "mean_reversion",
    "min_momentum": 0.6717585487648186,
    "min_volume_ratio": 2.517543892112997,
    "sma_period": 29.110844769214506,
    "ema_trend_period": 51.50973870885182,
    "rsi_period": 10.206424426617309,
    "rsi_long_min": 49.8774998293709,
    "rsi_long_max": 77.49549007851188,
    "rsi_short_min": 25.799151084888535,
    "rsi_short_max": 59.14349041759711,
    "atr_period": 10.83182900614081,
    "min_atr_pct": 0.0029354354065792483,
    "tp_atr_mult": 2.6403780645826362,
    "sl_atr_mult": 0.9597366450819893,
    "cooldown_bars": 4,
    "max_positions": 2,
    "base_size_pct": 13.257813363022741,
    "leverage_scale": 8.318058277508232,
    "max_leverage": 6,
    "max_notional_per_trade": 102.07466293573354,
    "min_tp_pct": 1.4927485154337465,
    "max_tp_pct": 4.863229635665477,
    "mean_reversion_threshold": 2.1106377634920297,
    "seed": 336043,
}

if __name__ == "__main__":
    random.seed(51)
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    candles = cache.get("candles", {})
    artifacts = {str(i.get("instId", "")): dict(i) for i in cache.get("artifacts", {}).values()}

    from backtest_realistic import run_realistic_backtest, run_walkforward

    full = run_realistic_backtest(candles, artifacts, candidate)
    wf = run_walkforward(candles, artifacts, candidate)
    payload = {"candidate": candidate, "full_universe": full, "walkforward": wf}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)
    print("FULL:", json.dumps(full, indent=2, default=str))
    print("WF:", json.dumps(wf, indent=2, default=str))
