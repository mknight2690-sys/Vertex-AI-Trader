from backtest_vertex import load_candle_cache, compute_sma
candles, artifacts = load_candle_cache()
sample = dict(list(candles.items())[:5])
for inst_id, data in sample.items():
    hits = 0
    for idx in range(20, len(data)):
        sma = compute_sma(data, idx, 20)
        dev = (data[idx]["close"] - sma) / max(sma, 1e-12) * 100
        if abs(dev) >= 2.0:
            hits += 1
    print(inst_id, "dev_hits_2pct", hits, "bars", len(data))
