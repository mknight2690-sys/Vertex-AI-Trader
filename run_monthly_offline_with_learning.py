"""
Monthly offline backtest: current $880.74 params + persistent learning logic.
Uses a COPY of live learning_memory.json — never writes to live demo files.
Does not start/stop the demo agent.
"""
from __future__ import annotations

import json
import logging
import pickle
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

import run_portfolio_opt as rpo
from learning_engine import LearningEngine, TradePattern
from run_portfolio_opt import (
    build_arrays,
    rolling_mean,
    true_range,
)

ROOT = Path(__file__).resolve().parent
CACHE_3M = ROOT / "data" / "candle_cache_3m.pkl"
BEST = ROOT / "data" / "portfolio_best_for_live.json"
LIVE_MEMORY = ROOT / "data" / "learning_memory.json"
OUT = ROOT / "data" / "monthly_offline_with_learning.json"

logging.getLogger("LearningEngine").setLevel(logging.WARNING)


def load_params() -> tuple[dict[str, Any], float]:
    payload = json.loads(BEST.read_text(encoding="utf-8"))
    best = payload["best"]
    params = dict(best["params"])
    for k in ("final_equity", "passing_score", "horizon_days", "inst_id"):
        params.pop(k, None)
    return params, float(best.get("final_equity") or 0)


def load_3m() -> dict[str, list[dict[str, float]]]:
    with open(CACHE_3M, "rb") as f:
        return (pickle.load(f) or {}).get("candles") or {}


def month_windows(
    candles: dict[str, list[dict[str, float]]], months: int = 3
) -> list[tuple[str, dict[str, list[dict[str, float]]]]]:
    max_ts = 0
    for rows in candles.values():
        if rows:
            max_ts = max(max_ts, int(rows[-1]["ts"]))
    day_ms = 24 * 3600 * 1000
    out = []
    for m in range(1, months + 1):
        end = max_ts - (months - m) * 30 * day_ms
        start = end - 30 * day_ms
        sliced: dict[str, list[dict[str, float]]] = {}
        for inst, rows in candles.items():
            kept = [r for r in rows if start <= int(r["ts"]) <= end]
            if len(kept) >= 100:
                sliced[inst] = kept
        out.append((f"month_{m}", sliced))
    return out


def make_learning_engine(seed_live: bool) -> LearningEngine:
    tmp = Path(tempfile.mkdtemp(prefix="vertex_learn_bt_"))
    if seed_live and LIVE_MEMORY.exists():
        shutil.copy2(LIVE_MEMORY, tmp / "learning_memory.json")
    else:
        (tmp / "learning_memory.json").write_text(
            json.dumps({"trades": [], "asset_behavior": {}}), encoding="utf-8"
        )
    eng = LearningEngine(tmp)
    # Never persist backtest mutations to disk mid-run (keep memory in RAM only).
    eng._save = lambda: None  # type: ignore[method-assign]
    return eng


