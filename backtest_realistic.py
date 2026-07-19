"""Realistic backtest with conservative execution assumptions targeting $40 -> $120 in 30 days across all Blofin assets."""
from __future__ import annotations

import json
import os
import pickle
import random
import time
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
CANDLE_CACHE_FILE = os.path.join(ROOT, "data", "candle_cache.pkl")
RESULTS_FILE = os.path.join(ROOT, "data", "realistic_backtest_results.json")

EQUITY_START = 40.0
TARGET_EQUITY = 120.0
FEE_ROUND_TRIP = 0.0012
SLIPPAGE_PCT = 0.0005
BACKTEST_DAYS = 30
MAX_UNIVERSE = 485
MIN_UNIVERSE = 80
MAX_TRADE_PNL_FRACTION = 0.25


def load_candle_cache() -> tuple[dict[str, list[dict[str, float]]], dict[str, dict[str, Any]]]:
    if not os.path.exists(CANDLE_CACHE_FILE):
        raise FileNotFoundError(f"Candle cache not found at {CANDLE_CACHE_FILE}")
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
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def run_realistic_backtest(
    candles: dict[str, list[dict[str, float]]],
    artifacts: dict[str, dict[str, Any]],
    params: dict[str, Any],
) -> dict[str, Any]:
    sma_period = int(params["sma_period"])
    ema_period = int(params["ema_trend_period"])
    atr_period = int(params["atr_period"])
    asset_candles = {
        inst_id: data
        for inst_id, data in candles.items()
        if len(data) >= max(sma_period, ema_period, atr_period) + 15
    }
    sample = dict(list(asset_candles.items())[:MAX_UNIVERSE])
    if len(sample) < MIN_UNIVERSE:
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

    def current_notional() -> float:
        margin = equity * params["base_size_pct"] / 100.0
        leverage = max(min(int(equity / max(params["leverage_scale"], 0.01)), params["max_leverage"]), 3)
        return min(margin * leverage, params["max_notional_per_trade"])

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
                capped_pnl = max(min(gross_pnl, equity * MAX_TRADE_PNL_FRACTION), -equity * MAX_TRADE_PNL_FRACTION)
                fee = abs(notional) * FEE_ROUND_TRIP
                pnl = capped_pnl - fee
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

        if len(open_trades) >= params["max_positions"]:
            continue

        for inst_id, candles_list in sample.items():
            if inst_id in open_trades:
                continue
            idx_map = {c["ts"]: i for i, c in enumerate(candles_list)}
            idx = idx_map.get(ts)
            if idx is None or idx < max(sma_period, ema_period, atr_period) + 5:
                continue

            last_exit = asset_last_exit.get(inst_id)
            if last_exit is not None and (ts - last_exit) < params["cooldown_bars"] * 3600 * 1000:
                continue

            c = candles_list[idx]
            sma_now = compute_sma(candles_list, idx, sma_period)
            if sma_now is None or sma_now <= 0:
                continue
            deviation = (c["close"] - sma_now) / sma_now * 100
            side = None
            if deviation < -params["mean_reversion_threshold"]:
                side = "long"
            elif deviation > params["mean_reversion_threshold"]:
                side = "short"
            if side is None:
                continue

            rsi_now = compute_rsi(candles_list, idx, int(params["rsi_period"]))
            if side == "long" and (rsi_now > params["rsi_long_max"] or rsi_now < params["rsi_long_min"]):
                continue
            if side == "short" and (rsi_now > params["rsi_short_max"] or rsi_now < params["rsi_short_min"]):
                continue

            entry_price = c["close"]
            if side == "long":
                entry_price *= (1 + SLIPPAGE_PCT)
            else:
                entry_price *= (1 - SLIPPAGE_PCT)

            tp_pct = min(max(abs(deviation) * 0.9, params["min_tp_pct"]), params["max_tp_pct"])
            sl_pct = min(tp_pct * 0.7, 2.0)
            tp_price = entry_price * (1 + tp_pct / 100.0) if side == "long" else entry_price * (1 - tp_pct / 100.0)
            sl_price = entry_price * (1 - sl_pct / 100.0) if side == "long" else entry_price * (1 + sl_pct / 100.0)
            notional = current_notional()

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
                "leverage": max(min(int(equity / max(params["leverage_scale"], 0.01)), params["max_leverage"]), 3),
                "margin": equity * params["base_size_pct"] / 100.0,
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


def run_walkforward(candles, artifacts, params, windows=4):
    results = []
    window_bars = 7 * 24
    for w in range(windows):
        start = w * window_bars
        end = start + window_bars
        window_candles = {}
        for inst_id, data in candles.items():
            if len(data) >= end:
                window_candles[inst_id] = data[start:end]
        if not window_candles:
            continue
        res = run_realistic_backtest(window_candles, artifacts, params)
        res["window"] = w + 1
        results.append(res)
    return results


if __name__ == "__main__":
    random.seed(123)
    candles, artifacts = load_candle_cache()
    best_params = {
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
    result = run_realistic_backtest(candles, artifacts, best_params)
    print("Realistic 30-day result:", json.dumps(result, indent=2, default=str))
    wf = run_walkforward(candles, artifacts, best_params)
    print("Walk-forward:", json.dumps(wf, indent=2, default=str))
