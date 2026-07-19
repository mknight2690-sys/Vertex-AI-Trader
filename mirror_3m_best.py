"""Mirror the 3-month full-universe portfolio winner into the agent stack."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def main() -> None:
    results = json.loads((DATA / "portfolio_3m_results.json").read_text(encoding="utf-8"))
    best = (results.get("top") or [None])[0]
    if not best or not isinstance(best.get("params"), dict):
        raise SystemExit("No 3m top winner found in portfolio_3m_results.json")

    params = dict(best["params"])
    params["final_equity"] = best["final_equity"]
    params["passing_score"] = best.get("score")
    params["horizon_days"] = 90

    payload = {
        "source": "portfolio_full_universe_3m",
        "target": 120.0,
        "equity_start": 40.0,
        "horizon_days": 90,
        "best": best,
        "note": (
            "Best 3-month full-board winner ($40->$880.74 over 90 days, not monthly avg). "
            "Mirrored into demo agent stack."
        ),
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
                    "source": "portfolio_full_universe_3m",
                    "horizon_days": 90,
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

    # Preserve existing demo equity/fills — only refresh params. Never wipe wins.
    demo_path = DATA / "demo_account.json"
    if demo_path.exists():
        try:
            demo = json.loads(demo_path.read_text(encoding="utf-8"))
        except Exception:
            demo = {}
    else:
        demo = {}
    if not isinstance(demo, dict):
        demo = {}
    eq = float(demo.get("equity") or demo.get("totalEquity") or 40.0)
    if eq < 40.0 and not (demo.get("fills") or demo.get("positions")):
        eq = 40.0
    demo.update(
        {
            "mode": "local_demo",
            "currency": "USDT",
            "equity": eq,
            "availBal": eq,
            "totalEquity": eq,
            "positions": demo.get("positions") if isinstance(demo.get("positions"), dict) else {},
            "orders": demo.get("orders") if isinstance(demo.get("orders"), list) else [],
            "fills": demo.get("fills") if isinstance(demo.get("fills"), list) else [],
            "params": params,
            "reset_reason": "mirror_3m_best_preserve_equity",
        }
    )
    demo_path.write_text(json.dumps(demo, indent=2), encoding="utf-8")
    print(
        f"mirrored 3m best final_equity={best['final_equity']} "
        f"strategy={params.get('strategy')} max_lev={params.get('max_leverage')} "
        f"max_open={params.get('max_open_trades')} min_vol={params.get('min_volume_ratio'):.3f} "
        f"demo_equity={eq:.4f}",
        flush=True,
    )


if __name__ == "__main__":
    main()
