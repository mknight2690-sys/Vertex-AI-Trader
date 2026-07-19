"""
3-month full-universe portfolio backtest.
1) Replay the 1-month peak winner
2) Fresh random/aggressive search on 3m data
"""
from __future__ import annotations

import json
import os
import pickle
import random
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Any

from run_portfolio_opt import (
    EQUITY_START,
    TARGET,
    build_arrays,
    pick_params,
    run_portfolio_np,
    score_result,
)

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE_3M = os.path.join(ROOT, "data", "candle_cache_3m.pkl")
OUT = os.path.join(ROOT, "data", "portfolio_3m_results.json")
WINNERS = os.path.join(ROOT, "data", "portfolio_3m_winners.json")

_PACK: dict[str, Any] | None = None


def load_3m() -> dict[str, list[dict[str, float]]]:
    with open(CACHE_3M, "rb") as f:
        payload = pickle.load(f)
    candles = payload.get("candles") or {}
    print(
        f"3m cache: assets={len(candles)} days={payload.get('days')} bar={payload.get('bar')}",
        flush=True,
    )
    return candles


def slice_last_days(candles: dict[str, list[dict[str, float]]], days: int) -> dict[str, list[dict[str, float]]]:
    if not candles:
        return {}
    # global max ts
    max_ts = 0
    for rows in candles.values():
        if rows:
            max_ts = max(max_ts, int(rows[-1]["ts"]))
    cut = max_ts - days * 24 * 3600 * 1000
    out: dict[str, list[dict[str, float]]] = {}
    for inst, rows in candles.items():
        kept = [r for r in rows if int(r["ts"]) >= cut]
        if len(kept) >= 100:
            out[inst] = kept
    return out


def _init(pack: dict[str, Any]) -> None:
    global _PACK
    _PACK = pack


def _eval(params: dict[str, Any]) -> dict[str, Any]:
    assert _PACK is not None
    res = run_portfolio_np(_PACK, params)
    res["score"] = score_result(res)
    res["params"] = params
    return res


def run_sweep(pack: dict[str, Any], trials: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    winners: list[dict[str, Any]] = []
    best_eq = EQUITY_START
    workers = max(1, min(6, (os.cpu_count() or 4) - 1))
    print(f"{label}: trials={len(trials)} workers={workers} assets={len(pack['assets'])} bars={len(pack['timeline'])}", flush=True)
    done = 0
    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(pack,)) as ex:
        futs = [ex.submit(_eval, p) for p in trials]
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            done += 1
            if res["final_equity"] > best_eq:
                best_eq = res["final_equity"]
            if res["target_met"]:
                winners.append(res)
                print(
                    f"[{label} {done}/{len(trials)}] TARGET HIT equity={res['final_equity']} "
                    f"trades={res['total_trades']} strat={res['params'].get('strategy')}",
                    flush=True,
                )
            elif done % 10 == 0 or done == len(trials):
                print(
                    f"[{label} {done}/{len(trials)}] best={best_eq:.2f} winners={len(winners)} "
                    f"last={res['final_equity']:.2f}",
                    flush=True,
                )
    results.sort(key=lambda r: r.get("score", 0), reverse=True)
    return results


def main() -> None:
    rng = random.Random(7)
    candles = load_3m()
    pack_3m = build_arrays(candles)
    # Also build last-30d slice from same cache for apples-to-apples
    candles_30 = slice_last_days(candles, 30)
    pack_30 = build_arrays(candles_30)

    peak_path = os.path.join(ROOT, "data", "portfolio_best_for_live.json")
    peak_params = {}
    if os.path.exists(peak_path):
        peak_params = dict(json.loads(open(peak_path, encoding="utf-8").read())["best"]["params"])

    print("==== REPLAY PEAK 1M WINNER ====", flush=True)
    replay = {}
    if peak_params:
        r3 = run_portfolio_np(pack_3m, peak_params)
        r30 = run_portfolio_np(pack_30, peak_params)
        replay = {
            "params_source": "portfolio_best_for_live (1m peak)",
            "on_3m": r3,
            "on_last_30d_of_3m_cache": r30,
        }
        print(f"peak on FULL 3m: equity={r3['final_equity']} trades={r3['total_trades']} min={r3['min_equity']}", flush=True)
        print(f"peak on last 30d: equity={r30['final_equity']} trades={r30['total_trades']} min={r30['min_equity']}", flush=True)
    else:
        print("No peak params file found", flush=True)

    # Seed from 1m winners + fresh search
    seed: list[dict[str, Any]] = []
    w1 = os.path.join(ROOT, "data", "portfolio_120_winners.json")
    if os.path.exists(w1):
        for e in json.loads(open(w1, encoding="utf-8").read()).get("winners") or []:
            if isinstance(e.get("params"), dict):
                seed.append(dict(e["params"]))
    trials = seed + [pick_params(rng, aggressive=False) for _ in range(60)] + [pick_params(rng, aggressive=True) for _ in range(80)]
    t0 = time.time()
    results = run_sweep(pack_3m, trials, "3m")
    winners = [r for r in results if r.get("target_met")]
    winners.sort(key=lambda r: r.get("final_equity", 0), reverse=True)

    out = {
        "horizon_days": 90,
        "equity_start": EQUITY_START,
        "target": TARGET,
        "assets": len(pack_3m["assets"]),
        "bars": len(pack_3m["timeline"]),
        "tested": len(results),
        "winners_ge_120": len(winners),
        "best_equity_3m": results[0]["final_equity"] if results else EQUITY_START,
        "replay_peak_1m_winner": replay,
        "top": results[:25],
        "winning_configs": winners[:20],
        "runtime_min": round((time.time() - t0) / 60.0, 2),
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    with open(WINNERS, "w", encoding="utf-8") as f:
        json.dump({"count": len(winners), "winners": winners[:20]}, f, indent=2)

    print("==== 3M RESULT ====", flush=True)
    print(
        f"best_equity={out['best_equity_3m']} winners>={TARGET}: {len(winners)} tested={len(results)}",
        flush=True,
    )
    if winners:
        print("TOP WINNER:", {k: winners[0][k] for k in ('final_equity','total_trades','min_equity','win_rate')}, flush=True)
    else:
        print("NO config finished >= $120 over full 3 months. Top3:", flush=True)
        for r in results[:3]:
            print(
                {
                    "final_equity": r["final_equity"],
                    "trades": r["total_trades"],
                    "min": r["min_equity"],
                    "strategy": r["params"].get("strategy"),
                },
                flush=True,
            )
    print("Wrote", OUT, flush=True)


if __name__ == "__main__":
    main()
