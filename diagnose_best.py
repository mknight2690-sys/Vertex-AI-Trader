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
pre = bv.precompute_indicators(candles)
print("precomputed assets:", len(pre))
first = next(iter(pre))
print("sample asset:", first, "bars:", len(pre[first]))
print("sample indicator row:", pre[first][100] if len(pre[first]) > 100 else pre[first][0])

# Patch run_backtest_on_cache to count reasons
orig = bv.run_backtest_on_cache

def patched(candles, artifacts, params, precomputed=None):
    strategy = params.get("strategy", "trend_momentum")
    asset_candles = {
        inst_id: data
        for inst_id, data in candles.items()
        if len(data) >= max(params["sma_period"], params["ema_trend_period"], params["atr_period"]) + 10
    }
    sample = dict(list(asset_candles.items())[:bv.MAX_UNIVERSE])
    asset_candles = sample
    all_ts = sorted({c["ts"] for cs in asset_candles.values() for c in cs})
    precomputed = precomputed or {}
    counts = {"skip_no_ind": 0, "skip_idx": 0, "side_none": 0, "skip_momentum": 0, "skip_vol": 0, "skip_rsi": 0, "skip_atr": 0, "skip_fee": 0, "entries": 0}
    open_trades = {}
    asset_last_exit = {}
    for ts in all_ts:
        for inst_id, trade in list(open_trades.items()):
            indicators = precomputed.get(inst_id, [])
            idx_map = {c["ts"]: i for i, c in enumerate(asset_candles[inst_id])}
            idx = idx_map.get(ts)
            if idx is None or not indicators:
                continue
            ind = indicators[idx]
            side = trade["side"]
            entry = trade["entry"]
            tp = trade["tp_price"]
            sl = trade["sl_price"]
            exit_price = None
            if side == "long":
                if ind["low"] <= sl:
                    exit_price = sl
                elif ind["high"] >= tp:
                    exit_price = tp
            else:
                if ind["high"] <= tp:
                    exit_price = tp
                elif ind["low"] >= sl:
                    exit_price = sl
            if exit_price is not None:
                open_trades.pop(inst_id, None)
                asset_last_exit[inst_id] = ts
        for inst_id, candles_list in asset_candles.items():
            if inst_id in open_trades:
                continue
            indicators = precomputed.get(inst_id, [])
            if not indicators:
                counts["skip_no_ind"] += 1
                continue
            idx_map = {c["ts"]: i for i, c in enumerate(candles_list)}
            idx = idx_map.get(ts)
            if idx is None or idx < 3:
                counts["skip_idx"] += 1
                continue
            last_exit = asset_last_exit.get(inst_id)
            if last_exit is not None and (ts - last_exit) < params["cooldown_bars"] * 3600 * 1000:
                continue
            ind = indicators[idx]
            side = None
            if strategy == "trend_momentum":
                sma20 = ind.get("sma20")
                ema50 = ind.get("ema50")
                if sma20 is None or ema50 is None:
                    continue
                if ind["close"] > sma20 and sma20 > ema50 * 0.998 and ind["momentum_3"] > params["min_momentum"]:
                    side = "long"
                elif ind["close"] < sma20 and sma20 < ema50 * 1.002 and ind["momentum_3"] < -params["min_momentum"]:
                    side = "short"
                else:
                    counts["side_none"] += 1
            elif strategy == "mean_reversion":
                sma = ind.get("sma20")
                if sma is None:
                    continue
                deviation = (ind["close"] - sma) / max(sma, 0.0001) * 100
                if deviation < -params.get("mean_reversion_threshold", 1.5):
                    side = "long"
                elif deviation > params.get("mean_reversion_threshold", 1.5):
                    side = "short"
                else:
                    counts["side_none"] += 1
            if side is None:
                continue
            if abs(ind.get("momentum_3", 0)) < params["min_momentum"]:
                counts["skip_momentum"] += 1
                continue
            avg_vol = ind.get("avg_vol", 0)
            if avg_vol <= 0 or ind["volume"] < avg_vol * params["min_volume_ratio"]:
                counts["skip_vol"] += 1
                continue
            rsi = ind.get("rsi14", 50.0)
            atr = ind.get("atr14", 0.0)
            if side == "long":
                if rsi > params["rsi_long_max"] or rsi < params["rsi_long_min"]:
                    counts["skip_rsi"] += 1
                    continue
            else:
                if rsi > params["rsi_short_max"] or rsi < params["rsi_short_min"]:
                    counts["skip_rsi"] += 1
                    continue
            if atr / max(ind["close"], 0.0001) < params["min_atr_pct"]:
                counts["skip_atr"] += 1
                continue
            counts["entries"] += 1
    print("diagnostics=", counts)
    return orig(candles, artifacts, params, precomputed)

bv.run_backtest_on_cache = patched
print(bv.run_backtest_on_cache(candles, artifacts, best, pre))
