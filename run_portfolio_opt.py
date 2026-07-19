"""
Shared-equity portfolio backtest across ALL cached Blofin assets.
Goal: $40 -> >= $120 in one month with one config trading the full board at once.
"""
from __future__ import annotations

import json
import os
import pickle
import random
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Any

import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "data", "candle_cache.pkl")
OUT = os.path.join(ROOT, "data", "portfolio_opt_results.json")
WINNERS = os.path.join(ROOT, "data", "portfolio_120_winners.json")
EQUITY_START = 40.0
TARGET = 120.0


def load_cache() -> dict[str, list[dict[str, float]]]:
    with open(CACHE, "rb") as f:
        cache = pickle.load(f)
    return cache.get("candles", {})


def build_arrays(candles_by_asset: dict[str, list[dict[str, float]]]) -> dict[str, Any]:
    maps: dict[str, dict[int, dict[str, float]]] = {}
    all_ts: set[int] = set()
    for inst, rows in candles_by_asset.items():
        m: dict[int, dict[str, float]] = {}
        for r in rows:
            ts = int(r["ts"])
            m[ts] = r
            all_ts.add(ts)
        if len(m) >= 100:
            maps[inst] = m
    timeline = sorted(all_ts)
    assets = sorted(maps.keys())
    n_a, n_t = len(assets), len(timeline)
    ts_index = {ts: i for i, ts in enumerate(timeline)}

    close = np.full((n_a, n_t), np.nan, dtype=np.float64)
    high = np.full((n_a, n_t), np.nan, dtype=np.float64)
    low = np.full((n_a, n_t), np.nan, dtype=np.float64)
    vol = np.full((n_a, n_t), np.nan, dtype=np.float64)

    for ai, inst in enumerate(assets):
        for ts, c in maps[inst].items():
            ti = ts_index[ts]
            close[ai, ti] = float(c["close"])
            high[ai, ti] = float(c["high"])
            low[ai, ti] = float(c["low"])
            vol[ai, ti] = float(c["volume"])

    return {
        "assets": assets,
        "timeline": timeline,
        "close": close,
        "high": high,
        "low": low,
        "vol": vol,
    }


def rolling_mean(x: np.ndarray, period: int) -> np.ndarray:
    """Rolling mean along axis=1; NaN if window incomplete or any NaN in window."""
    n_a, n_t = x.shape
    out = np.full_like(x, np.nan)
    if period <= 0 or period > n_t:
        return out
    # Replace NaN with 0 for cumsum, track valid counts
    valid = np.isfinite(x).astype(np.float64)
    x0 = np.where(np.isfinite(x), x, 0.0)
    cs = np.cumsum(x0, axis=1)
    cv = np.cumsum(valid, axis=1)
    cs_pad = np.concatenate([np.zeros((n_a, 1)), cs], axis=1)
    cv_pad = np.concatenate([np.zeros((n_a, 1)), cv], axis=1)
    for t in range(period - 1, n_t):
        s = cs_pad[:, t + 1] - cs_pad[:, t + 1 - period]
        c = cv_pad[:, t + 1] - cv_pad[:, t + 1 - period]
        ok = c == period
        out[ok, t] = s[ok] / period
    return out


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    prev = np.concatenate([close[:, :1], close[:, :-1]], axis=1)
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev), np.abs(low - prev)))
    tr[~np.isfinite(high) | ~np.isfinite(low) | ~np.isfinite(close)] = np.nan
    # first bar of each series with no prev: use high-low only when close finite
    return tr


