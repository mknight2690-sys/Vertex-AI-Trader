"""Confirm $40 -> $120+ backtest claims against cached candles."""
from __future__ import annotations
import json
from pathlib import Path

from run_targeted_aggressive import load_candle_cache, run_backtest

ROOT = Path(__file__).resolve().parent
SHORTLIST = ROOT / "data" / "target_passing_shortlist.json"


def main() -> None:
    candles, _ = load_candle_cache()
    payload = json.loads(SHORTLIST.read_text(encoding="utf-8"))
    entries = payload.get("entries") or []

    print("=== Replay shortlist winners (per-asset params) ===")
    replay_pass = 0
    for e in entries:
        p = dict(e.get("params") or {})
        inst = p.get("inst_id")
        res = run_backtest(candles.get(inst, []), p)
        hit = float(res.get("final_equity", 0) or 0) >= 120.0
        replay_pass += int(hit)
        print(
            f"{inst:16} claimed={float(e.get('final_equity',0)):7.2f} "
            f"replay={float(res.get('final_equity',0)):7.2f} "
            f"hit120={hit} trades={res.get('total_trades')}"
        )
    print(f"shortlist_replay_pass={replay_pass}/{len(entries)}")

    # Best single param set applied across EVERY cached asset
    best = dict(entries[0].get("params") or {}) if entries else {}
    print("\n=== Best params applied to FULL cached universe ===")
    print("best_template", best.get("inst_id"), best.get("strategy"))
    full_pass = 0
    ge120 = []
    finals = []
    for inst_id, cs in candles.items():
        p = dict(best)
        p["inst_id"] = inst_id
        res = run_backtest(cs, p)
        eq = float(res.get("final_equity", 40.0) or 40.0)
        finals.append(eq)
        if eq >= 120.0:
            full_pass += 1
            ge120.append((inst_id, eq, res.get("total_trades")))
    n = max(len(finals), 1)
    avg = sum(finals) / n
    print(f"assets={len(finals)} pass120={full_pass} avg_equity={avg:.2f} best={max(finals):.2f} worst={min(finals):.2f}")
    print("top_passers:")
    for row in sorted(ge120, key=lambda x: x[1], reverse=True)[:10]:
        print(" ", row)

    print("\n=== Verdict ===")
    print(f"per_asset_optimized_hits_120={replay_pass > 0}")
    print(f"single_global_params_hit_120_on_all_assets={full_pass == len(finals) and len(finals) > 0}")
    print(f"single_global_params_hit_120_count={full_pass}/{len(finals)}")


if __name__ == "__main__":
    main()
