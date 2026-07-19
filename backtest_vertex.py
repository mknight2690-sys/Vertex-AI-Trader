"""Backtest Vertex AI Trader strategy with full-universe multi-strategy optimization on cached real market data."""
from __future__ import annotations

import json
import os
import pickle
import random
import time
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))

EQUITY_START = 40.0
FEE_ROUND_TRIP = 0.0012
BACKTEST_DAYS = 30
CANDLE_BAR = "1h"
CANDLE_LIMIT = "1440"
MAX_UNIVERSE = 485
OPTIMIZATION_RESULTS_FILE = os.path.join(ROOT, "data", "optimization_results.json")
OPTIMIZED_PARAMS_FILE = os.path.join(ROOT, "data", "optimized_params.json")
CANDLE_CACHE_FILE = os.path.join(ROOT, "data", "candle_cache.pkl")


def compute_sma(candles: list[dict[str, float]], idx: int, period: int) -> float | None:
    if idx < period:
        return None
    return sum(candles[i]["close"] for i in range(idx - period, idx)) / period


def compute_ema(candles: list[dict[str, float]], idx: int, period: int) -> float | None:
    if idx < period:
        return None
    k = 2.0 / (period + 1)
    ema = sum(candles[i]["close"] for i in range(0, period)) / period
    for i in range(period, idx):
        ema = candles[i]["close"] * k + ema * (1 - k)
    return ema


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


def compute_atr(candles: list[dict[str, float]], idx: int, period: int = 14) -> float:
    if idx < period + 1:
        return 0.0
    trs: list[float] = []
    for i in range(idx - period, idx):
        high = candles[i]["high"]
        low = candles[i]["low"]
        prev_close = candles[i - 1]["close"]
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
    return sum(trs) / period


def load_candle_cache() -> tuple[dict[str, list[dict[str, float]]], dict[str, dict[str, Any]]]:
    if not os.path.exists(CANDLE_CACHE_FILE):
        raise FileNotFoundError(f"Candle cache not found at {CANDLE_CACHE_FILE}. Run cache_blofin_candles.py first.")
    with open(CANDLE_CACHE_FILE, "rb") as f:
        cache = pickle.load(f)
    candles = cache.get("candles", {})
    artifacts = {str(i.get("instId", "")): dict(i) for i in cache.get("artifacts", {}).values()}
    print(f"Loaded cached candles for {len(candles)} symbols")
    return candles, artifacts


def realistic_pnl(notional: float, entry_price: float, exit_price: float, side: str) -> tuple[float, float]:
    price_move = (exit_price - entry_price) if side == "long" else (entry_price - exit_price)
    pnl_pct = 0.0 if entry_price == 0 else price_move / entry_price * 100.0
    gross_pnl = notional * (pnl_pct / 100.0)
    fee = abs(notional) * FEE_ROUND_TRIP
    pnl = gross_pnl - fee
    return max(pnl, -notional), pnl_pct


