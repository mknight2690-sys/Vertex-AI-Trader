from __future__ import annotations
import json
import os
import pickle
import random
import time
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "data", "candle_cache.pkl")
OUT = os.path.join(ROOT, "data", "realistic_backtest_results.json")

EQUITY_START = 40.0
TARGET_EQUITY = 120.0
FEE = 0.0012
SLIP = 0.0005
WINDOWS = 4


def load() -> tuple[dict[str, list[dict[str, float]]], dict[str, dict[str, Any]]]:
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    candles = cache.get("candles", {})
    artifacts = {str(i.get("instId", "")): dict(i) for i in cache.get("artifacts", {}).values()}
    return candles, artifacts


def sma(candles, i, p):
    if i < p:
        return None
    return sum(candles[j]["close"] for j in range(i - p, i)) / p


def ema(candles, i, p):
    if i < p:
        return None
    k = 2 / (p + 1)
    prev = None
    for j in range(i - p + 1, i + 1):
        price = candles[j]["close"]
        prev = price if prev is None else price * k + prev * (1 - k)
    return prev


def rsi(candles, i, p=14):
    if i < p + 1:
        return 50.0
    changes = [candles[j]["close"] - candles[j - 1]["close"] for j in range(i - p, i)]
    gains = sum(max(0.0, x) for x in changes) / p
    losses = sum(max(0.0, -x) for x in changes) / p
    if losses == 0:
        return 78.0
    return 100 - 100 / (1 + gains / losses)


def window_candles(candles, w, window_bars=7 * 24):
    start = w * window_bars
    end = start + window_bars
    out = {}
    for inst_id, data in candles.items():
        if len(data) >= end:
            out[inst_id] = data[start:end]
    return out


def run(candles, artifacts, p):
    asset = {
        k: v
        for k, v in candles.items()
        if len(v) >= max(int(p["sma_period"]), int(p["atr_period"])) + 20
        and float(v[0].get("volume", 0)) > 0
    }
    if len(asset) < 80:
        return {
            "params": p,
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
            "assets_tested": len(asset),
        }

    sample = dict(list(asset.items())[:485])
    all_ts = sorted({c["ts"] for cs in sample.values() for c in cs})
    maps = {k: {c["ts"]: i for i, c in enumerate(v)} for k, v in sample.items()}

    eq = EQUITY_START
    trades = w = 0
    fee = 0.0
    hi = eq
    lo = eq
    op: dict[str, dict[str, Any]] = {}
    last: dict[str, int] = {}
    strategy = p.get("strategy", "mean_reversion")

    def notional():
        margin = eq * float(p["base_size_pct"]) / 100.0
        lev = max(min(int(eq / max(float(p["leverage_scale"]), 0.01)), int(p["max_leverage"])), 3)
        return min(margin * lev, float(p["max_notional_per_trade"]))

    for ts in all_ts:
        for inst, t in list(op.items()):
            idx = maps[inst].get(ts)
            if idx is None:
                continue
            c = sample[inst][idx]
            side = t["side"]
            e = t["entry"]
            tp = t["tp"]
            sl = t["sl"]
            ex = None
            reason = ""
            if side == "long":
                if c["low"] <= sl:
                    ex = sl
                    reason = "sl"
                elif c["high"] >= tp:
                    ex = tp
                    reason = "tp"
            else:
                if c["high"] >= sl:
                    ex = sl
                    reason = "sl"
                elif c["low"] <= tp:
                    ex = tp
                    reason = "tp"
            if ex is not None:
                mv = (ex - e) if side == "long" else (e - ex)
                pnl = t["notional"] * (mv / max(e, 1e-9)) - abs(t["notional"]) * FEE
                eq += pnl
                fee += abs(t["notional"]) * FEE
                trades += 1
                if pnl >= 0:
                    w += 1
                op.pop(inst, None)
                last[inst] = ts

        eq = max(0.05, eq)
        hi = max(hi, eq)
        lo = min(lo, eq)

        if len(op) >= int(p["max_positions"]):
            continue

        for inst, cs in sample.items():
            if inst in op:
                continue
            idx = maps[inst].get(ts)
            if idx is None or idx < max(int(p["sma_period"]), int(p["atr_period"])) + 15:
                continue
            last_exit = last.get(inst)
            if last_exit is not None and (ts - last_exit) < int(p["cooldown_bars"]) * 3600 * 1000:
                continue
            c = cs[idx]
            sm = sma(cs, idx, int(p["sma_period"]))
            if sm is None or sm <= 0:
                continue
            ema_trend = ema(cs, idx, int(p.get("ema_trend_period", 40)))
            dev = (c["close"] - sm) / sm * 100.0
            side = None
            if strategy == "mean_reversion":
                if dev < -float(p["mean_reversion_threshold"]) and (ema_trend is None or c["close"] > ema_trend):
                    side = "long"
                elif dev > float(p["mean_reversion_threshold"]) and (ema_trend is None or c["close"] < ema_trend):
                    side = "short"
            elif strategy == "trend_momentum":
                if c["close"] > sm and dev > float(p.get("min_momentum", 0.3)) and (ema_trend is None or c["close"] > ema_trend):
                    side = "long"
                elif c["close"] < sm and dev < -float(p.get("min_momentum", 0.3)) and (ema_trend is None or c["close"] < ema_trend):
                    side = "short"
            elif strategy == "breakout":
                if idx >= 10:
                    resistance = max(cs[j]["high"] for j in range(idx - 10, idx))
                    support = min(cs[j]["low"] for j in range(idx - 10, idx))
                    if c["close"] > resistance and float(c.get("volume", 0)) > p.get("min_volume_ratio", 1.5) * sma(cs, idx, 10):
                        side = "long"
                    elif c["close"] < support and float(c.get("volume", 0)) > p.get("min_volume_ratio", 1.5) * sma(cs, idx, 10):
                        side = "short"
            if side is None:
                continue
            r = rsi(cs, idx, int(p["rsi_period"]))
            if side == "long" and (r > float(p["rsi_long_max"]) or r < float(p["rsi_long_min"])):
                continue
            if side == "short" and (r > float(p["rsi_short_max"]) or r < float(p["rsi_short_min"])):
                continue
            ep = c["close"] * (1 + SLIP if side == "long" else 1 - SLIP)
            tp_pct = min(max(abs(dev) * 0.95, float(p["min_tp_pct"]) / 100.0), float(p["max_tp_pct"]) / 100.0)
            sl_pct = min(tp_pct * 0.65, 2.0 / 100.0)
            tp_price = ep * (1 + tp_pct) if side == "long" else ep * (1 - tp_pct)
            sl_price = ep * (1 - sl_pct) if side == "long" else ep * (1 + sl_pct)
            nt = notional()
            op[inst] = {"side": side, "entry": ep, "tp": tp_price, "sl": sl_price, "notional": nt}

    return {
        "params": p,
        "final_equity": round(eq, 2),
        "target_met": eq >= TARGET_EQUITY,
        "return_pct": round((eq - EQUITY_START) / EQUITY_START * 100, 2),
        "total_trades": trades,
        "wins": w,
        "losses": trades - w,
        "win_rate": round((w / trades) if trades else 0.0, 4),
        "expectancy_r": round(((w / trades) - (1 - w / trades)) if trades else 0.0, 4),
        "fees_paid": round(fee, 2),
        "max_equity": round(hi, 2),
        "min_equity": round(lo, 2),
        "assets_tested": len(sample),
    }


