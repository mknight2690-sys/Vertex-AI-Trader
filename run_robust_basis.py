from __future__ import annotations
import json, os, pickle, random, time
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "data", "candle_cache.pkl")
OUT = os.path.join(ROOT, "data", "robust_basis_results.json")


def load_candle_cache() -> tuple[dict[str, list[dict[str, float]]], dict[str, dict[str, Any]]]:
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    candles = cache.get("candles", {})
    raw_artifacts = cache.get("artifacts", {})
    if isinstance(raw_artifacts, dict):
        artifacts = {str(i.get("instId", "")): dict(i) for i in raw_artifacts.values()}
    else:
        artifacts = {str(i.get("instId", "")): dict(i) for i in raw_artifacts}
    return candles, artifacts


def fetch_live_candles_from_official(max_assets: int | None = None):
    from blofin_client import BlofinClient
    client = BlofinClient()
    backtest_days = 30
    bar = "1h"
    limit = 1440
    horizon_ms = int(time.time() * 1000) - backtest_days * 24 * 3600 * 1000
    rows = client.get_instruments()
    artifacts = {str(i.get("instId", "")): dict(i) for i in rows}
    usdt_swaps = sorted(
        {
            iid
            for iid, row in artifacts.items()
            if iid.endswith("-USDT") and str(row.get("state", "")).lower() in ("live", "trading", "")
        }
    )
    if max_assets is not None:
        usdt_swaps = usdt_swaps[:max_assets]
    cache: dict[str, Any] = {}
    for idx, inst_id in enumerate(usdt_swaps, 1):
        raw_rows = client.get_candles(inst_id, bar, str(limit))
        candles = []
        seen = set()
        for r in raw_rows:
            ts = int(r[0])
            if ts in seen:
                continue
            seen.add(ts)
            if ts >= horizon_ms:
                candles.append(
                    {
                        "ts": ts,
                        "open": float(r[1]),
                        "high": float(r[2]),
                        "low": float(r[3]),
                        "close": float(r[4]),
                        "volume": float(r[5]),
                    }
                )
        candles.sort(key=lambda x: x["ts"])
        if len(candles) >= 50:
            cache[inst_id] = candles
        print(f"Live {idx}/{len(usdt_swaps)} {inst_id} candles={len(candles)}")
        time.sleep(0.25)
    return cache, artifacts


def sma(candles, i: int, p: int):
    if i < p:
        return None
    return sum(candles[j]["close"] for j in range(i - p, i)) / p


def compute_atr(candles, i, period):
    if i < period + 1:
        return None
    trs = []
    for j in range(i - period + 1, i + 1):
        high = candles[j]["high"]
        low = candles[j]["low"]
        prev_close = candles[j - 1]["close"]
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
    return sum(trs) / len(trs)


def compute_vol_ratio(candles, i: int) -> float:
    if i < 5:
        return 0.0
    recent = [candles[j]["volume"] for j in range(i - 5, i)]
    avg = sum(recent) / len(recent)
    return float(candles[i]["volume"]) / avg if avg > 1e-9 else 0.0


def notional(equity, base_size_pct, leverage_scale, max_notional_per_trade, max_leverage):
    margin = equity * base_size_pct / 100.0
    lev = max(min(int(equity / max(leverage_scale, 0.01)), max_leverage), 2)
    return min(margin * lev, max_notional_per_trade)