def precompute_indicators(candles: dict[str, list[dict[str, float]]]) -> dict[str, list[dict[str, Any]]]:
    precomputed = {}
    for inst_id, data in candles.items():
        indicators = []
        for idx, c in enumerate(data):
            sma10 = compute_sma(data, idx, 10)
            sma20 = compute_sma(data, idx, 20)
            sma30 = compute_sma(data, idx, 30)
            sma50 = compute_sma(data, idx, 50)
            ema25 = compute_ema(data, idx, 25)
            ema40 = compute_ema(data, idx, 40)
            ema50 = compute_ema(data, idx, 50)
            ema65 = compute_ema(data, idx, 65)
            ema80 = compute_ema(data, idx, 80)
            rsi8 = compute_rsi(data, idx, 8)
            rsi10 = compute_rsi(data, idx, 10)
            rsi14 = compute_rsi(data, idx, 14)
            rsi18 = compute_rsi(data, idx, 18)
            rsi21 = compute_rsi(data, idx, 21)
            atr8 = compute_atr(data, idx, 8)
            atr10 = compute_atr(data, idx, 10)
            atr14 = compute_atr(data, idx, 14)
            atr18 = compute_atr(data, idx, 18)
            atr21 = compute_atr(data, idx, 21)
            avg_vol = sum(data[i]["volume"] for i in range(max(0, idx - 5), idx)) / max(idx, 1)
            momentum_3 = (data[idx]["close"] - data[idx - 3]["close"]) / max(data[idx - 3]["close"], 0.0001) * 100 if idx >= 3 else 0.0
            if idx >= 20:
                resistance = max(data[i]["high"] for i in range(idx - 20, idx))
                support = min(data[i]["low"] for i in range(idx - 20, idx))
            else:
                resistance = data[idx]["high"]
                support = data[idx]["low"]
            indicators.append({
                "sma10": sma10, "sma20": sma20, "sma30": sma30, "sma50": sma50,
                "ema25": ema25, "ema40": ema40, "ema50": ema50, "ema65": ema65, "ema80": ema80,
                "rsi8": rsi8, "rsi10": rsi10, "rsi14": rsi14, "rsi18": rsi18, "rsi21": rsi21,
                "atr8": atr8, "atr10": atr10, "atr14": atr14, "atr18": atr18, "atr21": atr21,
                "avg_vol": avg_vol, "momentum_3": momentum_3,
                "resistance": resistance, "support": support,
                "close": c["close"], "high": c["high"], "low": c["low"], "volume": c["volume"], "ts": c["ts"]
            })
        precomputed[inst_id] = indicators
    return precomputed


