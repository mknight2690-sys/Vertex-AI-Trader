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
        return 80.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def run_realistic_backtest(
    candles: dict[str, list[dict[str, float]]],
    artifacts: dict[str, dict[str, Any]],
    params: dict[str, Any],
) -> dict[str, Any]:
    asset_candles = {
        inst_id: data
        for inst_id, data in candles.items()
        if len(data) >= max(int(params["sma_period"]), int(params["ema_trend_period"]), int(params["atr_period"])) + 15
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

    seed = int(params.get("seed", 0))
    rng = random.Random(seed if seed else params.get("seed", 42))
    sample = dict(universe[: min(len(universe), 90)])
    all_ts = sorted({c["ts"] for cs in sample.values() for c in cs})

    equity = EQUITY_START
    trades = 0
    wins = 0
    losses = 0
    fee_paid = 0.0
    max_equity = equity
    min_equity = equity
    open_trades: dict[str, dict[str, Any]] = {}
    trade_log: list[dict[str, Any]] = []
    asset_last_exit: dict[str, int] = {}
    idx_maps = {inst_id: {c["ts"]: i for i, c in enumerate(data)} for inst_id, data in sample.items()}

    def open_notional() -> float:
        margin = equity * float(params["base_size_pct"]) / 100.0
        leverage = max(min(int(equity / float(params["leverage_scale"])), int(params["max_leverage"])), 3)
        notional = margin * leverage
        return min(notional, float(params["max_notional_per_trade"]))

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
                notional = float(trade["notional"])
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
                trade_log.append({"instId": inst_id, "pnl": pnl, "reason": reason})
                open_trades.pop(inst_id, None)
                asset_last_exit[inst_id] = ts

        equity = max(0.05, equity)
        max_equity = max(max_equity, equity)
        min_equity = min(min_equity, equity)
        if len(open_trades) >= int(params["max_positions"]):
            continue

        for inst_id, candles_list in sample.items():
            if inst_id in open_trades:
                continue
            idx = idx_maps[inst_id].get(ts)
            if idx is None or idx < max(int(params["sma_period"]), int(params["ema_trend_period"])) + 5:
                continue
            last_exit = asset_last_exit.get(inst_id)
            if last_exit is not None and (ts - last_exit) < int(params["cooldown_bars"]) * 3600 * 1000:
                continue

            c = candles_list[idx]
            sma = compute_sma(candles_list, idx, int(params["sma_period"]))
            if sma is None or sma <= 0:
                continue
            deviation = (c["close"] - sma) / sma * 100
            side = None
            if deviation < -float(params["mean_reversion_threshold"]):
                side = "long"
            elif deviation > float(params["mean_reversion_threshold"]):
                side = "short"
            if side is None:
                continue

            rsi = compute_rsi(candles_list, idx, int(params["rsi_period"]))
            if side == "long" and (rsi > float(params["rsi_long_max"]) or rsi < float(params["rsi_long_min"])):
                continue
            if side == "short" and (rsi > float(params["rsi_short_max"]) or rsi < float(params["rsi_short_min"])):
                continue

            entry_price = float(c["close"])
            if side == "long":
                entry_price *= (1 + SLIPPAGE_PCT)
            else:
                entry_price *= (1 - SLIPPAGE_PCT)

            tp_pct = min(max(abs(deviation) * 0.9, float(params["min_tp_pct"]) / 100.0), float(params["max_tp_pct"]) / 100.0)
            sl_pct = min(tp_pct * 0.75, 2.0 / 100.0)
            tp_price = entry_price * (1 + tp_pct) if side == "long" else entry_price * (1 - tp_pct)
            sl_price = entry_price * (1 - sl_pct) if side == "long" else entry_price * (1 + sl_pct)
            notional = open_notional()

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
                "leverage": max(min(int(equity / float(params["leverage_scale"])), int(params["max_leverage"])), 3),
                "margin": equity * float(params["base_size_pct"]) / 100.0,
            }

    return {
        "params": params,
        "final_equity": round(equity, 2),
        "target_met": equity >= TARGET_EQUITY,
        "return_pct": round((equity - EQUITY_START) / EQUITY_START * 100, 2),
        "total_trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round((wins / trades) if trades else 0.0, 4),
        "expectancy_r": round(((wins / trades) - (losses / trades)) if trades else 0.0, 4),
        "fees_paid": round(fee_paid, 2),
        "max_equity": round(max_equity, 2),
        "min_equity": round(min_equity, 2),
        "assets_tested": len(sample),
    }


def pick_random_params(prev_best: dict | None = None) -> dict[str, Any]:
    r = random.Random()
    base = {
        "strategy": "mean_reversion",
        "min_momentum": r.uniform(0.2, 0.7),
        "min_volume_ratio": r.uniform(1.5, 2.8),
        "sma_period": r.choice([20, 30, 40]),
        "ema_trend_period": r.choice([40, 50, 80]),
        "rsi_period": r.choice([10, 14, 18]),
        "rsi_long_min": r.uniform(45, 55),
        "rsi_long_max": r.uniform(66, 78),
        "rsi_short_min": r.uniform(22, 33),
        "rsi_short_max": r.uniform(56, 70),
        "atr_period": r.choice([10, 14]),
        "min_atr_pct": r.uniform(0.0015, 0.003),
        "tp_atr_mult": r.uniform(2.0, 2.6),
        "sl_atr_mult": r.uniform(0.9, 1.1),
        "cooldown_bars": r.choice([2, 3]),
        "max_positions": r.choice([2, 3]),
        "max_notional_per_trade": r.uniform(70.0, 110.0),
        "max_leverage": r.choice([5, 6]),
        "leverage_scale": r.uniform(12.0, 18.0),
        "base_size_pct": r.uniform(5.0, 7.5),
        "min_tp_pct": r.uniform(0.4, 0.9),
        "max_tp_pct": r.uniform(2.2, 3.8),
        "mean_reversion_threshold": r.uniform(1.7, 2.5),
        "seed": r.randint(1, 99999),
    }
    if prev_best and r.random() < 0.7:
        p = {k: (v if k == "strategy" else (v * r.uniform(0.94, 1.06) if isinstance(v, (int, float)) else v)) for k, v in prev_best.items() if k != "seed"}
        p["seed"] = r.randint(1, 99999)
        return p
    return base


def score_result(result: dict[str, Any]) -> float:
    consistency = int(result.get("target_met", False))
    return result["return_pct"] + 100.0 * consistency + 20.0 * max(result.get("expectancy_r", 0.0), 0.0) - 0.01 * max(result.get("fees_paid", 0.0), 0.0)


if __name__ == "__main__":
    random.seed(7)
    candles, artifacts = load_candle_cache()
    best = None
    top = []
    start = time.time()
    for i in range(30):
        p = pick_random_params(best["result"]["params"] if best else None)
        res = run_realistic_backtest(candles, artifacts, p)
        sc = score_result(res)
        print(f"[{i+1}/30] score={sc:.2f} return={res['return_pct']}% wr={res['win_rate']*100:.1f} trades={res['total_trades']} target={res['target_met']}")
        if best is None or sc > best["score"]:
            best = {"score": sc, "result": res}
            print("  NEW_BEST")
        top.append(sc)
        top = sorted(top, reverse=True)[:10]
    runtime = (time.time() - start) / 60.0
    payload = {
        "best": best,
        "top10_scores": top,
        "tested_rounds": 30,
        "runtime_min": runtime,
    }
    with open(RESULTS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)
    print(f"Optimization finished in {runtime:.1f} min")
    print("Best realistic result:", json.dumps(best["result"], indent=2, default=str))
    print("Top scores:", top)