if __name__ == "__main__":
    random.seed(101)
    candles, artifacts = load()
    best = None
    start = time.time()
    for i in range(20):
        strategy = random.choice(["mean_reversion", "trend_momentum", "breakout"])
        p = {
            "strategy": strategy,
            "min_momentum": random.uniform(0.2, 0.8),
            "min_volume_ratio": random.uniform(1.5, 2.9),
            "sma_period": random.choice([20, 25, 30, 35]),
            "ema_trend_period": random.choice([40, 50, 60, 80]),
            "rsi_period": random.choice([10, 14, 18]),
            "rsi_long_min": random.uniform(45, 60),
            "rsi_long_max": random.uniform(70, 85),
            "rsi_short_min": random.uniform(22, 35),
            "rsi_short_max": random.uniform(55, 70),
            "atr_period": random.choice([10, 14]),
            "min_atr_pct": random.uniform(0.002, 0.005),
            "tp_atr_mult": random.uniform(2.2, 3.5),
            "sl_atr_mult": random.uniform(0.85, 1.0),
            "cooldown_bars": random.choice([3, 4, 5, 6]),
            "max_positions": random.choice([2, 3]),
            "base_size_pct": random.uniform(8.0, 14.0),
            "leverage_scale": random.uniform(6.0, 11.0),
            "max_leverage": random.choice([5, 6]),
            "max_notional_per_trade": random.uniform(75.0, 115.0),
            "min_tp_pct": random.uniform(1.0, 1.8),
            "max_tp_pct": random.uniform(3.0, 5.2),
            "mean_reversion_threshold": random.uniform(1.8, 2.5),
            "seed": random.randint(1, 999999),
        }
        if best and random.random() < 0.5:
            p = {k: (v * random.uniform(0.9, 1.1) if isinstance(v, (int, float)) and k not in {"strategy", "seed"} else v) for k, v in best["params"].items()}
            p["seed"] = random.randint(1, 999999)
        wf_results = []
        for w in range(WINDOWS):
            wf_results.append(run(window_candles(candles, w), artifacts, p))
        full = run(candles, artifacts, p)
        consistency = sum(1 for r in wf_results if r["target_met"] and r["min_equity"] >= EQUITY_START and r["expectancy_r"] >= 0)
        safe_windows = consistency
        all_pass = consistency == WINDOWS
        min_equity = min(r["final_equity"] for r in wf_results)
        min_window_min = min(r["min_equity"] for r in wf_results)
        fee_pen = 0.05 * max(full["fees_paid"], 0)
        score = (
            full["return_pct"]
            + 300.0 * int(full["target_met"])
            + 150.0 * consistency
            + 120.0 * safe_windows
            + 20.0 * max(full["expectancy_r"], 0)
            - fee_pen
            - 60.0 * max(EQUITY_START - min_equity, 0.0)
            - 40.0 * max(EQUITY_START - min_window_min, 0.0)
        )
        status = "TARGET" if full["target_met"] else "miss"
        print(f"[{i+1}/20] score={score:.2f} return={full['return_pct']}% target={status} consistency={consistency}/{WINDOWS} min_equity={min_equity:.2f} strategy={strategy}")
        if all_pass:
            print("  ALL_PASS")
        if best is None or score > best["score"]:
            best = {"score": score, "params": p, "result": full, "walkforward": wf_results}
            print(" NEW_BEST")
    print(f"Runtime {(time.time()-start)/60:.2f} min")
    print("Best full:", json.dumps(best["result"], indent=2, default=str))
    print("Best WF:", json.dumps(best["walkforward"], indent=2, default=str))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(best, f, indent=2, default=str)
    print("Wrote", OUT)
