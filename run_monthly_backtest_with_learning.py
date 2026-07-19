"""
One-month full-universe portfolio backtest with CURRENT live params
PLUS persistent LearningEngine (cloned memory — does not touch running demo files).
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from config import BEST_OPTIMIZED_PARAMS, TRADING_CONFIG
from learning_engine import LearningEngine, TradePattern
from run_portfolio_3m import load_3m, slice_last_days
from run_portfolio_opt import EQUITY_START, TARGET, build_arrays, rolling_mean, true_range

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "monthly_backtest_with_learning.json"


def _clean_params(raw: dict[str, Any]) -> dict[str, Any]:
    p = dict(raw or {})
    for k in ("final_equity", "passing_score", "horizon_days", "inst_id", "side"):
        p.pop(k, None)
    return p


def _clone_learning_engine() -> tuple[LearningEngine, Path]:
    """Copy live learning_memory into a temp dir so the demo's file is untouched."""
    live_dir = Path(TRADING_CONFIG.DATA_DIR)
    tmp = Path(tempfile.mkdtemp(prefix="vertex_bt_learn_"))
    for name in (TRADING_CONFIG.LEARNING_DB_FILE, TRADING_CONFIG.TRADE_HISTORY_FILE):
        src = live_dir / name
        if src.exists():
            shutil.copy2(src, tmp / name)
    # Also try project data/ if DATA_DIR differs
    proj = ROOT / "data"
    for name in (TRADING_CONFIG.LEARNING_DB_FILE,):
        if not (tmp / name).exists() and (proj / name).exists():
            shutil.copy2(proj / name, tmp / name)
    eng = LearningEngine(tmp)
    return eng, tmp


def run_month_with_learning(
    pack: dict[str, Any],
    params: dict[str, Any],
    learn: LearningEngine,
) -> dict[str, Any]:
    close = pack["close"]
    high = pack["high"]
    low = pack["low"]
    vol = pack["vol"]
    assets = pack["assets"]
    n_a, n_t = close.shape

    strategy = str(params.get("strategy") or "mean_reversion")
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
    mr_thr = float(params.get("mean_reversion_threshold", 1.5))
    trend_thr = float(params.get("trend_threshold_pct", 0.6))
    lookback = int(params.get("breakout_lookback", 18))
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
            wh = high[:, t - lookback : t]
            wl = low[:, t - lookback : t]
            ok = np.all(np.isfinite(wh) & np.isfinite(wl), axis=1)
            roll_high[ok, t] = np.max(wh[ok], axis=1)
            roll_low[ok, t] = np.min(wl[ok], axis=1)
    else:
        roll_high = roll_low = None

    equity = float(EQUITY_START)
    fee_paid = 0.0
    trades = wins = losses = 0
    learn_skips = 0
    max_eq = min_eq = equity
    open_trades: list[dict[str, Any]] = []
    open_ai: set[int] = set()
    last_exit_i = -10**9
    seed_trades = len(learn.trades)

    for i in range(n_t):
        # exits
        if open_trades:
            still: list[dict[str, Any]] = []
            h_i = high[:, i]
            l_i = low[:, i]
            for trd in open_trades:
                ai = trd["ai"]
                if not np.isfinite(h_i[ai]) or not np.isfinite(l_i[ai]):
                    still.append(trd)
                    continue
                side = trd["side"]
                entry = trd["entry"]
                tp = trd["tp"]
                sl = trd["sl"]
                nt = trd["notional"]
                exit_price = None
                reason = None
                if side == 1:
                    if l_i[ai] <= sl:
                        exit_price, reason = sl, "sl"
                    elif h_i[ai] >= tp:
                        exit_price, reason = tp, "tp"
                else:
                    if h_i[ai] >= sl:
                        exit_price, reason = sl, "sl"
                    elif l_i[ai] <= tp:
                        exit_price, reason = tp, "tp"
                if exit_price is None:
                    still.append(trd)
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
                # Update persistent learning (in-memory / temp clone only)
                pnl_pct = side * (exit_price - entry) / max(entry, 1e-9)
                try:
                    learn.record_trade_exit(
                        trd["pattern_id"],
                        exit_price=float(exit_price),
                        pnl_pct=float(pnl_pct),
                        pnl_usd=float(pnl),
                        exit_reason=reason or "exit",
                    )
                except Exception:
                    pass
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
            symbol = assets[ai]
            mom = float(score[ai]) if side == 1 else -float(score[ai])
            # For MR, momentum_score should be signed deviation
            if strategy == "mean_reversion":
                mom = float((c[ai] - s[ai]) / s[ai] * 100.0)
            vr = float(vol_ratio[ai])
            signal_strength = min(100.0, abs(mom) * 25 + max(0.0, vr - 1.0) * 20)

            learn_dec = learn.evaluate_setup(
                symbol=symbol,
                direction=direction,
                momentum_score=mom,
                volume_ratio=vr,
                signal_strength=signal_strength,
            )
            if not learn_dec.get("take", True):
                learn_skips += 1
                continue

            size_mult = float(learn_dec.get("size_mult") or 1.0)
            lev_mult = float(learn_dec.get("leverage_mult") or 1.0)
            margin = equity * base_size_pct / 100.0 * size_mult
            lev = max(min(int(equity / max(leverage_scale, 0.01)), max_leverage), 2)
            if learn_dec.get("leverage_hint"):
                lev = int(round((lev + float(learn_dec["leverage_hint"])) / 2))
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
            pattern_id = f"{symbol}:{direction}:bt:{i}:{opened}"
            try:
                learn.record_trade_entry(
                    TradePattern(
                        pattern_id=pattern_id,
                        symbol=symbol,
                        direction=direction,
                        trend_direction=direction,
                        momentum_score=mom,
                        volume_ratio=vr,
                        timeframe_alignment={"1H": direction},
                        candlestick_patterns=["mean_reversion"] if strategy == "mean_reversion" else ["signal"],
                        entry_price=entry,
                        leverage_used=float(lev),
                        position_size_pct=(margin / max(equity, 1e-9)) * 100.0,
                        signal_strength=float(learn_dec.get("confidence") or signal_strength),
                        tp_pct=float(tp_atr_mult),
                        sl_pct=float(sl_atr_mult),
                    )
                )
            except Exception:
                pass

            open_trades.append(
                {
                    "ai": ai,
                    "side": side,
                    "entry": entry,
                    "tp": tp,
                    "sl": sl,
                    "notional": nt,
                    "pattern_id": pattern_id,
                }
            )
            open_ai.add(ai)
            opened += 1

    win_rate = (wins / trades) if trades else 0.0
    return {
        "final_equity": round(equity, 2),
        "return_pct": round((equity - EQUITY_START) / EQUITY_START * 100.0, 2),
        "total_trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round(win_rate, 4),
        "fees_paid": round(fee_paid, 2),
        "max_equity": round(max_eq, 2),
        "min_equity": round(min_eq, 2),
        "target_met": equity >= TARGET,
        "learn_skips": learn_skips,
        "learn_seed_trades": seed_trades,
        "learn_trades_after": len(learn.trades),
        "assets": n_a,
        "bars": n_t,
        "open_left": len(open_trades),
    }


