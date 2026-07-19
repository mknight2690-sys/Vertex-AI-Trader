"""Revalidate portfolio_120_winners.json on candle cache."""
from __future__ import annotations

import json
import os

from run_portfolio_opt import build_arrays, load_cache, run_portfolio_np

ROOT = os.path.dirname(os.path.abspath(__file__))
WINNERS = os.path.join(ROOT, "data", "portfolio_120_winners.json")


def main() -> None:
    pack = build_arrays(load_cache())
    winners = json.load(open(WINNERS, encoding="utf-8"))["winners"]
    print(f"winners={len(winners)}", flush=True)
    ok = 0
    safer = []
    for i, e in enumerate(winners):
        r = run_portfolio_np(pack, e["params"])
        match = abs(r["final_equity"] - e["final_equity"]) < 0.05
        if r["target_met"]:
            ok += 1
        if r["final_equity"] >= 120 and r["min_equity"] >= 20:
            safer.append(r)
        print(
            f"#{i} saved={e['final_equity']} replay={r['final_equity']} "
            f"min={r['min_equity']} match={match} target={r['target_met']}",
            flush=True,
        )
    print(f"replay_ok_target={ok}/{len(winners)}", flush=True)
    safer.sort(key=lambda x: (x["min_equity"], x["final_equity"]), reverse=True)
    print("--- safest (>=120 and min_eq>=20) ---", flush=True)
    for r in safer[:5]:
        p = r["params"]
        print(
            {
                "final": r["final_equity"],
                "min": r["min_equity"],
                "trades": r["total_trades"],
                "wr": r["win_rate"],
                "strategy": p["strategy"],
                "sma": p["sma_period"],
                "thr": p.get("mean_reversion_threshold"),
                "size": round(float(p["base_size_pct"]), 2),
                "max_open": p["max_open_trades"],
            },
            flush=True,
        )


if __name__ == "__main__":
    main()
