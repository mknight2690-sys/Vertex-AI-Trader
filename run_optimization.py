from backtest_vertex import load_candle_cache, run_backtest_on_cache
import time

candles, artifacts = load_candle_cache()
print("candles loaded", len(candles), flush=True)

params = {
    "strategy": "mean_reversion",
    "min_momentum": 0.0,
    "min_volume_ratio": 1.0,
    "sma_period": 20,
    "ema_trend_period": 50,
    "rsi_period": 14,
    "rsi_long_min": 0,
    "rsi_long_max": 100,
    "rsi_short_min": 0,
    "rsi_short_max": 100,
    "atr_period": 14,
    "min_atr_pct": 0.0,
    "tp_atr_mult": 2.0,
    "sl_atr_mult": 1.0,
    "cooldown_bars": 0,
    "max_positions": 3,
    "base_size_pct": 6.0,
    "leverage_scale": 15.0,
    "max_leverage": 8,
    "max_notional_per_trade": 100.0,
    "min_tp_pct": 0.5,
    "max_tp_pct": 3.0,
    "mean_reversion_threshold": 2.0,
}
t0 = time.time()
result = run_backtest_on_cache(candles, artifacts, params)
print(
    f"relaxed return={result['return_pct']} wr={result['win_rate']*100:.1f}% trades={result['total_trades']} exp={result['expectancy_r']:.2f} in {time.time()-t0:.1f}s",
    flush=True,
)