def run_backtest_on_candles(candles, artifacts, params):
    inst_id = params["inst_id"]
    strategy = params.get("strategy", "mean_reversion")
    if len(candles) < 100:
        return {
            "inst_id": inst_id, "strategy": strategy,
            "final_equity": 40.0, "return_pct": 0.0, "total_trades": 0,
            "wins": 0, "losses": 0, "win_rate": 0.0, "expectancy_r": 0.0,
            "fees_paid": 0.0, "max_equity": 40.0, "min_equity": 40.0,
        }

    equity = 40.0
    trades = 0
    wins = 0
    losses = 0
    fee_paid = 0.0
    max_equity = equity
    min_equity = equity
    atr_period = int(params.get("atr_period", 14))
    open_trades: list[dict[str, Any]] = []
    last_exit = -10**9
    best_stats = None

    for i in range(len(candles)):
        for trade in list(open_trades):
            side = trade["side"]
            entry = trade["entry"]
            tp = trade["tp_price"]
            sl = trade["sl_price"]
            high = candles[i]["high"]
            low = candles[i]["low"]
            exit_price, reason = None, ""
            if side == "long":
                if low <= sl:
                    exit_price, reason = sl, "sl"
                elif high >= tp:
                    exit_price, reason = tp, "tp"
            else:
                if high >= sl:
                    exit_price, reason = sl, "sl"
                elif low <= tp:
                    exit_price, reason = tp, "tp"
            if exit_price is not None:
                direction = 1 if side == "long" else -1
                price_move = direction * (exit_price - entry)
                pnl = trade["notional"] * (price_move / max(entry, 1e-9)) - abs(trade["notional"]) * 0.0012
                equity += pnl
                fee_paid += abs(trade["notional"]) * 0.0012
                trades += 1
                if pnl >= 0:
                    wins += 1
                else:
                    losses += 1
                open_trades.remove(trade)
                last_exit = i
                if best_stats is None or pnl > best_stats["pnl"]:
                    best_stats = {"pnl": pnl, "reason": reason}

        equity = max(0.05, equity)
        max_equity = max(max_equity, equity)
        min_equity = min(min_equity, equity)
        if i - last_exit < int(params.get("cooldown_bars", 3)):
            continue

        side = None
        if strategy == "mean_reversion":
            sma_now = sma(candles, i, int(params.get("sma_period", 20)))
            if sma_now is None or sma_now <= 0:
                continue
            deviation = (candles[i]["close"] - sma_now) / sma_now * 100.0
            if abs(deviation) < float(params.get("mean_reversion_threshold", 1.5)):
                continue
            side = "long" if deviation < 0 else "short"
        elif strategy == "trend_momentum":
            sma_now = sma(candles, i, int(params.get("sma_period", 20)))
            if sma_now is None or sma_now <= 0:
                continue
            move = (candles[i]["close"] - sma_now) / sma_now * 100.0
            if move < float(params.get("trend_threshold_pct", 1.0)):
                continue
            side = "long" if move > 0 else "short"
        elif strategy == "breakout":
            lookback = int(params.get("breakout_lookback", 20))
            if i < lookback:
                continue
            window_high = max(candles[j]["high"] for j in range(i - lookback, i))
            window_low = min(candles[j]["low"] for j in range(i - lookback, i))
            atr = compute_atr(candles, i, atr_period)
            if atr is None or atr <= 0:
                continue
            buffer = atr * float(params.get("breakout_atr_mult", 1.0))
            if candles[i]["close"] > window_high + buffer:
                side = "long"
            elif candles[i]["close"] < window_low - buffer:
                side = "short"
        else:
            continue

        if side is None:
            continue
        if len(open_trades) >= 2:
            continue
        vol_ratio = compute_vol_ratio(candles, i)
        if vol_ratio < float(params.get("min_volume_ratio", 1.0)):
            continue
        atr = compute_atr(candles, i, atr_period)
        if atr is None or atr <= 0:
            continue
        nt = notional(
            equity,
            params.get("base_size_pct", 8.0),
            params.get("leverage_scale", 10.0),
            params.get("max_notional_per_trade", 100.0),
            params.get("max_leverage", 6),
        )
        tp_dist = atr * params.get("tp_atr_mult", 2.0 if strategy == "breakout" else 1.8 if strategy == "trend_momentum" else 2.2)
        sl_dist = atr * params.get("sl_atr_mult", 1.0)
        entry = candles[i]["close"]
        if sl_dist <= 0 or tp_dist <= 0:
            continue
        if side == "long" and candles[i]["close"] <= entry - sl_dist:
            continue
        if side == "short" and candles[i]["close"] >= entry + sl_dist:
            continue
        tp_price = entry + tp_dist if side == "long" else entry - tp_dist
        sl_price = entry - sl_dist if side == "long" else entry + sl_dist
        open_trades.append(
            {
                "side": side,
                "entry": entry,
                "tp_price": tp_price,
                "sl_price": sl_price,
                "notional": nt,
                "contract_value": 1.0,
            }
        )

    win_rate = (wins / trades) if trades else 0.0
    expectancy = ((win_rate * 2.0) - ((1 - win_rate) * 1.0)) if trades else 0.0
    return {
        "inst_id": inst_id,
        "strategy": strategy,
        "final_equity": round(equity, 2),
        "return_pct": round((equity - 40.0) / 40.0 * 100, 2),
        "total_trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round(win_rate, 4),
        "expectancy_r": round(expectancy, 4),
        "fees_paid": round(fee_paid, 2),
        "max_equity": round(max_equity, 2),
        "min_equity": round(min_equity, 2),
        "best_stats": best_stats,
    }


def pick_random_params(inst_id: str) -> dict[str, Any]:
    strategy = random.choice(["mean_reversion", "mean_reversion", "trend_momentum", "breakout"])
    base = {
        "inst_id": inst_id,
        "strategy": strategy,
        "sma_period": random.choice([20, 25, 30, 35]),
        "atr_period": random.choice([10, 14]),
        "cooldown_bars": random.choice([2, 3, 4, 5]),
        "base_size_pct": random.uniform(5.0, 14.0),
        "leverage_scale": random.uniform(6.0, 14.0),
        "max_leverage": random.choice([5, 6, 7]),
        "max_notional_per_trade": random.uniform(60.0, 140.0),
        "sl_atr_mult": random.uniform(0.7, 1.3),
        "tp_atr_mult": random.uniform(1.8, 4.2),
        "min_volume_ratio": random.uniform(1.1, 3.0),
        "seed": random.randint(1, 999999),
    }
    if strategy == "mean_reversion":
        base["mean_reversion_threshold"] = random.uniform(1.3, 3.2)
    elif strategy == "trend_momentum":
        base["trend_threshold_pct"] = random.uniform(0.4, 2.6)
        base["tp_trail_r_mult"] = random.uniform(1.4, 3.8)
    else:
        base["breakout_lookback"] = random.choice([12, 18, 24, 36])
        base["breakout_atr_mult"] = random.uniform(0.6, 1.4)
    return base


