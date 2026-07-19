import json, sys
sys.path.insert(0, ".")
import backtest_vertex as bv
out = bv.optimize(iterations=5, seed=2026)
print(json.dumps(out, indent=2, default=str))