def run_with_learning(
    pack: dict[str, Any],
    params: dict[str, Any],
    learn: LearningEngine,
    start_equity: float = 40.0,
) -> dict[str, Any]:
    """Sequential portfolio sim matching offline params + live learning adjustments."""
    close = pack["close"]
    high = pack["high"]
    low = pack["low"]
    vol = pack["vol"]
    assets: list[str] = pack["assets"]
    n_a, n_t = close.shape

    strategy = params["strategy"]
    sma_period = int(params.get("sma_period", 20))
    atr_period = int(params.get("atr_period", 14))
    cooldown = int(params.get("cooldown_bars", 0))
    fee_rate = float(params.get("fee_rate", 0.0006))
    sl_atr_mult = float(params.get("sl_atr_mult", 1.0))
    tp_atr_mult = float(params.get("tp_atr_mult", 3.0))
    min_vol = float(params.get("min_volume_ratio", 1.0))
    max_open = int(params.get("max_open_trades", 8))
    max_new = int(params.get("max_new_per_bar", 1))
    base_size_pct = float(params.get("base_size_pct", 8.0))
    leverage_scale = float(params.get("leverage_scale", 8.0))
    max_leverage = int(params.get("max_leverage", 8))
    max_notional = float(params.get("max_notional_per_trade", 100.0))
    min_mom = float(params.get("min_momentum_pct", 0.5))
    lookback = int(params.get("breakout_lookback", 18))
    mr_thr = float(params.get("mean_reversion_threshold", 1.5))
    trend_thr = float(params.get("trend_threshold_pct", 0.6))
    brk_mult = float(params.get("breakout_atr_mult", 1.0))

    sma = rolling_mean(close, sma_period)
    tr = true_range(high, low, close)
    atr = rolling_mean(tr, atr_period)
    vol_sma = rolling_mean(vol, 5)
    vol_avg = np.concatenate([np.full((n_a, 1), np.nan), vol_sma[:, :-1]], axis=1)

    if strategy == "breakout":
        roll_high = np.full_like(close, np.nan)
        roll_low = np.full_like(close, np.nan)
        for t in range(lookback, n_t):
            window_h = high[:, t - lookback : t]
            window_l = low[:, t - lookback : t]
            ok = np.all(np.isfinite(window_h) & np.isfinite(window_l), axis=1)
            roll_high[ok, t] = np.max(window_h[ok], axis=1)
            roll_low[ok, t] = np.min(window_l[ok], axis=1)
    else:
        roll_high = roll_low = None

    equity = float(start_equity)
    fee_paid = 0.0
    trades = wins = losses = 0
    max_eq = min_eq = equity
    learn_skips = 0
    learn_takes = 0
    # open: ai, side, entry, tp, sl, notional, pattern_id
    open_trades: list[tuple[int, int, float, float, float, float, str]] = []
    open_ai: set[int] = set()
    last_exit_i = -10**9

    for i in range(n_t):
        # exits
        if open_trades:
            still: list[tuple[int, int, float, float, float, float, str]] = []
            h_i = high[:, i]
            l_i = low[:, i]
            for ai, side, entry, tp, sl, nt, pid in open_trades:
                if not np.isfinite(h_i[ai]) or not np.isfinite(l_i[ai]):
                    still.append((ai, side, entry, tp, sl, nt, pid))
                    continue
                exit_price = None
                reason = "tp"
                if side == 1:
                    if l_i[ai] <= sl:
                        exit_price = sl
                        reason = "sl"
                    elif h_i[ai] >= tp:
                        exit_price = tp
                        reason = "tp"
                else:
                    if h_i[ai] >= sl:
                        exit_price = sl
                        reason = "sl"
                    elif l_i[ai] <= tp:
                        exit_price = tp
                        reason = "tp"
                if exit_price is None:
                    still.append((ai, side, entry, tp, sl, nt, pid))
                    continue
                pnl = nt * (side * (exit_price - entry) / max(entry, 1e-9)) - abs(nt) * fee_rate
                equity = max(0.05, equity + pnl)
                fee_paid += abs(nt) * fee_rate
                trades += 1
                if pnl >= 0:
                    wins += 1
                else:
                    losses += 1
                pnl_pct = side * (exit_price - entry) / max(entry, 1e-9)
                learn.record_trade_exit(pid, float(exit_price), float(pnl_pct), float(pnl), reason)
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
        valid = (
            np.isfinite(c)
            & np.isfinite(s)
            & np.isfinite(a)
            & (a > 0)
            & np.isfinite(v)
            & np.isfinite(va)
            & (va > 1e-9)
        )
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
        for ai in list(open_ai):
            mask[ai] = False
        idxs = np.flatnonzero(mask)
        if idxs.size == 0:
            continue
        order = idxs[np.argsort(score[idxs])[::-1]]
        slots = min(max_new, max_open - len(open_trades))
        opened = 0
        for ai in order:
            if opened >= slots:
                break
            side = int(side_arr[ai])
            direction = "long" if side == 1 else "short"
            sym = assets[ai]
            mom = float(score[ai]) if side == 1 else -float(score[ai])
            # mean-reversion: long when deviation negative
            if strategy == "mean_reversion":
                mom = float((c[ai] - s[ai]) / s[ai] * 100.0)
            vr = float(vol_ratio[ai])
            signal_strength = min(100.0, abs(mom) * 25 + max(0.0, vr - 1.0) * 20)
            decision = learn.evaluate_setup(sym, direction, mom, vr, signal_strength)
            if not decision.get("take", True):
                learn_skips += 1
                continue
            learn_takes += 1
            size_mult = float(decision.get("size_mult") or 1.0)
            lev_mult = float(decision.get("leverage_mult") or 1.0)

            margin = equity * base_size_pct / 100.0 * size_mult
            lev = max(min(int(equity / max(leverage_scale, 0.01)), max_leverage), 2)
            if decision.get("leverage_hint"):
                lev = int(round((lev + float(decision["leverage_hint"])) / 2))
            lev = max(2, min(max_leverage, int(round(lev * lev_mult))))
            nt = min(margin * lev, max_notional)
            if nt <= 1:
                continue

            entry = float(c[ai])
            aa = float(a[ai])
            tp_dist = aa * tp_atr_mult
            sl_dist = aa * sl_atr_mult
            if tp_dist <= 0 or sl_dist <= 0:
                continue
            tp = entry + tp_dist if side == 1 else entry - tp_dist
            sl = entry - sl_dist if side == 1 else entry + sl_dist
            pid = f"{sym}:{direction}:bt:{i}:{trades}"
            learn.record_trade_entry(
                TradePattern(
                    pattern_id=pid,
                    symbol=sym,
                    direction=direction,
                    trend_direction=direction,
                    momentum_score=mom,
                    volume_ratio=vr,
                    timeframe_alignment={"1H": direction},
                    candlestick_patterns=["mean_reversion"] if strategy == "mean_reversion" else ["signal"],
                    entry_price=entry,
                    leverage_used=float(lev),
                    position_size_pct=(margin / max(equity, 1e-9)) * 100.0,
                    signal_strength=float(decision.get("confidence") or signal_strength),
                    tp_pct=float(tp_dist / max(entry, 1e-9) * 100),
                    sl_pct=float(sl_dist / max(entry, 1e-9) * 100),
                )
            )
            open_trades.append((ai, side, entry, tp, sl, nt, pid))
            open_ai.add(ai)
            opened += 1

    win_rate = (wins / trades) if trades else 0.0
    return {
        "final_equity": round(equity, 2),
        "return_pct": round((equity - start_equity) / start_equity * 100.0, 2),
        "total_trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round(win_rate, 4),
        "fees_paid": round(fee_paid, 2),
        "max_equity": round(max_eq, 2),
        "min_equity": round(min_eq, 2),
        "target_met": equity >= 120.0,
        "learn_skips": learn_skips,
        "learn_takes": learn_takes,
        "learn_memory_trades": len(learn.trades),
        "assets": n_a,
        "bars": n_t,
        "start_equity": start_equity,
    }


