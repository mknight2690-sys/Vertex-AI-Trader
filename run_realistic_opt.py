from typing import Any
import json
import os
import pickle
import random
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
CANDLE_CACHE_FILE = os.path.join(ROOT, "data", "candle_cache.pkl")
RESULTS_FILE = os.path.join(ROOT, "data", "realistic_optimization_results.json")
MAX_UNIVERSE = 485
FEE_ROUND_TRIP = 0.0012
SLIPPAGE_PCT = 0.0005
EQUITY_START = 40.0
TARGET_EQUITY = 120.0
MIN_UNIVERSE = 80


def load_candle_cache() -> tuple[dict[str, list[dict[str, float]]], dict[str, dict[str, Any]]]:
    if not os.path.exists(CANDLE_CACHE_FILE):
        raise FileNotFoundError(f"Candle cache not found at {CANDLE_CACHE_FILE}")
    with open(CANDLE_CACHE_FILE, "rb") as f:
        cache = pickle.load(f)
    candles = cache.get("candles", {})
    artifacts = {str(i.get("instId", "")): dict(i) for i in cache.get("artifacts", {}).values()}
    print(f"Loaded cached candles for {len(candles)} symbols")
    return candles, artifacts


def _uniq(candles: dict[str, list[dict[str, float]]]) -> dict[str, list[dict[str, float]]]:
    result = {}
    for inst_id, values in candles.items():
        seen = set()
        uniq = []
        for row in values:
            key = row["ts"]
            if key in seen:
                continue
            seen.add(key)
            uniq.append(row)
        uniq.sort(key=lambda x: x["ts"])
        result[inst_id] = uniq
    return result


def compute_sma(candles: list[dict[str, float]], idx: int, period: int) -> float | None:
    if idx < period:
        return None
    return sum(candles[i]["close"] for i in range(idx - period, idx)) / period


def compute_rsi(candles: list[dict[str, float]], idx: int, period: int = 14) -> float:
    if idx < period + 1:
        return 50.0
    changes = [candles[i]["close"] - candles[i - 1]["close"] for i in range(idx - period, idx)]
    gains = [max(0.0, x) for x in changes]
    losses = [max(0.0, -x) for x in changes]
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 70.0
    return 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))


def pick_random_params(prev_best: dict | None = None) -> dict[str, Any]:
    if prev_best and random.random() < 0.6:
        params = {k: v for k, v in prev_best.items()}
        for key in ["base_size_pct", "leverage_scale", "max_notional_per_trade", "mean_reversion_threshold", "max_positions", "cooldown_bars"]:
            if isinstance(params[key], (int, float)):
                params[key] = params[key] * random.uniform(0.92, 1.08)
        params["max_positions"] = random.choice([int(params["max_positions"]) - 1, int(params["max_positions"]), int(params["max_positions"]) + 1])
        params["max_positions"] = max(1, min(params["max_positions"], 4))
        params["cooldown_bars"] = random.choice([int(params["cooldown_bars"]), 3])
        return params

    sma_period = random.choice([20, 30])
    ema_trend_period = random.choice([40, 50, 80])
    rsi_period = random.choice([10, 14, 18])
    atr_period = random.choice([10, 14, 21])
    return {
        "strategy": "mean_reversion",
        "min_momentum": random.uniform(0.3, 0.85),
        "min_volume_ratio": random.uniform(1.5, 3.0),
        "sma_period": sma_period,
        "ema_trend_period": ema_trend_period,
        "rsi_period": rsi_period,
        "rsi_long_min": random.uniform(45, 55),
        "rsi_long_max": random.uniform(68, 82),
        "rsi_short_min": random.uniform(22, 35),
        "rsi_short_max": random.uniform(56, 70),
        "atr_period": atr_period,
        "min_atr_pct": random.uniform(0.0014, 0.0034),
        "tp_atr_mult": random.uniform(2.3, 3.0),
        "sl_atr_mult": random.uniform(0.85, 1.1),
        "cooldown_bars": random.choice([2, 3, 4]),
        "max_positions": random.choice([2, 3, 4]),
        "base_size_pct": random.uniform(3.5, 9.0),
        "leverage_scale": random.uniform(11.0, 20.0),
        "max_leverage": random.choice([5, 6, 8]),
        "max_notional_per_trade": random.uniform(55.0, 140.0),
        "min_tp_pct": random.uniform(0.5, 1.0),
        "max_tp_pct": random.uniform(2.8, 4.2),
        "mean_reversion_threshold": random.uniform(1.6, 2.8),
    }


