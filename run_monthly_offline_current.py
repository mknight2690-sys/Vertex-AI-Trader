"""
Offline monthly breakdown for current live params (portfolio_best).
Does NOT touch the running demo or live learning files.
"""
from __future__ import annotations

import json
import pickle
from pathlib import Path
from typing import Any

import run_portfolio_opt as rpo
from run_portfolio_opt import build_arrays, run_portfolio_np

ROOT = Path(__file__).resolve().parent
CACHE_3M = ROOT / "data" / "candle_cache_3m.pkl"
BEST = ROOT / "data" / "portfolio_best_for_live.json"
OUT = ROOT / "data" / "monthly_offline_current_config.json"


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
) -> list[tuple[str, int, int, dict[str, list[dict[str, float]]]]]:
    """Oldest -> newest 30d windows over the last 90d."""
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
        out.append((f"month_{m}", start, end, sliced))
    return out


def main() -> None:
    params, labeled = load_params()
    candles = load_3m()
    print(f"label={labeled} strategy={params.get('strategy')} assets={len(candles)}", flush=True)

    rpo.EQUITY_START = 40.0
    full = run_portfolio_np(build_arrays(candles), params)
    print(
        f"FULL_90D $40 -> ${full['final_equity']} trades={full['total_trades']} "
        f"min={full['min_equity']} max={full['max_equity']}",
        flush=True,
    )

    windows = month_windows(candles, 3)
    monthly_fresh = []
    for i, (label, start, end, sliced) in enumerate(windows, 1):
        rpo.EQUITY_START = 40.0
        pack = build_arrays(sliced)
        res = run_portfolio_np(pack, params)
        gain = float(res["final_equity"]) - 40.0
        row = {
            "month_index": i,
            "label": label,
            "note": "oldest=1 ... newest=3",
            "assets": len(pack["assets"]),
            "bars": len(pack["timeline"]),
            "final_equity": res["final_equity"],
            "gain_usd": round(gain, 2),
            "return_pct": res["return_pct"],
            "total_trades": res["total_trades"],
            "win_rate": res["win_rate"],
            "min_equity": res["min_equity"],
            "max_equity": res["max_equity"],
            "target_met_120": bool(res["target_met"]),
        }
        monthly_fresh.append(row)
        print(
            f"FRESH $40 M{i}: -> ${res['final_equity']} gain=${gain:.2f} "
            f"trades={res['total_trades']} min={res['min_equity']} max={res['max_equity']}",
            flush=True,
        )

    avg_end = sum(m["final_equity"] for m in monthly_fresh) / len(monthly_fresh)
    avg_gain = sum(m["gain_usd"] for m in monthly_fresh) / len(monthly_fresh)
    avg_ret = sum(m["return_pct"] for m in monthly_fresh) / len(monthly_fresh)

    carry_eq = 40.0
    carry_path = []
    for i, (label, start, end, sliced) in enumerate(windows, 1):
        rpo.EQUITY_START = float(carry_eq)
        res = run_portfolio_np(build_arrays(sliced), params)
        before = carry_eq
        carry_eq = float(res["final_equity"])
        carry_path.append(
            {
                "month": i,
                "equity_before": round(before, 2),
                "equity_after": round(carry_eq, 2),
                "trades": res["total_trades"],
                "min_equity": res["min_equity"],
                "max_equity": res["max_equity"],
            }
        )
        print(f"CARRY M{i}: ${before:.2f} -> ${carry_eq:.2f} trades={res['total_trades']}", flush=True)

    rpo.EQUITY_START = 40.0
    out = {
        "mode": "perfect_offline_params_only",
        "note": "Offline engine identical to $880.74 discovery; no live learning. Demo not touched.",
        "params_label_final_equity": labeled,
        "params": params,
        "full_90d_from_40": {
            "final_equity": full["final_equity"],
            "return_pct": full["return_pct"],
            "total_trades": full["total_trades"],
            "min_equity": full["min_equity"],
            "max_equity": full["max_equity"],
        },
        "fresh_40_each_month": monthly_fresh,
        "average_monthly_end_equity_fresh_40": round(avg_end, 2),
        "average_monthly_gain_usd_fresh_40": round(avg_gain, 2),
        "average_monthly_return_pct_fresh_40": round(avg_ret, 2),
        "compounded_carry_path": carry_path,
        "compounded_end_equity": round(carry_eq, 2),
    }
    OUT.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("==== AVERAGE (fresh $40 each month) ====", flush=True)
    print(f"avg_end=${avg_end:.2f}  avg_gain=${avg_gain:.2f}/mo  avg_return={avg_ret:.1f}%", flush=True)
    print(f"carry_end=${carry_eq:.2f}  continuous_90d_end=${full['final_equity']}", flush=True)
    print("Wrote", OUT, flush=True)


if __name__ == "__main__":
    main()