def pick_random_ensemble(inst_id: str) -> dict[str, Any]:
    strategies = random.sample(["mean_reversion", "trend_momentum", "breakout"], k=random.randint(2, 3))
    members = []
    for strategy in strategies:
        if strategy == "mean_reversion":
            members.append(
                {
                    "strategy": "mean_reversion",
                    "sma_period": random.choice([20, 25, 30, 35]),
                    "mean_reversion_threshold": random.uniform(1.3, 3.2),
                    "atr_period": random.choice([10, 14]),
                }
            )
        elif strategy == "trend_momentum":
            members.append(
                {
                    "strategy": "trend_momentum",
                    "sma_period": random.choice([20, 25, 30, 35]),
                    "trend_threshold_pct": random.uniform(0.4, 2.6),
                    "tp_trail_r_mult": random.uniform(1.4, 3.8),
                    "atr_period": random.choice([10, 14]),
                }
            )
        else:
            members.append(
                {
                    "strategy": "breakout",
                    "breakout_lookback": random.choice([12, 18, 24, 36]),
                    "breakout_atr_mult": random.uniform(0.6, 1.4),
                    "atr_period": random.choice([10, 14]),
                }
            )
    return {
        "inst_id": inst_id,
        "strategy": "ensemble",
        "ensemble": members,
        "ensemble_mode": random.choice(["majority", "unanimous", "any"]),
        "base_size_pct": random.uniform(6.0, 13.0),
        "leverage_scale": random.uniform(7.0, 13.0),
        "max_leverage": random.choice([5, 6, 7]),
        "max_notional_per_trade": random.uniform(70.0, 130.0),
        "sl_atr_mult": random.uniform(0.7, 1.2),
        "tp_atr_mult": random.uniform(1.8, 3.8),
        "min_volume_ratio": random.uniform(1.1, 2.6),
        "cooldown_bars": random.choice([2, 3, 4]),
        "seed": random.randint(1, 999999),
    }


def score_result(res: dict[str, Any]) -> float:
    equity = float(res.get("final_equity", 40.0) or 40.0)
    target_ratio = equity / 120.0
    expectancy = float(res.get("expectancy_r", 0.0) or 0.0)
    max_equity = float(res.get("max_equity", 40.0) or 40.0)
    min_equity = float(res.get("min_equity", 40.0) or 40.0)
    drawdown_penalty = 0.0
    if max_equity > 40.0:
        drawdown_penalty = max(0.0, (max_equity - min_equity) / max(max_equity, 1e-9)) * 4.0
    stability_penalty = 0.0
    if min_equity < 20.0:
        stability_penalty += 20.0
    if equity < 40.0:
        stability_penalty += (40.0 - equity) * 1.5
    trade_bonus = min(res.get("total_trades", 0), 80) * 0.05
    base = 40.0 * target_ratio + 18.0 * max(expectancy, 0.05 * target_ratio)
    return base - drawdown_penalty - stability_penalty + trade_bonus


if __name__ == "__main__":
    random.seed(111)
    try:
        candles, artifacts = load_candle_cache()
    except Exception as exc:
        print(f"Local cache unavailable, falling back to official live fetch: {exc}")
        candles, artifacts = fetch_live_candles_from_official(max_assets=485)
    inst_ids = list(candles.keys())
    results: list[dict[str, Any]] = []
    start = time.time()
    for idx, inst_id in enumerate(inst_ids, 1):
        param_sets = [pick_random_params(inst_id) for _ in range(12)] + [pick_random_ensemble(inst_id) for _ in range(8)]
        for p in param_sets:
            res = run_backtest_on_candles(candles.get(inst_id, []), artifacts, p)
            res["score"] = score_result(res)
            results.append(res)
        if idx % 50 == 0 or idx == len(inst_ids):
            best_equity = max(r.get("final_equity", 40.0) for r in results) if results else 40.0
            print(
                f"[{idx}/{len(inst_ids)}] best={best_equity:.2f} target_passing="
                f"{sum(1 for r in results if float(r.get('final_equity', 40.0) or 40.0) >= 120.0)} passing="
                f"{sum(1 for r in results if float(r.get('final_equity', 40.0) or 40.0) >= 40.0)}"
            )
    results.sort(key=lambda x: x.get("score", 0), reverse=True)
    print("Top10:")
    for r in results[:10]:
        print(r)
    out = {
        "top": results[:100],
        "tested": len(results),
        "passing_120": sum(1 for r in results if float(r.get("final_equity", 40.0) or 40.0) >= 120.0),
        "avg_final_equity": round(
            sum(float(r.get("final_equity", 40.0) or 40.0) for r in results) / max(len(results), 1), 4
        ),
        "best_params_by_asset": {
            inst_id: next((r for r in results if r.get("inst_id") == inst_id), {}).get("params")
            for inst_id in inst_ids
        },
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, default=str)
    print(f"Runtime {(time.time()-start)/60:.2f} min")
    print("Wrote", OUT)
