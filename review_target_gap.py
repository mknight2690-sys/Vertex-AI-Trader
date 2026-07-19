from __future__ import annotations
import json, os
from pathlib import Path

ROOT = Path(__file__).parent
REALISTIC = ROOT / "data" / "realistic_optimization_results.json"
REVIEW = ROOT / "data" / "target_gap_review.json"

def load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default
    return default

payload = {
    "baseline": {
        "current_realistic_final_equity": 41.1,
        "current_realistic_return_pct": 2.75,
        "target_equity": 120.0,
        "target_return_pct": ((120.0 - 40.0) / 40.0) * 100.0,
        "gap_amount": 120.0 - 41.1,
        "gap_multiple_needed": round(120.0 / 41.1, 4),
        "realistic_meets_target": False,
    },
    "blunt_benchmark": {
        "approach": "naive_required_average_trade_pnl",
        "notes": "If dozens more candidate configurations all sit in the same low-PnL cluster, the next step is a logic/filter or execution-model change, not more guessing.",
    },
}

REVIEW.write_text(json.dumps(payload, indent=2), encoding="utf-8")
print(REVIEW.read_text(encoding="utf-8"))