def main() -> None:
    params, labeled = load_params()
    candles = load_3m()
    print(f"label={labeled} strategy={params.get('strategy')} assets={len(candles)}", flush=True)
    print(f"seeding learning from {'LIVE copy' if LIVE_MEMORY.exists() else 'empty'}", flush=True)

    # Baseline params-only (no learning) for comparison on full 90d
    rpo.EQUITY_START = 40.0
    from run_portfolio_opt import run_portfolio_np

    base_full = run_portfolio_np(build_arrays(candles), params)
    print(f"PARAMS_ONLY 90d: ${base_full['final_equity']}", flush=True)

    learn = make_learning_engine(seed_live=True)
    seeded_n = len(learn.trades)
    print(f"live learning seed trades={seeded_n} assets_known={len(learn.asset_behavior)}", flush=True)

    full = run_with_learning(build_arrays(candles), params, learn, 40.0)
    print(
        f"WITH_LEARNING 90d: ${full['final_equity']} trades={full['total_trades']} "
        f"skips={full['learn_skips']} takes={full['learn_takes']}",
        flush=True,
    )

    windows = month_windows(candles, 3)
    monthly = []
    for i, (label, sliced) in enumerate(windows, 1):
        # Fresh $40 each month, but learning memory carries (clone engine state via fresh seed + prior months' trades).
        # For fair "current config + learning as it builds": re-seed from LIVE then only run that month
        # AND separately: carry learning across months with fresh equity.
        eng = make_learning_engine(seed_live=True)
        res = run_with_learning(build_arrays(sliced), params, eng, 40.0)
        gain = float(res["final_equity"]) - 40.0
        monthly.append(
            {
                "month_index": i,
                "label": label,
                "final_equity": res["final_equity"],
                "gain_usd": round(gain, 2),
                "return_pct": res["return_pct"],
                "total_trades": res["total_trades"],
                "win_rate": res["win_rate"],
                "min_equity": res["min_equity"],
                "max_equity": res["max_equity"],
                "learn_skips": res["learn_skips"],
                "learn_takes": res["learn_takes"],
                "target_met_120": res["target_met"],
            }
        )
        print(
            f"FRESH$40+LIVE_LEARN_SEED M{i}: -> ${res['final_equity']} gain=${gain:.2f} "
            f"trades={res['total_trades']} skips={res['learn_skips']}",
            flush=True,
        )

    # Carry learning + equity across months (closest to long demo run)
    carry_learn = make_learning_engine(seed_live=True)
    carry_eq = 40.0
    carry_path = []
    for i, (label, sliced) in enumerate(windows, 1):
        res = run_with_learning(build_arrays(sliced), params, carry_learn, carry_eq)
        before = carry_eq
        carry_eq = float(res["final_equity"])
        carry_path.append(
            {
                "month": i,
                "equity_before": round(before, 2),
                "equity_after": round(carry_eq, 2),
                "trades": res["total_trades"],
                "learn_skips": res["learn_skips"],
                "min_equity": res["min_equity"],
                "max_equity": res["max_equity"],
            }
        )
        print(
            f"CARRY learn+equity M{i}: ${before:.2f} -> ${carry_eq:.2f} "
            f"trades={res['total_trades']} skips={res['learn_skips']}",
            flush=True,
        )

    avg_end = sum(m["final_equity"] for m in monthly) / len(monthly)
    avg_gain = sum(m["gain_usd"] for m in monthly) / len(monthly)
    avg_ret = sum(m["return_pct"] for m in monthly) / len(monthly)

    out = {
        "mode": "offline_params_plus_persistent_learning",
        "note": (
            "Params = current $880.74 config. Learning = copy of live learning_memory.json "
            "+ same evaluate_setup/size_mult/lev_mult/veto rules as demo. "
            "No writes to live demo files; demo process not controlled."
        ),
        "params_label_final_equity": labeled,
        "live_learning_seed_trades": seeded_n,
        "params_only_90d": {
            "final_equity": base_full["final_equity"],
            "total_trades": base_full["total_trades"],
        },
        "with_learning_90d": full,
        "fresh_40_each_month_live_learn_seed": monthly,
        "average_monthly_end_equity_fresh_40": round(avg_end, 2),
        "average_monthly_gain_usd_fresh_40": round(avg_gain, 2),
        "average_monthly_return_pct_fresh_40": round(avg_ret, 2),
        "compounded_carry_learn_and_equity": carry_path,
        "compounded_end_equity": round(carry_eq, 2),
    }
    OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("==== AVERAGE (fresh $40 + live learning seed each month) ====", flush=True)
    print(f"avg_end=${avg_end:.2f}  avg_gain=${avg_gain:.2f}/mo  avg_return={avg_ret:.1f}%", flush=True)
    print(f"90d params_only=${base_full['final_equity']}  90d+learning=${full['final_equity']}", flush=True)
    print(f"carry_end=${carry_eq:.2f}", flush=True)
    print("Wrote", OUT, flush=True)


if __name__ == "__main__":
    main()
