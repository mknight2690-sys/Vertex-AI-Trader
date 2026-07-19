from __future__ import annotations

import json
import os
import pickle
import random
from typing import Any

from backtest_realistic import load_candle_cache, run_realistic_backtest, run_walkforward

ROOT = os.path.dirname(os.path.abspath(__file__))
RESULTS_FILE = os.path.join(ROOT, "data", "realistic_backtest_results.json")

candidate = {
    "strategy": "mean_reversion",
    "min_momentum": 0.4231936289391296,
    "min_volume_ratio": 2.251367810879509,
    "sma_period": 28.027142622049283,
    "ema_trend_period": 49.29596392542259,
    "rsi_period": 9.656363267694367,
    "rsi_long_min": 50.50476460597349,
    "rsi_long_max": 74.09772533067141,
    "rsi_short_min": 27.64883760552747,
    "rsi_short_max": 64.36857782869998,
    "atr_period": 10.09986455373632,
    "min_atr_pct": 0.002010415601151827,
    "tp_atr_mult": 2.3404575091215776,
    "sl_atr_mult": 0.9404342031112848,
    "cooldown_bars": 4,
    "max_positions": 4,
    "base_size_pct": 7.300435735852867,
    "leverage_scale": 12.581666052366272,
    "max_leverage": 5,
    "max_notional_per_trade": 110.36920779047928,
    "min_tp_pct": 0.9498114916946152,
    "max_tp_pct": 3.4289505705343326,
    "mean_reversion_threshold": 2.0916894166421636,
    "seed": 109256,
}

if __name__ == "__main__":
    random.seed(21)
    full = load_candle_cache()[0]
    full_res = run_realistic_backtest(full, load_candle_cache()[1], candidate)
    wf = run_walkforward(full, load_candle_cache()[1], candidate)
    payload = {
        "candidate": candidate,
        "full_universe": full_res,
        "walkforward": wf,
    }
    with open(RESULTS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)
    print("FULL:", json.dumps(full_res, indent=2, default=str))
    print("WF:", json.dumps(wf, indent=2, default=str))
    print("Wrote results to", RESULTS_FILE)
