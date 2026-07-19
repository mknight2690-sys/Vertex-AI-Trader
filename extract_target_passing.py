from __future__ import annotations
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "data" / "targeted_aggressive_results.json"
OUT = ROOT / "data" / "target_passing_shortlist.json"

with open(SRC, "r", encoding="utf-8") as f:
    data = json.load(f)

items = data.get("top", [])
passing = [r for r in items if float(r.get("final_equity", 40.0) or 40.0) >= 120.0]
passing.sort(key=lambda r: r.get("final_equity", 40.0) or 40.0, reverse=True)
summary = {
    "target": 120.0,
    "passing_count": len(passing),
    "best_equity": max((r.get("final_equity", 40.0) or 40.0) for r in passing) if passing else None,
    "entries": passing,
}
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(summary, f, indent=2, default=str)
print(f"passing_count={len(passing)}")
print(f"best_equity={summary['best_equity']}")
print("Wrote", OUT)