def run_realistic_backtest(
    candles: dict[str, list[dict[str, float]]],
    artifacts: dict[str, dict[str, Any]],
    params: dict[str, Any],
) -> dict[str, Any]:
    candles = _uniq(candles)
    asset_candles = {
        inst_id: data
        for inst_id, data in candles.items()
        if len(data) >= max(params["sma_period"], params["ema_trend_period"], params["atr_period"]) + 15
    }
    sample = dict(list(asset_candles.items())[:MAX_UNIVERSE])
    if len(sample) < MIN_UNIVERSE:
        return {
            "params": params,
            "final_equity": 0.0,
            "target_met": False,
            "return_pct": -100.0,
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "expectancy_r": 0.0,
            "fees_paid": 0.0,
            "max_equity": 0.0,
            "min_equity": 0.0,
            "assets_tested": len(sample),
        }

    all_ts = sorted({c["ts"] for cs in sample.values() for c in cs})
    equity = EQUITY_START
    trades = 0
    wins = 0
    losses = 0
    fee_paid = 0.0
    max_equity = equity
    min_equity = equity
    open_trades: dict[str, dict[str, Any]] = {}
    asset_last_exit: dict[str, int] = {}

    for ts in all_ts:
        for inst_id, trade in list(open_trades.items()):
            candles_list = sample.get(inst_id)
            if not candles_list:
                continue
            idx_map = {c["ts"]: i for i, c in enumerate(candles_list)}
            idx = idx_map.get(ts)
            if idx is None:
                continue
            candle = candles_list[idx]
            side = trade["side"]
            entry = trade["entry"]
            tp = trade["tp_price"]
            sl = trade["sl_price"]

            exit_price = None
            reason = ""
            if side == "long":
                if candle["low"] <= sl:
                    exit_price = sl
                    reason = "sl"
                elif candle["high"] >= tp:
                    exit_price = tp
                    reason = "tp"
            else:
                if candle["high"] >= sl:
                    exit_price = sl
                    reason = "sl"
                elif candle["low"] <= tp:
                    exit_price = tp
                    reason = "tp"

            if exit_price is not None:
                notional = min(trade["notional"], params["max_notional_per_trade"])
                price_move = (exit_price - entry) if side == "long" else (entry - exit_price)
                pnl_pct = 0.0 if entry == 0 else price_move / entry * 100.0
                gross_pnl = notional * (pnl_pct / 100.0)
                fee = abs(notional) * FEE_ROUND_TRIP
                pnl = gross_pnl - fee
                equity += pnl
                fee_paid += fee
                trades += 1
                if pnl >= 0:
                    wins += 1
                else:
                    losses += 1
                open_trades.pop(inst_id, None)
                asset_last_exit[inst_id] = ts

        equity = max(0.01, equity)
        max_equity = max(max_equity, equity)
        min_equity = min(min_equity, equity)

        if len(open_trades) >= params["max_positions"]:
            continue

        for inst_id, candles_list in sample.items():
            if inst_id in open_trades:
                continue
            idx_map = {c["ts"]: i for i, c in enumerate(candles_list)}
            idx = idx_map.get(ts)
            if idx is None or idx < max(params["sma_period"], params["ema_trend_period"], params["atr_period"]) + 5:
                continue

            last_exit = asset_last_exit.get(inst_id)
            if last_exit is not None and (ts - last_exit) < params["cooldown_bars"] * 3600 * 1000:
                continue

            c = candles_list[idx]
            sma = compute_sma(candles_list, idx, params["sma_period"])
            if sma is None or sma <= 0:
                continue
            deviation = (c["close"] - sma) / sma * 100
            side = None
            if deviation < -params["mean_reversion_threshold"]:
                side = "long"
            elif deviation > params["mean_reversion_threshold"]:
                side = "short"
            if side is None:
                continue

            rsi = compute_rsi(candles_list, idx, params["rsi_period"])
            if side == "long" and (rsi > params["rsi_long_max"] or rsi < params["rsi_long_min"]):
                continue
            if side == "short" and (rsi > params["rsi_short_max"] or rsi < params["rsi_short_min"]):
                continue

            entry_price = c["close"]
            if side == "long":
                entry_price *= (1 + SLIPPAGE_PCT)
            else:
                entry_price *= (1 - SLIPPAGE_PCT)

            tp_pct = min(max(abs(deviation) * 0.85, params["min_tp_pct"]), params["max_tp_pct"])
            sl_pct = min(tp_pct * 0.75, 2.0)
            tp_price = entry_price * (1 + tp_pct / 100.0) if side == "long" else entry_price * (1 - tp_pct / 100.0)
            sl_price = entry_price * (1 - sl_pct / 100.0) if side == "long" else entry_price * (1 + sl_pct / 100.0)

            margin = equity * params["base_size_pct"] / 100.0 if equity > 15.0 else equity * 0.04
            leverage_calc = min(max(int(equity / params["leverage_scale"]), 3), params["max_leverage"])
            if leverage_calc < 3:
                leverage_calc = 3
            notional = margin * leverage_calc
            notional = min(notional, params["max_notional_per_trade"])

            ct_val = float(artifacts.get(inst_id, {}).get("ctVal", 1.0))
            lot_sz = float(artifacts.get(inst_id, {}).get("lotSz", 1.0))
            min_sz = float(artifacts.get(inst_id, {}).get("minSz", 1.0))
            size_contracts = int((notional / max(ct_val, 0.0001)) // lot_sz * lot_sz)
            size_contracts = max(size_contracts, min_sz)
            size_contracts = int(size_contracts)
            if size_contracts < min_sz:
                continue

            open_trades[inst_id] = {
                "side": side,
                "entry": entry_price,
                "tp_price": tp_price,
                "sl_price": sl_price,
                "size_contracts": size_contracts,
                "notional": notional,
                "contract_value": ct_val,
                "leverage": leverage_calc,
                "margin": margin,
            }

    win_rate = (wins / trades) if trades else 0.0
    expectancy = ((win_rate * 2.0) - ((1 - win_rate) * 1.0)) if trades else 0.0
    return {
        "params": params,
        "final_equity": round(equity, 2),
        "target_met": equity >= TARGET_EQUITY,
        "return_pct": round((equity - EQUITY_START) / EQUITY_START * 100, 2),
        "total_trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round(win_rate, 4),
        "expectancy_r": round(expectancy, 4),
        "fees_paid": round(fee_paid, 2),
        "max_equity": round(max_equity, 2),
        "min_equity": round(min_equity, 2),
        "assets_tested": len(sample),
    }


def run_windows(candles, artifacts, params) -> list[dict[str, Any]]:
    candles = _uniq(candles)
    results = []
    window_bars = 7 * 24
    for w in range(4):
        start = w * window_bars
        end = start + window_bars
        window_candles = {}
        for inst_id, data in candles.items():
            if len(data) >= end:
                window_candles[inst_id] = data[start:end]
        if not window_candles:
            continue
        results.append(run_realistic_backtest(window_candles, artifacts, params))
    return results


if __name__ == "__main__":
    random.seed(1)
    candles, artifacts = load_candle_cache()
    best = None
    previous_best = {
        "strategy": "mean_reversion",
        "min_momentum": 0.3,
        "min_volume_ratio": 2.0,
        "sma_period": 30,
        "ema_trend_period": 40,
        "rsi_period": 14,
        "rsi_long_min": 50.0,
        "rsi_long_max": 72.0,
        "rsi_short_min": 30.0,
        "rsi_short_max": 65.0,
        "atr_period": 10,
        "min_atr_pct": 0.002,
        "tp_atr_mult": 2.2,
        "sl_atr_mult": 1.0,
        "cooldown_bars": 2,
        "max_positions": 3,
        "base_size_pct": 6.5,
        "leverage_scale": 15.0,
        "max_leverage": 6,
        "max_notional_per_trade": 100.0,
        "min_tp_pct": 0.5,
        "max_tp_pct": 3.0,
        "mean_reversion_threshold": 2.2,
    }
    start = time.time()
    for i in range(12):
        p = pick_random_params(previous_best if i == 0 else None)
        res = run_realistic_backtest(candles, artifacts, p)
        wf = run_windows(candles, artifacts, p)
        consistency = sum(1 for w in wf if w["return_pct"] > 0)
        score = res["return_pct"] + 15 * consistency + 4 * res["expectancy_r"] - 0.02 * (res.get("fees_paid") or 0.0)
        print(f"[{i+1}/12] score={score:.1f} return={res['return_pct']}% target={res['target_met']} consistency={consistency}/4")
        if best is None or score > best["score"]:
            best = {"score": score, "result": res, "walkforward": wf}
            print("  *** NEW BEST ***")
    print(f"Opt finished in {(time.time()-start)/60:.1f} min")
    print("Best realistic score:", best["score"])
    print("Best realistic result:", json.dumps(best["result"], indent=2, default=str))
    print("Walkforward:", json.dumps(best["walkforward"], indent=2, default=str))