def main() -> None:
    params = _clean_params(BEST_OPTIMIZED_PARAMS)
    print("params_final_equity_tag", BEST_OPTIMIZED_PARAMS.get("final_equity"), flush=True)
    print(
        "strategy",
        params.get("strategy"),
        "vol",
        round(float(params.get("min_volume_ratio", 0)), 3),
        "max_open",
        params.get("max_open_trades"),
        flush=True,
    )

    candles = slice_last_days(load_3m(), 30)
    pack = build_arrays(candles)
    learn, tmp = _clone_learning_engine()
    print(
        f"cloned learning trades={len(learn.trades)} assets_mem={len(learn.asset_behavior)} tmp={tmp}",
        flush=True,
    )

    # Baseline: same month, params only (no learning)
    from run_portfolio_opt import run_portfolio_np

    baseline = run_portfolio_np(pack, params)
    print(
        f"BASELINE_NO_LEARN equity={baseline['final_equity']} trades={baseline['total_trades']}",
        flush=True,
    )

    with_learn = run_month_with_learning(pack, params, learn)
    print(
        f"WITH_LEARNING equity={with_learn['final_equity']} trades={with_learn['total_trades']} "
        f"skips={with_learn['learn_skips']}",
        flush=True,
    )

    out = {
        "note": "Isolated monthly backtest; running demo was not modified.",
        "equity_start": EQUITY_START,
        "horizon_days": 30,
        "params_source": "BEST_OPTIMIZED_PARAMS (current live)",
        "params_final_equity_tag": BEST_OPTIMIZED_PARAMS.get("final_equity"),
        "params": params,
        "baseline_params_only": baseline,
        "with_persistent_learning": with_learn,
        "learning": {
            "seed_trades": with_learn["learn_seed_trades"],
            "skips": with_learn["learn_skips"],
            "logic": "LearningEngine.evaluate_setup size_mult/lev_mult/take + record entry/exit during sim",
            "memory_source": "cloned learning_memory.json (temp copy)",
        },
    }
    OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")
    # cleanup temp learning clone (do not touch live)
    try:
        shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        pass
    print("Wrote", OUT, flush=True)
    print(
        f"ANSWER $40 -> ${with_learn['final_equity']} in 1 month (params + persistent learning)",
        flush=True,
    )


if __name__ == "__main__":
    main()
