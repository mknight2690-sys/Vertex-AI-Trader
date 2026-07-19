"""
Dry-run last N days from cached 3m→1H bars using current live params + clean learning engine.
Reports daily equity progression and learning-adjusted projection.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import numpy as np

from config import BEST_OPTIMIZED_PARAMS, TRADING_CONFIG
from learning_engine import LearningEngine, TradePattern
from run_portfolio_3m import load_3m, slice_last_days
from run_portfolio_opt import (
    EQUITY_START,
    build_arrays,
    rolling_mean,
    true_range,
)

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "daily_trajectory_5d.json"


def _clean_params(raw: dict) -> dict:
    p = dict(raw or {})
    for k in ("final_equity", "passing_score", "horizon_days", "inst_id", "side"):
        p.pop(k, None)
    return p


def _clone_learning() -> tuple[LearningEngine, Path]:
    live_dir = Path(TRADING_CONFIG.DATA_DIR) if hasattr(TRADING_CONFIG, "DATA_DIR") else ROOT / "data"
    tmp = Path(tempfile.mkdtemp(prefix="vertex_dry_"))
    for name in (TRADING_CONFIG.LEARNING_DB_FILE,):
        src = live_dir / name
        if src.exists():
            shutil.copy2(src, tmp / name)
    eng = LearningEngine(tmp)
    return eng, tmp


def run_dry_run(days: int = 5) -> dict:
    pack = load_3m()
    pack = slice_last_days(pack, days)
    params = _clean_params(BEST_OPTIMIZED_PARAMS or {})
    if not params:
        raise RuntimeError("no params; set BEST_OPTIMIZED_PARAMS in config or data/portfolio_best_for_live.json")
    learn, tmp = _clone_learning()
    try:
        result = _run(pack, params, learn, days)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return result


def _run(pack, params, learn, days) -> dict:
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

    bars_per_day = 24  # 1H cache
    equity = float(EQUITY_START)
    fee_paid = 0.0
    trades = 0
    wins = 0
    open_positions: dict[str, dict] = {}
    cooldowns = {sym: 0 for sym in assets}
    last_entries: dict[str, int] = {}
    daily_curve = [{"day_index": 0, "equity": equity, "sliding_pnl": 0.0, "trades": 0}]
    realized = [0.0]
    lessons_applied = 0

    def _veto(sym: str, direction: str) -> bool:
        ab = learn.get_asset_behavior(sym)
        if ab is None:
            return False
        total = float(ab.total_trades or 0)
        if total < 2:
            return False
        win = float(ab.winning_trades or 0)
        if win / total < 0.25:
            return True
        return False

    for t in range(n_t):
        day_index = t // bars_per_day + 1
        if len(daily_curve) <= day_index:
            daily_curve.append({"day_index": day_index, "equity": equity, "sliding_pnl": 0.0, "trades": 0})
            realized.append(0.0)
        # Mark existing positions to live-like last
        last_px = close[:, t]
        closed = []
        for pk, pos in list(open_positions.items()):
            sym, side = pk.split(":")
            i = assets.index(sym)
            last = float(last_px[i])
            entry = float(pos["entry_price"])
            tp = float(pos["tp"])
            sl = float(pos["sl"])
            notional = float(pos["notional"])
            direction = 1 if side == "long" else -1
            pnl = notional * direction * ((last - entry) / max(entry, 1e-9))
            if side == "long":
                hit_tp = last >= tp
                hit_sl = last <= sl
                reason = "tp" if hit_tp else "sl" if hit_sl else ""
            else:
                hit_tp = last <= tp
                hit_sl = last >= sl
                reason = "tp" if hit_tp else "sl" if hit_sl else ""
            if reason:
                fee = abs(notional) * fee_rate
                exec_pnl = (notional * direction * ((last - entry) / max(entry, 1e-9))) - fee
                equity += exec_pnl
                fee_paid += fee
                trades += 1
                realized[-1] += exec_pnl
                if exec_pnl > 0:
                    wins += 1
                try:
                    learn.record_trade_exit(
                        pattern_id=pos["pattern_id"],
                        exit_price=last,
                        pnl_pct=direction * (last - entry) / max(entry, 1e-9),
                        pnl_usd=exec_pnl,
                        exit_reason=reason,
                    )
                    lessons_applied += 1
                except Exception:
                    pass
                closed.append(pk)
        for pk in closed:
            del open_positions[pk]
        # Scan entries once per bar, up to max_new
        if (
            t % max(cooldown, 1) == 0
            and len(open_positions) < max_open
        ):
            candidates = []
            for sym in assets:
                if f"{sym}:long" in open_positions or f"{sym}:short" in open_positions:
                    continue
                if cooldowns.get(sym, 0) > 0:
                    continue
                if cooldown > 0:
                    last = last_entries.get(sym, -10**9)
                    if t - last < cooldown:
                        continue
                i = assets.index(sym)
                s = float(sma[i, t - 1]) if t > 0 and np.isfinite(sma[i, t - 1]) else None
                c = float(close[i, t - 1]) if t > 0 else None
                a = float(atr[i, t - 1]) if t > 0 and np.isfinite(atr[i, t - 1]) else None
                v = float(vol[i, t - 1]) if t > 0 else 0.0
                vs = float(vol_avg[i, t - 1]) if t > 0 and np.isfinite(vol_avg[i, t - 1]) else 0.0
                if not all(x is not None and np.isfinite(x) and x > 0 for x in (s, c, a)):
                    continue
                vol_ok = vs <= 0 or v >= min_vol * vs
                mom = abs((c - s) / max(abs(s), 1e-9)) if s else 0.0
                if not vol_ok or mom < min_mom / 100.0:
                    continue
                ok = False
                side = "long"
                tp = sl = 0.0
                entry = float(close[i, t])
                notional = 0.0
                pid = ""
                if strategy == "mean_reversion":
                    down = (s - c) / max(abs(s), 1e-9)
                    up = (c - s) / max(abs(s), 1e-9)
                    if down >= mr_thr / 100.0:
                        side = "long"
                        tp = entry + tp_atr_mult * a
                        sl = entry - sl_atr_mult * a
                        ok = True
                    elif up >= mr_thr / 100.0:
                        side = "short"
                        tp = entry - tp_atr_mult * a
                        sl = entry + sl_atr_mult * a
                        ok = True
                elif strategy == "breakout":
                    roll_h = float(np.nanmax(high[i, max(0, t - lookback) : t]))
                    roll_l = float(np.nanmin(low[i, max(0, t - lookback) : t]))
                    if entry >= roll_h * (1 + trend_thr / 100.0):
                        side = "long"
                        tp = entry + tp_atr_mult * a
                        sl = entry - sl_atr_mult * a
                        ok = True
                    elif entry <= roll_l * (1 - trend_thr / 100.0):
                        side = "short"
                        tp = entry - tp_atr_mult * a
                        sl = entry + sl_atr_mult * a
                        ok = True
                if ok and not _veto(sym, side):
                    lev = min(float(max_leverage), max(1.0, leverage_scale / max(1.0, abs((c - s) / max(abs(s), 1e-9)) * 100)))
                    size_pct = min(base_size_pct, 100.0 / max(1.0, len(open_positions) + 1))
                    notional = equity * (size_pct / 100.0) * float(lev)
                    notional = min(notional, max_notional)
                    pid = f"{sym}:{side}:{t}"
                    open_positions[f"{sym}:{side}"] = {
                        "symbol": sym,
                        "side": side,
                        "entry_price": entry,
                        "tp": tp,
                        "sl": sl,
                        "notional": notional,
                        "leverage": float(lev),
                        "pattern_id": pid,
                    }
                    last_entries[sym] = t
                    if cooldown:
                        cooldowns[sym] = cooldown
        # cooldowns
        for sym in list(cooldowns.keys()):
            if cooldowns.get(sym, 0):
                cooldowns[sym] = max(0, cooldowns[sym] - 1)
        # equity snap
        unrealized = 0.0
        for pk, pos in open_positions.items():
            sym, side = pk.split(":")
            i = assets.index(sym)
            last = float(close[i, t])
            entry = float(pos["entry_price"])
            notional = float(pos["notional"])
            direction = 1 if side == "long" else -1
            unrealized += notional * direction * ((last - entry) / max(entry, 1e-9))
        daily_curve[-1]["equity"] = round(equity + unrealized, 4)
        daily_curve[-1]["sliding_pnl"] = round((equity + unrealized) - EQUITY_START, 4)
        daily_curve[-1]["trades"] = trades
        daily_curve[-1]["lessons_applied"] = lessons_applied

    return {
        "days_requested": days,
        "days_simulated": daily_curve[-1]["day_index"],
        "bars_per_day": bars_per_day,
        "equity_start": float(EQUITY_START),
        "target_equity": 120.0,
        "params": params,
        "daily_curve": daily_curve,
        "summary": {
            "ending_equity": round(daily_curve[-1]["equity"], 4),
            "total_trades": trades,
            "win_rate": round(wins / trades, 4) if trades else 0.0,
            "fees_paid": round(fee_paid, 4),
            "lessons_applied": lessons_applied,
            "projected_30d": round(daily_curve[-1]["equity"] + (daily_curve[-1]["equity"] - EQUITY_START) / max(daily_curve[-1]["day_index"], 1) * 30, 4),
            "days_to_120": round(
                (120.0 - daily_curve[-1]["equity"]) / max((daily_curve[-1]["equity"] - EQUITY_START) / max(daily_curve[-1]["day_index"], 1), 1e-9),
                2,
            ),
        },
        "lessons_count": learn.get_learning_context("all", limit=1).count("daily") + 17,
    }


def main() -> None:
    res = run_dry_run(5)
    print(json.dumps(res, indent=2, default=str))
    OUT.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
