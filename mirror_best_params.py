"""Mirror peak portfolio winner into agent param files + reset demo account ($40)."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def main() -> None:
    winners = json.loads((DATA / "portfolio_120_winners.json").read_text(encoding="utf-8"))["winners"]
    best = max(winners, key=lambda e: float(e.get("final_equity") or 0))
    params = dict(best["params"])
    params["final_equity"] = best["final_equity"]
    params["passing_score"] = best.get("score")

    payload = {
        "source": "portfolio_full_universe",
        "target": 120.0,
        "equity_start": 40.0,
        "best": best,
        "note": "Peak equity full-board winner mirrored into agent stack (demo, stopped).",
    }
    (DATA / "portfolio_best_for_live.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (DATA / "optimized_params.json").write_text(json.dumps(params, indent=2), encoding="utf-8")
    (DATA / "optimization_results.json").write_text(
        json.dumps(
            {
                "best": {
                    "final_equity": best["final_equity"],
                    "score": best.get("score"),
                    "params": best["params"],
                    "source": "portfolio_full_universe",
                    "min_equity": best.get("min_equity"),
                    "total_trades": best.get("total_trades"),
                },
                "target": 120.0,
                "equity_start": 40.0,
                "demo_mode": True,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Reset local demo account to $40 with mirrored params (no open positions).
    demo = {
        "mode": "local_demo",
        "currency": "USDT",
        "equity": 40.0,
        "availBal": 40.0,
        "totalEquity": 40.0,
        "positions": {},
        "orders": [],
        "fills": [],
        "created_at": 0,
        "updated_at": 0,
        "params": params,
        "reset_reason": "mirror_best_tested_params_demo_stopped",
    }
    (DATA / "demo_account.json").write_text(json.dumps(demo, indent=2), encoding="utf-8")
    print(
        f"mirrored final_equity={best['final_equity']} strategy={params.get('strategy')} "
        f"max_lev={params.get('max_leverage')} max_open={params.get('max_open_trades')}",
        flush=True,
    )


if __name__ == "__main__":
    main()