def pick_params(rng: random.Random, aggressive: bool = False) -> dict[str, Any]:
    strategy = rng.choice(["mean_reversion", "trend_momentum", "breakout", "mean_reversion", "trend_momentum"])
    if aggressive:
        params: dict[str, Any] = {
            "strategy": strategy,
            "sma_period": rng.choice([12, 16, 20, 24, 25, 30]),
            "atr_period": rng.choice([8, 10, 14]),
            "cooldown_bars": rng.choice([0, 0, 1, 2]),
            "base_size_pct": rng.uniform(8.0, 22.0),
            "leverage_scale": rng.uniform(4.0, 12.0),
            "max_leverage": rng.choice([6, 8, 10, 12, 15]),
            "max_notional_per_trade": rng.uniform(60.0, 280.0),
            "sl_atr_mult": rng.uniform(0.45, 1.35),
            "tp_atr_mult": rng.uniform(2.2, 6.5),
            "min_volume_ratio": rng.uniform(0.7, 2.2),
            "fee_rate": rng.uniform(0.0004, 0.0008),
            "max_open_trades": rng.choice([8, 10, 12, 16, 20, 24]),
            "max_new_per_bar": rng.choice([2, 3, 4, 5, 6, 8]),
            "min_momentum_pct": rng.uniform(0.15, 1.8),
            "seed": rng.randint(1, 10**9),
        }
    else:
        params = {
            "strategy": strategy,
            "sma_period": rng.choice([12, 16, 20, 24, 30]),
            "atr_period": rng.choice([8, 10, 14]),
            "cooldown_bars": rng.choice([0, 1, 2, 3]),
            "base_size_pct": rng.uniform(4.0, 14.0),
            "leverage_scale": rng.uniform(4.0, 12.0),
            "max_leverage": rng.choice([5, 6, 8, 10, 12]),
            "max_notional_per_trade": rng.uniform(40.0, 160.0),
            "sl_atr_mult": rng.uniform(0.5, 1.4),
            "tp_atr_mult": rng.uniform(1.8, 5.5),
            "min_volume_ratio": rng.uniform(0.8, 2.5),
            "fee_rate": rng.uniform(0.0004, 0.0008),
            "max_open_trades": rng.choice([4, 6, 8, 10, 12, 16]),
            "max_new_per_bar": rng.choice([1, 2, 3, 4, 5]),
            "min_momentum_pct": rng.uniform(0.2, 2.0),
            "seed": rng.randint(1, 10**9),
        }
    if strategy == "mean_reversion":
        params["mean_reversion_threshold"] = rng.uniform(1.0, 3.5)
    elif strategy == "trend_momentum":
        params["trend_threshold_pct"] = rng.uniform(0.25, 2.2)
    else:
        params["breakout_lookback"] = rng.choice([8, 12, 18, 24, 36])
        params["breakout_atr_mult"] = rng.uniform(0.4, 1.6)
    return params