def run_backtest_on_cache(
    candles: dict[str, list[dict[str, float]]],
    artifacts: dict[str, dict[str, Any]],
    params: dict[str, Any],
    precomputed: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    strategy = params.get("strategy", "trend_momentum")
    asset_candles = {
        inst_id: data
        for inst_id, data in candles.items()
        if len(data) >= max(params["sma_period"], params["ema_trend_period"], params["atr_period"]) + 10
    }
    sample = dict(list(asset_candles.items())[:MAX_UNIVERSE])
    asset_candles = sample

    all_ts = sorted({c["ts"] for cs in asset_candles.values() for c in cs})
    equity = EQUITY_START
    trades = 0
    wins = 0
    losses = 0
    fee_paid = 0.0
    max_equity = equity
    min_equity = equity
    open_trades: dict[str, dict[str, Any]] = {}
    closed: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    asset_last_exit: dict[str, int] = {}

    for ts in all_ts:
        for inst_id, trade in list(open_trades.items()):
            indicators = precomputed.get(inst_id, []) if precomputed else []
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
            reason = ""
            if side == "long":
                if ind["low"] <= sl:
                    exit_price = sl
                    reason = "sl"
                elif ind["high"] >= tp:
                    exit_price = tp
                    reason = "tp"
            else:
                if ind["high"] <= tp:
                    exit_price = tp
                    reason = "tp"
                elif ind["low"] >= sl:
                    exit_price = sl
                    reason = "sl"

            if exit_price is not None:
                notional = float(trade["notional"])
                capped_notional = min(notional, params["max_notional_per_trade"])
                pnl, pnl_pct = realistic_pnl(capped_notional, entry, exit_price, side)
                fee_actual = capped_notional * FEE_ROUND_TRIP if pnl >= 0 else 0.0
                equity += pnl
                fee_paid += fee_actual
                trades += 1
                if pnl >= 0:
                    wins += 1
                else:
                    losses += 1
                closed.append(
                    {
                        "instId": inst_id,
                        "side": side,
                        "entry": entry,
                        "exit": exit_price,
                        "pnl": pnl,
                        "pnl_pct": pnl_pct,
                        "reason": reason,
                    }
                )
                open_trades.pop(inst_id, None)
                asset_last_exit[inst_id] = ts

        equity = max(0.01, equity)
        max_equity = max(max_equity, equity)
        min_equity = min(min_equity, equity)

        if not equity_curve or ts - equity_curve[-1]["ts"] >= 6 * 3600 * 1000:
            equity_curve.append({"ts": ts, "equity": equity})

        if len(open_trades) >= params["max_positions"]:
            continue

        for inst_id, candles_list in asset_candles.items():
            if inst_id in open_trades:
                continue
            indicators = precomputed.get(inst_id, []) if precomputed else []
            if not indicators:
                continue
            idx_map = {c["ts"]: i for i, c in enumerate(candles_list)}
            idx = idx_map.get(ts)
            if idx is None or idx < 3:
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
            elif strategy == "mean_reversion":
                sma = ind.get("sma20")
                if sma is None:
                    continue
                deviation = (ind["close"] - sma) / max(sma, 0.0001) * 100
                if deviation < -params.get("mean_reversion_threshold", 1.5):
                    side = "long"
                elif deviation > params.get("mean_reversion_threshold", 1.5):
                    side = "short"
            elif strategy == "breakout":
                if ind["close"] > ind.get("resistance", float("inf")):
                    side = "long"
                elif ind["close"] < ind.get("support", float("-inf")):
                    side = "short"

            if side is None:
                continue
            key = f"{inst_id}:{side}"
            if key in open_trades:
                continue

            if abs(ind.get("momentum_3", 0)) < params["min_momentum"]:
                continue

            avg_vol = ind.get("avg_vol", 0)
            if avg_vol <= 0 or ind["volume"] < avg_vol * params["min_volume_ratio"]:
                continue

            rsi = ind.get("rsi14", 50.0)
            atr = ind.get("atr14", 0.0)
            if side == "long":
                if rsi > params["rsi_long_max"] or rsi < params["rsi_long_min"]:
                    continue
            else:
                if rsi > params["rsi_short_max"] or rsi < params["rsi_short_min"]:
                    continue

            if atr / max(ind["close"], 0.0001) < params["min_atr_pct"]:
                continue

            entry_price = ind["close"]
            tp_pct = min(max((params["tp_atr_mult"] * atr) / entry_price * 100, params["min_tp_pct"]), params["max_tp_pct"])
            sl_pct = min((params["sl_atr_mult"] * atr) / entry_price * 100, tp_pct * 0.75)
            tp_price = entry_price * (1 + tp_pct / 100.0) if side == "long" else entry_price * (1 - tp_pct / 100.0)
            sl_price = entry_price * (1 - sl_pct / 100.0) if side == "long" else entry_price * (1 + sl_pct / 100.0)

            base_size_pct = params["base_size_pct"] if equity > 20.0 else params["base_size_pct"] * 0.7
            margin = equity * base_size_pct / 100.0
            leverage = min(max(int(equity / params["leverage_scale"]), 3), params["max_leverage"])
            if leverage < 3:
                leverage = 3
            notional = margin * leverage
            notional = min(notional, params["max_notional_per_trade"])

            ct_val = float(artifacts.get(inst_id, {}).get("ctVal", 1.0))
            lot_sz = float(artifacts.get(inst_id, {}).get("lotSz", 1.0))
            min_sz = float(artifacts.get(inst_id, {}).get("minSz", 1.0))
            size_contracts = notional / max(ct_val, 0.0001)
            size_contracts = max(min_sz, (int(size_contracts / lot_sz)) * lot_sz)
            size_contracts = int(size_contracts)

            fee_entry = notional * FEE_ROUND_TRIP
            trade_adj_equity = equity * 0.04
            if fee_entry >= trade_adj_equity * 0.5 or size_contracts < min_sz:
                continue

            open_trades[inst_id] = {
                "side": side,
                "entry": entry_price,
                "tp_price": tp_price,
                "sl_price": sl_price,
                "size_contracts": size_contracts,
                "notional": notional,
                "contract_value": ct_val,
                "leverage": leverage,
                "margin": margin,
            }

    for inst_id, trade in list(open_trades.items()):
        candles_list = asset_candles.get(inst_id)
        if not candles_list:
            continue
        last = candles_list[-1]
        side = trade["side"]
        entry = trade["entry"]
        notional = float(trade["notional"])
        capped_notional = min(notional, params["max_notional_per_trade"])
        pnl, _ = realistic_pnl(capped_notional, entry, last["close"], side)
        equity += pnl
        fee_paid += capped_notional * FEE_ROUND_TRIP
        trades += 1
        if pnl >= 0:
            wins += 1
        else:
            losses += 1

    win_rate = (wins / trades) if trades else 0.0
    expectancy = ((win_rate * 2.0) - ((1 - win_rate) * 1.0)) if trades else 0.0
    return {
        "params": params,
        "final_equity": round(equity, 2),
        "return_pct": round((equity - EQUITY_START) / EQUITY_START * 100, 2),
        "total_trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round(win_rate, 4),
        "expectancy_r": round(expectancy, 4),
        "fees_paid": round(fee_paid, 2),
        "max_equity": round(max_equity, 2),
        "min_equity": round(min_equity, 2),
        "assets_tested": len(asset_candles),
    }


def pick_random_params() -> dict[str, Any]:
    strategy = random.choice(["trend_momentum", "mean_reversion", "breakout"])
    params = {
        "strategy": strategy,
        "min_momentum": random.uniform(0.2, 1.0),
        "min_volume_ratio": random.uniform(1.5, 2.5),
        "sma_period": random.choice([15, 20, 30]),
        "ema_trend_period": random.choice([40, 50, 80]),
        "rsi_period": random.choice([10, 14, 18]),
        "rsi_long_min": random.uniform(40, 55),
        "rsi_long_max": random.uniform(65, 75),
        "rsi_short_min": random.uniform(25, 40),
        "rsi_short_max": random.uniform(60, 70),
        "atr_period": random.choice([10, 14, 21]),
        "min_atr_pct": random.uniform(0.001, 0.003),
        "tp_atr_mult": random.uniform(2.0, 2.5),
        "sl_atr_mult": random.uniform(0.9, 1.2),
        "cooldown_bars": random.choice([2, 3, 4]),
        "max_positions": random.choice([2, 3]),
        "base_size_pct": random.uniform(4.0, 8.0),
        "leverage_scale": random.uniform(12.0, 18.0),
        "max_leverage": random.choice([6, 8, 10]),
        "max_notional_per_trade": random.uniform(70.0, 120.0),
        "min_tp_pct": random.uniform(0.5, 1.0),
        "max_tp_pct": random.uniform(2.5, 4.0),
    }
    if strategy == "mean_reversion":
        params["mean_reversion_threshold"] = random.uniform(1.0, 2.5)
    return params


def optimize(iterations: int = 40, seed: int = 42) -> dict[str, Any]:
    random.seed(seed)
    candles, artifacts = load_candle_cache()
    precomputed = precompute_indicators(candles)
    best: dict[str, Any] | None = None
    results: list[dict[str, Any]] = []
    start = time.time()
    for i in range(iterations):
        params = pick_random_params()
        strategy = params.get("strategy", "trend_momentum")
        try:
            result = run_backtest_on_cache(candles, artifacts, params, precomputed)
            results.append(result)
            print(
                f"[{i+1}/{iterations}] strategy={strategy} return={result['return_pct']}%, wr={result['win_rate']*100:.1f}%, "
                f"trades={result['total_trades']}, expectancy={result['expectancy_r']:.2f}"
            )
            if best is None or result["return_pct"] > best["return_pct"]:
                best = result
                print("  *** NEW BEST ***")
        except Exception as e:
            print(f"[{i+1}] error: {e}")

    results.sort(key=lambda x: x["return_pct"], reverse=True)
    top = results[:10]
    out = {
        "best": best,
        "top10": top,
        "total_tested": len(results),
        "profitable_count": sum(1 for r in results if r["return_pct"] > 0),
        "elapsed_sec": round(time.time() - start, 1),
    }
    os.makedirs(os.path.dirname(OPTIMIZATION_RESULTS_FILE), exist_ok=True)
    with open(OPTIMIZATION_RESULTS_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    if best:
        os.makedirs(os.path.dirname(OPTIMIZED_PARAMS_FILE), exist_ok=True)
        with open(OPTIMIZED_PARAMS_FILE, "w", encoding="utf-8") as f:
            json.dump(best["params"], f, indent=2)
    print(f"Saved optimization results to {OPTIMIZATION_RESULTS_FILE}")
    return out


if __name__ == "__main__":
    optimize(40)
