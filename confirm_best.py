import json
import sys
sys.path.insert(0, ".")
import backtest_vertex as bv

candles, artifacts = bv.load_candle_cache()
best = {
  "strategy": "trend_momentum",
  "min_momentum": 0.8380032175616252,
  "min_volume_ratio": 1.8285190510555842,
  "sma_period": 15,
  "ema_trend_period": 40,
  "rsi_period": 14,
  "rsi_long_min": 41.43741491899098,
  "rsi_long_max": 74.94844625220671,
  "rsi_short_min": 25.49400998515279,
  "rsi_short_max": 60.056209940200475,
  "atr_period": 10,
  "min_atr_pct": 0.0027524583586327088,
  "tp_atr_mult": 2.341807475521499,
  "sl_atr_mult": 0.9535537724707712,
  "cooldown_bars": 2,
  "max_positions": 3,
  "base_size_pct": 7.86871381535095,
  "leverage_scale": 14.360743107785325,
  "max_leverage": 6,
  "max_notional_per_trade": 101.62760639245036,
  "min_tp_pct": 0.9742933762526924,
  "max_tp_pct": 3.148478794365878,
}
result = bv.run_backtest_on_cache(candles, artifacts, best)
print(json.dumps(result, indent=2, default=str))
