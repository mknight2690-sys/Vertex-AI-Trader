"""Optimize toward the realistic $40 -> $120 target across all Blofin assets."""
from __future__ import annotations

import json
import os
import pickle
import random
import time
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
CANDLE_CACHE_FILE = os.path.join(ROOT, "data", "candle_cache.pkl")
RESULTS_FILE = os.path.join(ROOT, "data", "realistic_optimization_results.json")

EQUITY_START = 40.0
TARGET_EQUITY = 120.0
FEE_ROUND_TRIP = 0.0012
SLIPPAGE_PCT = 0.0005


def load_candle_cache() -> tuple[dict[str, list[dict[str, float]]], dict[str, dict[str, Any]]]:
    with open(CANDLE_CACHE_FILE, "rb") as f:
        cache = pickle.load(f)
    candles = cache.get("candles", {})
    artifacts = {str(i.get("instId", "")): dict(i) for i in cache.get("artifacts", {}).values()}
    print(f"Loaded cached candles for {len(candles)} symbols")
    return candles, artifacts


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


def _safe_int(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except Exception:
        return fallback


def pick_random_params(prev_best: dict | None = None) -> dict[str, Any]:
    r = random.Random()
    if prev_best and r.random() < 0.65:
        params = {k: v for k, v in prev_best.items() if k != "seed"}
        for key in [
            "base_size_pct",
            "leverage_scale",
            "max_notional_per_trade",
            "mean_reversion_threshold",
            "max_positions",
            "cooldown_bars",
        ]:
            if isinstance(params[key], (int, float)):
                params[key] = params[key] * r.uniform(0.93, 1.07)
        params["max_positions"] = max(2, _safe_int(round(params["max_positions"]), 2) + r.choice([-1, 0, 1]))
        params["cooldown_bars"] = r.choice([max(1, _safe_int(params["cooldown_bars"], 2) - 1), max(1, _safe_int(params["cooldown_bars"], 2)), max(1, _safe_int(params["cooldown_bars"], 2) + 1)])
        params["seed"] = r.randint(1, 999999)
        return params

    sma_period = r.choice([20, 30, 40])
    ema_trend_period = r.choice([40, 50, 80])
    rsi_period = r.choice([10, 14, 18])
    atr_period = r.choice([10, 14, 21])
    return {
        "strategy": "mean_reversion",
        "min_momentum": r.uniform(0.2, 0.8),
        "min_volume_ratio": r.uniform(1.5, 3.0),
        "sma_period": sma_period,
        "ema_trend_period": ema_trend_period,
        "rsi_period": rsi_period,
        "rsi_long_min": r.uniform(44, 55),
        "rsi_long_max": r.uniform(67, 80),
        "rsi_short_min": r.uniform(22, 35),
        "rsi_short_max": r.uniform(56, 70),
        "atr_period": atr_period,
        "min_atr_pct": r.uniform(0.0012, 0.0035),
        "tp_atr_mult": r.uniform(2.0, 2.8),
        "sl_atr_mult": r.uniform(0.9, 1.15),
        "cooldown_bars": r.choice([2, 3, 4]),
        "max_positions": r.choice([2, 3, 4]),
        "base_size_pct": r.uniform(6.0, 13.0),
        "leverage_scale": r.uniform(9.0, 16.0),
        "max_leverage": r.choice([5, 6, 8]),
        "max_notional_per_trade": r.uniform(100.0, 180.0),
        "min_tp_pct": r.uniform(0.5, 1.2),
        "max_tp_pct": r.uniform(2.5, 4.5),
        "mean_reversion_threshold": r.uniform(1.7, 2.6),
        "seed": r.randint(1, 999999),
    }


def run_realistic_backtest(
    candles: dict[str, list[dict[str, float]]],
    artifacts: dict[str, dict[str, Any]],
    params: dict[str, Any],
) -> dict[str, Any]:
    asset_candles = {
        inst_id: data
        for inst_id, data in candles.items()
        if len(data) >= max(_safe_int(params["sma_period"], 30), _safe_int(params["ema_trend_period"], 40), _safe_int(params["atr_period"], 14)) + 15
    }
    universe = list(asset_candles.items())
    if not universe:
        return {
            "params": params,
            "final_equity": EQUITY_START,
            "target_met": False,
            "return_pct": 0.0,
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "expectancy_r": 0.0,
            "fees_paid": 0.0,
            "max_equity": EQUITY_START,
            "min_equity": EQUITY_START,
            "assets_tested": 0,
        }

    rng = random.Random(_safe_int(params.get("seed", 42), 42))
    sample = dict(rng.sample(universe, min(len(universe), 160)))
    all_ts = sorted({c["ts"] for cs in sample.values() for c in cs})
    idx_maps = {inst_id: {c["ts"]: i for i, c in enumerate(data)} for inst_id, data in sample.items()}

    equity = EQUITY_START
    trades = 0
    wins = 0
    losses = 0
    fee_paid = 0.0
    max_equity = equity
    min_equity = equity
    open_trades: dict[str, dict[str, Any]] = {}
    asset_last_exit: dict[str, int] = {}

    def notional_now() -> float:
        base = equity * float(params["base_size_pct"]) / 100.0
        leverage = max(min(int(equity / max(float(params["leverage_scale"]), 0.01)), int(params["max_leverage"])), 3)
        return min(base * leverage, float(params["max_notional_per_trade"]))

    for ts in all_ts:
        for inst_id, trade in list(open_trades.items()):
            idx = idx_maps[inst_id].get(ts)
            if idx is None:
                continue
            candle = sample[inst_id][idx]
            side = trade["side"]
            entry = float(trade["entry"])
            tp = float(trade["tp_price"])
            sl = float(trade["sl_price"])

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
                notional = min(float(trade["notional"]), float(params["max_notional_per_trade"]))
                price_move = (exit_price - entry) if side == "long" else (entry - exit_price)
                pnl_pct = 0.0 if entry <= 0 else price_move / entry * 100.0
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

        equity = max(0.05, equity)
        max_equity = max(max_equity, equity)
        min_equity = min(min_equity, equity)

        if len(open_trades) >= int(params["max_positions"]):
            continue

        items = list(sample.items())
        rng.shuffle(items)
        for inst_id, candles_list in items:
            if inst_id in open_trades:
                continue
            idx = idx_maps[inst_id].get(ts)
            if idx is None or idx < max(_safe_int(params["sma_period"], 30), _safe_int(params["atr_period"], 14)) + 8:
                continue

            last_exit = asset_last_exit.get(inst_id)
            if last_exit is not None and (ts - last_exit) < max(1, _safe_int(params["cooldown_bars"], 2)) * 3600 * 1000:
                continue

            c = candles_list[idx]
            sma_now = compute_sma(candles_list, idx, _safe_int(params["sma_period"], 30))
            if sma_now is None or sma_now <= 0:
                continue
            deviation = (c["close"] - sma_now) / sma_now * 100.0
            side = None
            if deviation < -float(params["mean_reversion_threshold"]):
                side = "long"
            elif deviation > float(params["mean_reversion_threshold"]):
                side = "short"
            if side is None:
                continue

            rsi_now = compute_rsi(candles_list, idx, _safe_int(params["rsi_period"], 14))
            if side == "long" and (rsi_now > float(params["rsi_long_max"]) or rsi_now < float(params["rsi_long_min"])):
                continue
            if side == "short" and (rsi_now > float(params["rsi_short_max"]) or rsi_now < float(params["rsi_short_min"])):
                continue

            entry_price = float(c["close"])
            if side == "long":
                entry_price *= (1 + SLIPPAGE_PCT)
            else:
                entry_price *= (1 - SLIPPAGE_PCT)

            tp_pct = min(max(abs(deviation) * 0.9, float(params["min_tp_pct"]) / 100.0), float(params["max_tp_pct"]) / 100.0)
            sl_pct = min(tp_pct * 0.7, 2.0 / 100.0)
            tp_price = entry_price * (1 + tp_pct) if side == "long" else entry_price * (1 - tp_pct)
            sl_price = entry_price * (1 - sl_pct) if side == "long" else entry_price * (1 + sl_pct)
            notional = notional_now()

            ct_val = float(artifacts.get(inst_id, {}).get("ctVal", 1.0))
            lot_sz = float(artifacts.get(inst_id, {}).get("lotSz", 1.0))
            min_sz = float(artifacts.get(inst_id, {}).get("minSz", 1.0))
            size_contracts = int((notional / max(ct_val, 0.0001)) // lot_sz * lot_sz)
            size_contracts = max(size_contracts, min_sz)
            size_contracts = int(size_contracts)
            if size_contracts < min_sz or size_contracts <= 0:
                continue

            open_trades[inst_id] = {
                "side": side,
                "entry": entry_price,
                "tp_price": tp_price,
                "sl_price": sl_price,
                "size_contracts": size_contracts,
                "notional": notional,
                "contract_value": ct_val,
                "leverage": max(min(int(equity / max(float(params["leverage_scale"]), 0.01)), int(params["max_leverage"])), 3),
                "margin": equity * float(params["base_size_pct"]) / 100.0,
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


if __name__ == "__main__":
    random.seed(21)
    candles, artifacts = load_candle_cache()
    best: dict[str, Any] | None = None
    start = time.time()
    for i in range(50):
        p = pick_random_params(best["result"]["params"] if best and best.get("result") else None)
        res = run_realistic_backtest(candles, artifacts, p)
        consistency = 100.0 if res["target_met"] else (25.0 if res["return_pct"] > 0 else 0.0)
        score = res["return_pct"] + consistency + 12.0 * max(res["expectancy_r"], 0.0) - 0.015 * max(res["fees_paid"], 0.0)
        print(
            f"[{i+1}/50] score={score:.2f} return={res['return_pct']}% wr={res['win_rate']*100:.1f}% trades={res['total_trades']} target={res['target_met']}"
        )
        if best is None or score > best["score"]:
            best = {"score": score, "result": res}
            print("  *** NEW BEST ***")
    runtime = (time.time() - start) / 60.0
    print(f"Optimization finished in {runtime:.2f} min")
    print("Best realistic result:", json.dumps(best["result"], indent=2, default=str))
    result = {
        "best": best,
        "runtime_min": round(runtime, 2),
        "tested_rounds": 50,
    }
    with open(RESULTS_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, default=str)
    print("Wrote results to", RESULTS_FILE)
