from backtest_vertex import load_candle_cache, run_backtest_on_cache, pick_random_params

candles, artifacts = load_candle_cache()
results = []
for i in range(20):
    params = pick_random_params()
    r = run_backtest_on_cache(candles, artifacts, params)
    results.append((r["return_pct"], r["win_rate"], r["expectancy_r"], r["total_trades"]))
    print(f"[{i+1}] return={r['return_pct']}%, wr={r['win_rate']*100:.1f}%, exp={r['expectancy_r']:.2f}, trades={r['total_trades']}")
best = max(results, key=lambda x: x[0])
print("best=", best)