def run_portfolio_np(pack: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    close = pack["close"]
    high = pack["high"]
    low = pack["low"]
    vol = pack["vol"]
    n_a, n_t = close.shape

    strategy = params["strategy"]
    sma_period = int(params.get("sma_period", 20))
    atr_period = int(params.get("atr_period", 14))
    cooldown = int(params.get("cooldown_bars", 1))
    fee_rate = float(params.get("fee_rate", 0.0006))
    sl_atr_mult = float(params.get("sl_atr_mult", 1.0))
    tp_atr_mult = float(params.get("tp_atr_mult", 3.0))
    min_vol = float(params.get("min_volume_ratio", 1.0))
    max_open = int(params.get("max_open_trades", 8))
    max_new = int(params.get("max_new_per_bar", 2))
    base_size_pct = float(params.get("base_size_pct", 8.0))
    leverage_scale = float(params.get("leverage_scale", 8.0))
    max_leverage = int(params.get("max_leverage", 8))
    max_notional = float(params.get("max_notional_per_trade", 100.0))
    min_mom = float(params.get("min_momentum_pct", 0.5))
    lookback = int(params.get("breakout_lookback", 18))

    sma = rolling_mean(close, sma_period)
    tr = true_range(high, low, close)
    atr = rolling_mean(tr, atr_period)
    vol_sma = rolling_mean(vol, 5)

    # shift vol_sma so ratio uses prior 5-bar avg vs current vol (approx)
    vol_avg = np.concatenate([np.full((n_a, 1), np.nan), vol_sma[:, :-1]], axis=1)

    equity = EQUITY_START
    fee_paid = 0.0
    trades = wins = losses = 0
    max_eq = min_eq = equity
    # open: list of (ai, side_sign, entry, tp, sl, notional)
    open_trades: list[tuple[int, int, float, float, float, float]] = []
    open_ai: set[int] = set()
    last_exit_i = -10**9

    mr_thr = float(params.get("mean_reversion_threshold", 1.5))
    trend_thr = float(params.get("trend_threshold_pct", 0.6))
    brk_mult = float(params.get("breakout_atr_mult", 1.0))

    # Precompute rolling max high / min low for breakout (excluding current bar)
    if strategy == "breakout":
        # naive but vectorized per bar slice is ok; use cumulative approach with stride
        roll_high = np.full_like(close, np.nan)
        roll_low = np.full_like(close, np.nan)
        for t in range(lookback, n_t):
            window_h = high[:, t - lookback : t]
            window_l = low[:, t - lookback : t]
            # require all finite in window for that asset
            ok = np.all(np.isfinite(window_h) & np.isfinite(window_l), axis=1)
            roll_high[ok, t] = np.max(window_h[ok], axis=1)
            roll_low[ok, t] = np.min(window_l[ok], axis=1)
    else:
        roll_high = roll_low = None

    for i in range(n_t):
        # exits
        if open_trades:
            still: list[tuple[int, int, float, float, float, float]] = []
            h_i = high[:, i]
            l_i = low[:, i]
            for ai, side, entry, tp, sl, nt in open_trades:
                if not np.isfinite(h_i[ai]) or not np.isfinite(l_i[ai]):
                    still.append((ai, side, entry, tp, sl, nt))
                    continue
                exit_price = None
                if side == 1:
                    if l_i[ai] <= sl:
                        exit_price = sl
                    elif h_i[ai] >= tp:
                        exit_price = tp
                else:
                    if h_i[ai] >= sl:
                        exit_price = sl
                    elif l_i[ai] <= tp:
                        exit_price = tp
                if exit_price is None:
                    still.append((ai, side, entry, tp, sl, nt))
                    continue
                pnl = nt * (side * (exit_price - entry) / max(entry, 1e-9)) - abs(nt) * fee_rate
                equity = max(0.05, equity + pnl)
                fee_paid += abs(nt) * fee_rate
                trades += 1
                if pnl >= 0:
                    wins += 1
                else:
                    losses += 1
                open_ai.discard(ai)
                last_exit_i = i
            open_trades = still

        max_eq = max(max_eq, equity)
        min_eq = min(min_eq, equity)
        if equity <= 0.1:
            break

        if i - last_exit_i < cooldown:
            continue
        if len(open_trades) >= max_open:
            continue

        c = close[:, i]
        s = sma[:, i]
        a = atr[:, i]
        v = vol[:, i]
        va = vol_avg[:, i]
        valid = np.isfinite(c) & np.isfinite(s) & np.isfinite(a) & (a > 0) & np.isfinite(v) & np.isfinite(va) & (va > 1e-9)
        vol_ratio = np.where(valid, v / va, 0.0)
        valid &= vol_ratio >= min_vol

        side_arr = np.zeros(n_a, dtype=np.int8)
        score = np.zeros(n_a, dtype=np.float64)

        if strategy == "mean_reversion":
            deviation = np.where(valid, (c - s) / s * 100.0, 0.0)
            long_m = valid & (deviation <= -mr_thr)
            short_m = valid & (deviation >= mr_thr)
            side_arr[long_m] = 1
            side_arr[short_m] = -1
            score = np.abs(deviation)
        elif strategy == "trend_momentum":
            move = np.where(valid, (c - s) / s * 100.0, 0.0)
            long_m = valid & (move >= trend_thr)
            short_m = valid & (move <= -trend_thr)
            side_arr[long_m] = 1
            side_arr[short_m] = -1
            score = np.abs(move)
        else:
            assert roll_high is not None and roll_low is not None
            wh = roll_high[:, i]
            wl = roll_low[:, i]
            buf = a * brk_mult
            ok = valid & np.isfinite(wh) & np.isfinite(wl)
            long_m = ok & (c > wh + buf)
            short_m = ok & (c < wl - buf)
            side_arr[long_m] = 1
            side_arr[short_m] = -1
            score = np.zeros(n_a)
            score[long_m] = (c[long_m] - wh[long_m]) / np.maximum(c[long_m], 1e-9) * 100.0
            score[short_m] = (wl[short_m] - c[short_m]) / np.maximum(c[short_m], 1e-9) * 100.0

        mask = (side_arr != 0) & (score >= min_mom)
        if open_ai:
            for ai in open_ai:
                mask[ai] = False
        idxs = np.flatnonzero(mask)
        if idxs.size == 0:
            continue

        # rank by score desc
        order = idxs[np.argsort(score[idxs])[::-1]]
        slots = min(max_new, max_open - len(open_trades))
        margin = equity * base_size_pct / 100.0
        lev = max(min(int(equity / max(leverage_scale, 0.01)), max_leverage), 2)
        nt = min(margin * lev, max_notional)
        if nt <= 1:
            continue

        for ai in order[:slots]:
            side = int(side_arr[ai])
            entry = float(c[ai])
            aa = float(a[ai])
            tp_dist = aa * tp_atr_mult
            sl_dist = aa * sl_atr_mult
            if tp_dist <= 0 or sl_dist <= 0:
                continue
            tp = entry + tp_dist if side == 1 else entry - tp_dist
            sl = entry - sl_dist if side == 1 else entry + sl_dist
            open_trades.append((ai, side, entry, tp, sl, nt))
            open_ai.add(ai)
            if len(open_trades) >= max_open:
                break

    win_rate = (wins / trades) if trades else 0.0
    expectancy = ((win_rate * 2.0) - ((1 - win_rate) * 1.0)) if trades else 0.0
    return {
        "final_equity": round(equity, 2),
        "return_pct": round((equity - EQUITY_START) / EQUITY_START * 100.0, 2),
        "total_trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round(win_rate, 4),
        "expectancy_r": round(expectancy, 4),
        "fees_paid": round(fee_paid, 2),
        "max_equity": round(max_eq, 2),
        "min_equity": round(min_eq, 2),
        "target_met": equity >= TARGET,
        "open_left": len(open_trades),
        "assets": n_a,
        "bars": n_t,
    }


def score_result(res: dict[str, Any]) -> float:
    eq = float(res.get("final_equity", EQUITY_START) or EQUITY_START)
    target_ratio = eq / TARGET
    exp = float(res.get("expectancy_r", 0.0) or 0.0)
    min_eq = float(res.get("min_equity", EQUITY_START) or EQUITY_START)
    trades = int(res.get("total_trades", 0) or 0)
    score = 50.0 * target_ratio + 20.0 * max(exp, 0.0) + min(trades, 200) * 0.03
    if min_eq < 15:
        score -= 25
    if eq < EQUITY_START:
        score -= (EQUITY_START - eq)
    if eq >= TARGET:
        score += 100
    return score


# Module-level pack for worker processes
_PACK: dict[str, Any] | None = None


def _init_worker(pack: dict[str, Any]) -> None:
    global _PACK
    _PACK = pack


def _eval_trial(params: dict[str, Any]) -> dict[str, Any]:
    assert _PACK is not None
    res = run_portfolio_np(_PACK, params)
    res["score"] = score_result(res)
    res["params"] = params
    return res


def main() -> None:
    rng = random.Random(42)
    print("Loading cache...", flush=True)
    candles = load_cache()
    print(f"Loaded {len(candles)} assets", flush=True)
    pack = build_arrays(candles)
    print(f"Timeline bars={len(pack['timeline'])} tradable_assets={len(pack['assets'])}", flush=True)

    seed_params: list[dict[str, Any]] = []
    shortlist_path = os.path.join(ROOT, "data", "target_passing_shortlist.json")
    if os.path.exists(shortlist_path):
        payload = json.loads(open(shortlist_path, encoding="utf-8").read())
        for e in payload.get("entries") or []:
            p = dict(e.get("params") or {})
            p.pop("inst_id", None)
            p["max_open_trades"] = max(int(p.get("max_open_trades", 6)), 12)
            p["max_new_per_bar"] = max(int(p.get("max_new_per_bar", 2)), 4)
            p["min_momentum_pct"] = float(p.get("min_momentum_pct", 0.8) or 0.8)
            seed_params.append(p)

    start = time.time()
    n_random = 80
    n_aggr = 100
    trials = (
        seed_params
        + [pick_params(rng, aggressive=False) for _ in range(n_random)]
        + [pick_params(rng, aggressive=True) for _ in range(n_aggr)]
    )
    print(f"Trials={len(trials)} (seed={len(seed_params)} random={n_random} aggressive={n_aggr})", flush=True)

    results: list[dict[str, Any]] = []
    winners: list[dict[str, Any]] = []
    best_eq = EQUITY_START

    workers = max(1, min(6, (os.cpu_count() or 4) - 1))
    print(f"Running with {workers} workers...", flush=True)
    done = 0
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(pack,)) as ex:
        futs = {ex.submit(_eval_trial, p): i for i, p in enumerate(trials)}
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            done += 1
            if res["final_equity"] > best_eq:
                best_eq = res["final_equity"]
            if res["target_met"]:
                winners.append(res)
                print(
                    f"[{done}/{len(trials)}] TARGET HIT equity={res['final_equity']} "
                    f"trades={res['total_trades']} strat={res['params'].get('strategy')}",
                    flush=True,
                )
            elif done % 10 == 0 or done == len(trials):
                print(
                    f"[{done}/{len(trials)}] best={best_eq:.2f} winners={len(winners)} "
                    f"last={res['final_equity']:.2f} trades={res['total_trades']} "
                    f"strat={res['params'].get('strategy')}",
                    flush=True,
                )

    results.sort(key=lambda r: r.get("score", 0), reverse=True)
    winners.sort(key=lambda r: r.get("final_equity", 0), reverse=True)

    if not winners:
        print("No winner yet — refining top configs...", flush=True)
        top = results[:10]
        refine: list[dict[str, Any]] = []
        for base in top:
            bp = dict(base["params"])
            for _ in range(10):
                p = dict(bp)
                p["base_size_pct"] = min(24.0, max(4.0, float(p["base_size_pct"]) * rng.uniform(0.85, 1.45)))
                p["tp_atr_mult"] = min(7.0, max(1.5, float(p["tp_atr_mult"]) * rng.uniform(0.85, 1.45)))
                p["sl_atr_mult"] = min(1.6, max(0.35, float(p["sl_atr_mult"]) * rng.uniform(0.8, 1.25)))
                p["max_open_trades"] = int(max(6, min(28, int(p["max_open_trades"]) + rng.choice([-2, 0, 2, 4, 6]))))
                p["max_new_per_bar"] = int(max(2, min(10, int(p.get("max_new_per_bar", 2)) + rng.choice([-1, 0, 1, 2, 3]))))
                p["max_notional_per_trade"] = min(320.0, max(40.0, float(p["max_notional_per_trade"]) * rng.uniform(0.8, 1.5)))
                p["min_momentum_pct"] = min(3.0, max(0.05, float(p.get("min_momentum_pct", 0.5)) * rng.uniform(0.6, 1.4)))
                p["cooldown_bars"] = int(max(0, min(3, int(p.get("cooldown_bars", 1)) + rng.choice([-1, 0, 0, 1]))))
                p["seed"] = rng.randint(1, 10**9)
                refine.append(p)
        done = 0
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker, initargs=(pack,)) as ex:
            futs = {ex.submit(_eval_trial, p): i for i, p in enumerate(refine)}
            for fut in as_completed(futs):
                res = fut.result()
                results.append(res)
                done += 1
                if res["final_equity"] > best_eq:
                    best_eq = res["final_equity"]
                if res["target_met"]:
                    winners.append(res)
                    print(f"[refine {done}/{len(refine)}] TARGET HIT equity={res['final_equity']}", flush=True)
                elif done % 10 == 0 or done == len(refine):
                    print(f"[refine {done}/{len(refine)}] best={best_eq:.2f} winners={len(winners)}", flush=True)

    results.sort(key=lambda r: r.get("score", 0), reverse=True)
    winners.sort(key=lambda r: r.get("final_equity", 0), reverse=True)

    out = {
        "target": TARGET,
        "equity_start": EQUITY_START,
        "assets": len(pack["assets"]),
        "bars": len(pack["timeline"]),
        "tested": len(results),
        "winners": len(winners),
        "best_equity": results[0]["final_equity"] if results else EQUITY_START,
        "top": results[:30],
        "winning_configs": winners[:20],
        "runtime_min": round((time.time() - start) / 60.0, 2),
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    with open(WINNERS, "w", encoding="utf-8") as f:
        json.dump({"count": len(winners), "winners": winners[:20]}, f, indent=2)

    print("==== RESULT ====", flush=True)
    print(f"best_equity={out['best_equity']} winners={len(winners)} tested={len(results)}", flush=True)
    if winners:
        print("WINNER:", winners[0], flush=True)
    else:
        print("NO winner yet. Top3:", flush=True)
        for r in results[:3]:
            print(
                {
                    "final_equity": r["final_equity"],
                    "trades": r["total_trades"],
                    "win_rate": r["win_rate"],
                    "strategy": r["params"].get("strategy"),
                    "params": r["params"],
                },
                flush=True,
            )
    print("Wrote", OUT, flush=True)


if __name__ == "__main__":
    main()
