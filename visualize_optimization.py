import json
from pathlib import Path

ROOT = Path(__file__).parent
opt_path = ROOT / "data" / "optimization_results.json"

payload = json.loads(opt_path.read_text(encoding="utf-8"))
best = payload["best"]
best_params = best["params"]

top10_html = ""
for i, row in enumerate(payload["top10"], 1):
    p = row["params"]
    top10_html += f"<tr><td>{i}</td><td>{row['return_pct']:.2f}%</td><td>{row['win_rate']*100:.1f}%</td><td>{row['expectancy_r']:.2f}</td><td>{row['total_trades']}</td></tr>\n"

param_rows = "\n".join([f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in best_params.items()])

html = f"""
<html><body style="font-family:Arial, sans-serif; padding:20px;">
<h1>Real-data optimization results</h1>
<p>Best return: <b>{best['return_pct']:.2f}%</b> on <b>{best['assets_tested']}</b> assets.</p>
<h2>Top 10</h2>
<table border="1" cellspacing="0" cellpadding="6">
<tr><th>#</th><th>Return %</th><th>Win rate %</th><th>Expectancy</th><th>Trades</th></tr>
{top10_html}
</table>

<h2>Best parameters</h2>
<table border="1" cellspacing="0" cellpadding="6">
<tr><th>Parameter</th><th>Value</th></tr>
{param_rows}
</table>
</body></html>
"""

out = ROOT / "data" / "optimization_visualization.html"
out.write_text(html, encoding="utf-8")
print(f"Wrote visualization to {out}")
